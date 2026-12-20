#!/usr/bin/env python3
"""Stress benchmark: 100 / 1,000 / 6,000-lane synthetic fleets + burst.

    python3 bench_stress.py              # sizes 100,1000,6000 + 48-job burst
    python3 bench_stress.py --json       # machine-readable
    python3 bench_stress.py --skip-burst # render/append/history only
    python3 bench_stress.py --burst-timeout 1   # force the spool path

SYNTHETIC fleets only, seeded (random.Random(SEED + n)), fixed render
epoch, corpus sha256 printed per size so a rerun can prove it benched
the same fleet. Nothing here touches the repo's real checkins.jsonl /
fleet.gif: all state lives in a scratch dir under the repo root (same
pattern as tests/test_scale_3sec.py; a small /tmp tmpfs fills up) and
is removed afterwards unless --keep.

Measured per size: full-render wall/CPU (median + max of repeats,
process spawn of the renderer only, via a rusage wrapper), GIF bytes,
canvas, display cells, peak RSS of the renderer (rough: ru_maxrss),
same-triage append bytes/CPU, triage-changing append (compaction)
bytes/CPU, first-frame header counts OCR'd from the GIF pixels vs
ground truth, and the exception-first quota (needs/failed/blocked
individual cells before any working cell; exceptions grouped with
exact counts, never dropped).

Burst: copies checkin.sh + main.rs + the built binary into scratch,
seeds 1,000 lanes, fires N parallel ./checkin.sh jobs (new
needs_human, new working, flips of existing lanes to
needs/failed/blocked), then one drain check-in. Verifies every job row
landed exactly once, seq is contiguous and monotonic in file order,
no needs_human was lost, and the final frame-0 header counts match
ground truth. Default FLEET_LOCK_TIMEOUT (10 s) unless
--burst-timeout is given; a short timeout forces lock-failure
spooling -- the D1 race surface (docs/STRESS.md; fixed v0.3 with a
spool flock, this bench is its regression repro).

Wall times are host-dependent (shared/loaded hosts inflate them);
CPU time (user+sys of the renderer child) is the stabler number.
Byte counts and counts are exact. Exit 1 on a hard violation
(counts/quota/OCR/seq/lost row/append >650 B kill line/GIF >40 KB);
documented-range and kill-line CPU findings are printed, not fatal,
because they need a quiet host / doc decision (docs/STRESS.md).
"""
import argparse, hashlib, json, os, random, re, shutil, statistics
import subprocess, sys, tempfile, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.abspath(__file__))
SEED = 20261220
NOW = 1797523038  # fixed render epoch: deterministic fleets + header stamp
DISPLAY_CAP = 60
APPEND_KILL_BYTES = 650      # docs/BENCHMARKS.md section 4
GIF_KILL_BYTES = 40 * 1024   # docs/BENCHMARKS.md section 4
APPEND_DOC_MAX = 498         # README measured range top (+357-498 B)
CHECKIN_CPU_KILL_MS = 100    # docs/BENCHMARKS.md section 4, quiet host
RANK = {"needs_human": 0, "failed": 1, "blocked": 2, "stale": 3,
        "working": 4, "done": 5}
EXCEPTIONS = ("needs_human", "failed", "blocked")

# 5x5 glyph templates (main.rs glyph table) for OCR-ing the header
# counts out of frame 0 pixels: exactness is checked on the image a
# human/thumbnail sees, not only on renderer stdout.
GLYPH = {
    "!": ["00100", "00100", "00100", "00000", "00100"],
    "F": ["11111", "10000", "11110", "10000", "10000"],
    "B": ["11110", "10001", "11110", "10001", "11110"],
    "W": ["10001", "10001", "10101", "10101", "01010"],
    "D": ["11110", "10001", "10001", "10001", "11110"],
    "S": ["01111", "10000", "01110", "00001", "11110"],
    "0": ["01110", "10001", "10011", "10101", "01110"],
    "1": ["00100", "01100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00010", "00100", "11111"],
    "3": ["11110", "00001", "01110", "00001", "11110"],
    "4": ["00010", "00110", "01010", "11111", "00010"],
    "5": ["11111", "10000", "11110", "00001", "11110"],
    "6": ["01110", "10000", "11110", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "00100"],
    "8": ["01110", "10001", "01110", "10001", "01110"],
    "9": ["01110", "10001", "01111", "00001", "01110"],
}
_GLYPH_REV = {tuple(v): k for k, v in GLYPH.items()}

_WRAP = r"""
import json, resource, subprocess, sys, time
t0 = time.perf_counter()
o = subprocess.run(sys.argv[1:], capture_output=True, text=True)
wall = (time.perf_counter() - t0) * 1000
ru = resource.getrusage(resource.RUSAGE_CHILDREN)
sys.stdout.write(o.stdout)
sys.stderr.write(o.stderr)
div = 1048576 if sys.platform == "darwin" else 1024
print("__STRESS_METRICS__ " + json.dumps({
    "rc": o.returncode, "wall_ms": wall,
    "cpu_ms": (ru.ru_utime + ru.ru_stime) * 1000,
    "maxrss_mb": ru.ru_maxrss / div}), file=sys.stderr)
"""


def run_timed(cmd, cwd=None, env=None):
    """Run cmd under a rusage wrapper; wall/CPU/RSS are the child's."""
    o = subprocess.run([sys.executable, "-c", _WRAP, *cmd], cwd=cwd, env=env,
                       capture_output=True, text=True)
    metrics, err_lines = None, []
    for line in o.stderr.splitlines():
        if line.startswith("__STRESS_METRICS__ "):
            metrics = json.loads(line.split(" ", 1)[1])
        else:
            err_lines.append(line)
    if metrics is None:
        raise RuntimeError(f"wrapper failed for {cmd}: {o.stderr[:500]}")
    return {"rc": metrics["rc"], "stdout": o.stdout,
            "stderr": "\n".join(err_lines), "wall_ms": metrics["wall_ms"],
            "cpu_ms": metrics["cpu_ms"], "maxrss_mb": metrics["maxrss_mb"]}


def build_binary(workdir):
    """FLEET_GIF_BIN override, else rustc -O main.rs into scratch."""
    env_bin = os.environ.get("FLEET_GIF_BIN")
    if env_bin:
        return env_bin, 0.0
    rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
    if not os.path.exists(rustc):
        raise RuntimeError("rustc not found (PATH or ~/.cargo/bin/rustc)")
    binp = os.path.join(workdir, "fleet-gif")
    t0 = time.perf_counter()
    subprocess.run([rustc, "-O", "-o", binp, os.path.join(ROOT, "main.rs")],
                   check=True, capture_output=True)
    return binp, time.perf_counter() - t0


def gen_fleet(n, seed=SEED, now=NOW, agents=37):
    """Seeded synthetic fleet. Mix: needs 4%, failed 4%, blocked 10%,
    stale-working 12%, fresh-working 40%, done 30% (expected shares;
    exact counts come from ground_truth, never from the mix)."""
    rng = random.Random(seed + n)
    rows = []
    for i in range(n):
        r = rng.random()
        if r < 0.04:
            status, age = "needs_human", rng.randint(5, 3000)
        elif r < 0.08:
            status, age = "failed", rng.randint(5, 3000)
        elif r < 0.18:
            status, age = "blocked", rng.randint(5, 3000)
        elif r < 0.30:
            status, age = "working", rng.randint(1000, 5000)
        elif r < 0.70:
            status, age = "working", rng.randint(5, 600)
        else:
            status, age = "done", rng.randint(5, 3000)
        rows.append({"agent": f"a{i % agents}", "lane": f"lane-{i}",
                     "status": status, "note": "synthetic stress",
                     "ts": now - age, "seq": i + 1})
    return rows


def band_of(row, now):
    if row["status"] == "working" and now - row["ts"] > 900:
        return "stale"
    return row["status"]


def ground_truth(rows, now):
    """Latest row per agent+lane (seq authority), then exact counts.
    working includes stale, matching the header W count; S is the
    stale subset."""
    latest = {}
    for r in rows:
        key = (r["agent"], r["lane"])
        if key not in latest or r.get("seq", 0) >= latest[key].get("seq", 0):
            latest[key] = r
    bands = Counter(band_of(r, now) for r in latest.values())
    counts = {"needs": bands["needs_human"], "failed": bands["failed"],
              "blocked": bands["blocked"],
              "working": bands["working"] + bands["stale"],
              "done": bands["done"], "stale": bands["stale"]}
    return {"lanes": len(latest), "bands": dict(bands), "counts": counts,
            "latest": latest}


def header_label(counts):
    """Expected frame-0 header text (main.rs header_label rules:
    ! B W D always incl. zeros; F/S only when present)."""
    label = f"!{counts['needs']}"
    if counts["failed"]:
        label += f"F{counts['failed']}"
    label += f"B{counts['blocked']}W{counts['working']}D{counts['done']}"
    if counts["stale"]:
        label += f"S{counts['stale']}"
    return label


_HEAD_RE = re.compile(
    r"cells=(\d+) display=(\d+) (\d+)x(\d+) frames=4 bytes=(\d+) "
    r"red=(true|false) amber=(true|false) errors=(\d+) as_of=(\d+) "
    r"triage=!(\d+) F(\d+) B(\d+) W(\d+) D(\d+) S(\d+)")
_LEGEND_RE = re.compile(r"(\S+) (\S+) age=(-?\d+)s x(\d+) (.*)")


def parse_render(stdout):
    lines = stdout.splitlines()
    m = _HEAD_RE.match(lines[0]) if lines else None
    if not m:
        raise ValueError(f"unparsable render head: {lines[:1]}")
    g = m.groups()
    legend = []
    for line in lines[1:]:
        lm = _LEGEND_RE.match(line)
        if not lm:
            raise ValueError(f"unparsable legend line: {line!r}")
        status, age = lm.group(2), int(lm.group(3))
        band = "stale" if status == "working" and age > 900 else status
        legend.append({"id": lm.group(1), "status": status, "band": band,
                       "age": age, "x": int(lm.group(4)),
                       "note": lm.group(5)})
    return {"cells": int(g[0]), "display": int(g[1]),
            "width": int(g[2]), "height": int(g[3]), "bytes": int(g[4]),
            "errors": int(g[7]),
            "triage": {"needs": int(g[9]), "failed": int(g[10]),
                       "blocked": int(g[11]), "working": int(g[12]),
                       "done": int(g[13]), "stale": int(g[14])},
            "legend": legend}


def gif_dims_frames(path):
    with open(path, "rb") as fh:
        head = fh.read(10)
    width = head[6] | (head[7] << 8)
    height = head[8] | (head[9] << 8)
    frames = None
    try:
        from PIL import Image
        with Image.open(path) as im:
            frames = im.n_frames
    except Exception:
        frames = None  # Pillow absent: frame count unverified, labelled
    return width, height, frames


def ocr_header(path, expected_label):
    """Decode frame-0 header glyphs from pixels. Returns the decoded
    string, or None when Pillow is unavailable."""
    try:
        from PIL import Image
    except ImportError:
        return None
    with Image.open(path) as im:
        im.seek(0)
        rgb = im.convert("RGB")
        width = im.size[0]
    scale = 2 if len(expected_label) * 12 + 38 <= width else 1
    adv = 12 if scale == 2 else 6
    strip = Counter(rgb.crop((0, 0, width, 14)).getdata())
    ink = strip.most_common(2)[1][0]
    out = ""
    for j in range(len(expected_label)):
        pat = tuple("".join(
            "1" if rgb.getpixel((3 + j * adv + rx * scale,
                                 2 + ry * scale)) == ink else "0"
            for rx in range(5)) for ry in range(5))
        out += _GLYPH_REV.get(pat, "?")
    return out


def quota_violations(legend, truth, rows, now):
    """Exception-first quota + representation invariants. Returns a
    list of violation strings (empty = quota holds)."""
    v = []
    if len(legend) > DISPLAY_CAP:
        v.append(f"display {len(legend)} > cap {DISPLAY_CAP}")
    rep = Counter()
    for c in legend:
        rep[c["band"]] += c["x"]
    truth_bands = {b: truth["bands"].get(b, 0) for b in RANK}
    if dict(rep) != {b: n for b, n in truth_bands.items() if n}:
        v.append(f"representation {dict(rep)} != truth {truth_bands}")
    ranks = [RANK[c["band"]] for c in legend]
    if ranks != sorted(ranks):
        v.append(f"urgency order broken: {ranks}")
    indiv = Counter(c["band"] for c in legend if c["x"] == 1)
    folded = {c["band"] for c in legend if c["x"] > 1}
    if folded & set(EXCEPTIONS) and (indiv["working"] or indiv["stale"]):
        v.append(f"working/stale individual cells ({indiv['working']}/"
                 f"{indiv['stale']}) while exceptions folded {folded}")
    if "stale" in folded and indiv["working"]:
        v.append(f"fresh working individual cells ({indiv['working']}) "
                 f"while stale folded")
    if truth["lanes"] > 24 and indiv["done"]:
        v.append(f"done individual cells ({indiv['done']}) past 24 lanes")
    for band in EXCEPTIONS:
        total = truth_bands[band]
        if total >= 40 and indiv[band] < 10:
            v.append(f"{band}: only {indiv[band]} individual of {total}")
        if total:
            members = [r for r in truth["latest"].values()
                       if band_of(r, now) == band]
            members.sort(key=lambda r: (r["ts"], r["agent"], r["lane"]))
            indiv_ids = {c["id"] for c in legend
                         if c["x"] == 1 and c["band"] == band}
            newest = members[-1]
            if f"{newest['agent']}/{newest['lane']}" not in indiv_ids:
                v.append(f"{band}: newest exception "
                         f"{newest['agent']}/{newest['lane']} folded")
            oldest = members[0]
            if band in folded and indiv[band] >= 2 and \
                    f"{oldest['agent']}/{oldest['lane']}" not in indiv_ids:
                v.append(f"{band}: oldest waiting "
                         f"{oldest['agent']}/{oldest['lane']} folded")
    return v


def write_jsonl(path, rows):
    text = "\n".join(json.dumps(r) for r in rows) + "\n"
    with open(path, "w") as fh:
        fh.write(text)
    return hashlib.sha256(text.encode()).hexdigest(), len(text.encode())


def render_case(binp, workdir, n, repeats=5, seed=SEED):
    rows = gen_fleet(n, seed=seed)
    truth = ground_truth(rows, NOW)
    jl = os.path.join(workdir, f"fleet{n}.jsonl")
    gif = os.path.join(workdir, f"fleet{n}.gif")
    corpus_sha, jsonl_bytes = write_jsonl(jl, rows)
    runs, parsed = [], None
    for _ in range(repeats):
        r = run_timed([binp, jl, gif, str(NOW)])
        assert r["rc"] == 0, r["stderr"]
        runs.append(r)
        parsed = parse_render(r["stdout"])
    label = header_label(truth["counts"])
    ocr = ocr_header(gif, label)
    width, height, frames = gif_dims_frames(gif)
    case = {
        "lanes": n, "seed": seed, "corpus_sha256": corpus_sha,
        "jsonl_bytes": jsonl_bytes, "truth": truth["counts"],
        "bands": truth["bands"], "header_label": label, "ocr_label": ocr,
        "display": parsed["display"], "width": width, "height": height,
        "frames": frames, "gif_bytes": os.path.getsize(gif),
        "render_wall_ms_median": statistics.median(r["wall_ms"] for r in runs),
        "render_wall_ms_max": max(r["wall_ms"] for r in runs),
        "render_cpu_ms_median": statistics.median(r["cpu_ms"] for r in runs),
        "render_cpu_ms_max": max(r["cpu_ms"] for r in runs),
        "maxrss_mb": max(r["maxrss_mb"] for r in runs),
        "triage_stdout": parsed["triage"],
        "indiv_by_band": dict(Counter(c["band"] for c in parsed["legend"]
                                      if c["x"] == 1)),
        "summary_by_band": {c["band"]: c["x"] for c in parsed["legend"]
                            if c["x"] > 1},
        "quota_violations": quota_violations(parsed["legend"], truth,
                                             rows, NOW),
        "violations": [],
    }
    if parsed["cells"] != n or parsed["triage"] != truth["counts"]:
        case["violations"].append(
            f"stdout triage {parsed['triage']} != truth {truth['counts']}")
    if ocr is not None and ocr != label:
        case["violations"].append(f"frame-0 OCR {ocr!r} != label {label!r}")
    if case["gif_bytes"] > GIF_KILL_BYTES:
        case["violations"].append(
            f"GIF {case['gif_bytes']}B > kill line {GIF_KILL_BYTES}B")
    case["violations"] += case["quota_violations"]

    # Same-triage append: re-check-in a done lane (folded in the done
    # summary past 24 lanes; counts/header color unchanged, identities
    # unchanged) -> must micro-stack, bounded bytes, frame 0 still exact.
    done_row = next(r for r in rows if r["status"] == "done")
    with open(jl, "a") as fh:
        fh.write(json.dumps({**done_row, "ts": NOW + 30, "seq": n + 1}) + "\n")
    before = os.path.getsize(gif)
    r = run_timed([binp, "append", jl, gif, done_row["agent"],
                   done_row["lane"], str(NOW + 30)])
    assert r["rc"] == 0, r["stderr"]
    micro = r["stdout"].startswith("append ")
    delta = os.path.getsize(gif) - before
    _, _, frames_after = gif_dims_frames(gif)
    ocr_after = ocr_header(gif, label)
    case["append_same_triage"] = {
        "micro": micro, "bytes_added": delta, "wall_ms": r["wall_ms"],
        "cpu_ms": r["cpu_ms"], "frames": frames_after,
        "ocr_label_after": ocr_after}
    if not micro:
        case["violations"].append("same-triage append compacted, not micro")
    if not 0 < delta <= APPEND_KILL_BYTES:
        case["violations"].append(
            f"append +{delta}B outside (0, {APPEND_KILL_BYTES}] kill line")
    if ocr_after is not None and ocr_after != label:
        case["violations"].append(
            f"frame-0 OCR after micro-append {ocr_after!r} != {label!r}")

    # Triage-changing append: brand-new needs_human lane -> must compact
    # (full re-render, frame 0 counts current), never micro-stack stale.
    with open(jl, "a") as fh:
        fh.write(json.dumps({"agent": "zz", "lane": "new-need",
                             "status": "needs_human", "note": "stress",
                             "ts": NOW + 40, "seq": n + 2}) + "\n")
    r = run_timed([binp, "append", jl, gif, "zz", "new-need", str(NOW + 40)])
    assert r["rc"] == 0, r["stderr"]
    truth2_counts = dict(truth["counts"], needs=truth["counts"]["needs"] + 1)
    label2 = header_label(truth2_counts)
    ocr2 = ocr_header(gif, label2)
    _, _, frames2 = gif_dims_frames(gif)
    case["append_triage_change"] = {
        "compacted": r["stdout"].startswith("cells="),
        "gif_bytes": os.path.getsize(gif), "wall_ms": r["wall_ms"],
        "cpu_ms": r["cpu_ms"], "frames": frames2, "ocr_label": ocr2,
        "header_label": label2}
    if not case["append_triage_change"]["compacted"]:
        case["violations"].append("triage-changing append did not compact")
    if ocr2 is not None and ocr2 != label2:
        case["violations"].append(
            f"frame-0 OCR after compaction {ocr2!r} != {label2!r}")
    if case["append_triage_change"]["gif_bytes"] > GIF_KILL_BYTES:
        case["violations"].append("compacted GIF over kill line")
    return case


def history_case(binp, workdir, lanes=1000, depth=10):
    """Deep history: lanes x depth rows, latest (max seq) wins."""
    rows, seq = [], 0
    cycle = ["working", "blocked", "done", "failed", "working"]
    for d in range(depth):
        for i in range(lanes):
            seq += 1
            final = d == depth - 1
            status = ("needs_human" if i % 100 == 0 else "working") \
                if final else cycle[(i + d) % len(cycle)]
            rows.append({"agent": f"a{i % 37}", "lane": f"lane-{i}",
                         "status": status, "note": "synthetic history",
                         "ts": NOW - 600 + d * 10, "seq": seq})
    truth = ground_truth(rows, NOW)
    jl = os.path.join(workdir, "history.jsonl")
    gif = os.path.join(workdir, "history.gif")
    _, jsonl_bytes = write_jsonl(jl, rows)
    r = run_timed([binp, jl, gif, str(NOW)])
    assert r["rc"] == 0, r["stderr"]
    parsed = parse_render(r["stdout"])
    label = header_label(truth["counts"])
    ocr = ocr_header(gif, label)
    violations = []
    if parsed["cells"] != lanes or parsed["triage"] != truth["counts"]:
        violations.append(f"history triage {parsed['triage']} != "
                          f"truth {truth['counts']}")
    if ocr is not None and ocr != label:
        violations.append(f"history OCR {ocr!r} != {label!r}")
    return {"lanes": lanes, "depth": depth, "rows": len(rows),
            "jsonl_bytes": jsonl_bytes, "truth": truth["counts"],
            "display": parsed["display"], "gif_bytes": os.path.getsize(gif),
            "wall_ms": r["wall_ms"], "cpu_ms": r["cpu_ms"],
            "maxrss_mb": r["maxrss_mb"], "ocr_label": ocr,
            "header_label": label, "violations": violations}


def distinct_agent_case(binp, workdir, n=6000):
    """Worst-ish summary shape: every lane its own agent."""
    rows = gen_fleet(n, agents=n)
    truth = ground_truth(rows, NOW)
    jl = os.path.join(workdir, "distinct.jsonl")
    gif = os.path.join(workdir, "distinct.gif")
    write_jsonl(jl, rows)
    r = run_timed([binp, jl, gif, str(NOW)])
    assert r["rc"] == 0, r["stderr"]
    parsed = parse_render(r["stdout"])
    violations = []
    if parsed["triage"] != truth["counts"]:
        violations.append("distinct-agent triage != truth")
    return {"lanes": n, "agents": n, "truth": truth["counts"],
            "display": parsed["display"], "gif_bytes": os.path.getsize(gif),
            "wall_ms": r["wall_ms"], "cpu_ms": r["cpu_ms"],
            "maxrss_mb": r["maxrss_mb"], "violations": violations}


def _seed_checkin_dir(binp, workdir, tag, seed_lanes, seed=7):
    """Scratch dir with real checkin.sh + main.rs + binary + seeded
    checkins.jsonl/fleet.gif. Binary mtime is bumped past main.rs so
    checkin.sh does not rebuild it (that path is install-tested)."""
    d = os.path.join(workdir, tag)
    os.makedirs(d)
    shutil.copy(os.path.join(ROOT, "checkin.sh"), d)
    shutil.copy(os.path.join(ROOT, "main.rs"), d)
    shutil.copy(binp, os.path.join(d, "fleet-gif"))
    mt = os.path.getmtime(os.path.join(d, "main.rs"))
    os.utime(os.path.join(d, "fleet-gif"), (mt + 5, mt + 5))
    now = int(time.time())
    rng = random.Random(seed)
    rows = []
    for i in range(seed_lanes):
        status = rng.choices(
            ["working", "done", "blocked", "needs_human", "failed"],
            weights=[45, 30, 10, 8, 7])[0]
        rows.append({"agent": f"a{i % 37}", "lane": f"lane-{i}",
                     "status": status, "note": "seed",
                     "ts": now - rng.randint(5, 600), "seq": i + 1})
    write_jsonl(os.path.join(d, "checkins.jsonl"), rows)
    subprocess.run(["./fleet-gif", "checkins.jsonl", "fleet.gif", str(now)],
                   cwd=d, check=True, capture_output=True)
    return d, rows


def checkin_cpu_case(binp, workdir, seed_lanes=6000):
    """Sequential end-to-end checkin.sh CPU at scale: same-triage
    re-check-in (micro-append) vs new lane (compaction)."""
    d, rows = _seed_checkin_dir(binp, workdir, "checkin-cpu", seed_lanes)
    working = [r for r in rows if r["status"] == "working"][:3]
    same = [run_timed(["./checkin.sh", r["agent"], r["lane"], "working",
                       "stress same-triage"], cwd=d) for r in working]
    new = [run_timed(["./checkin.sh", "newagent", f"new-{i}", "working",
                      "stress new lane"], cwd=d) for i in range(3)]
    for r in same + new:
        assert r["rc"] == 0, r["stderr"]
    return {"seed_lanes": seed_lanes,
            "same_triage_cpu_ms_median":
                statistics.median(r["cpu_ms"] for r in same),
            "same_triage_wall_ms_median":
                statistics.median(r["wall_ms"] for r in same),
            "new_lane_cpu_ms_median":
                statistics.median(r["cpu_ms"] for r in new),
            "new_lane_wall_ms_median":
                statistics.median(r["wall_ms"] for r in new)}


def burst_case(binp, workdir, jobs_n=48, seed_lanes=1000,
               lock_timeout=None, tag="burst"):
    """Parallel check-in burst against a seeded fleet. lock_timeout
    None = checkin.sh default (10 s); a short value forces spooling."""
    d, seed_rows = _seed_checkin_dir(binp, workdir, tag, seed_lanes)
    third = jobs_n // 3
    jobs = []
    for i in range(third):
        jobs.append((f"burst-a{i}", f"need-{i}", "needs_human",
                     f"burst-need-{i}"))
    for i in range(third):
        jobs.append((f"burst-b{i}", f"work-{i}", "working",
                     f"burst-work-{i}"))
    for i in range(jobs_n - 2 * third):
        jobs.append((f"a{i % 37}", f"lane-{i}",
                     ["needs_human", "failed", "blocked"][i % 3],
                     f"burst-flip-{i}"))
    env = dict(os.environ)
    if lock_timeout is None:
        env.pop("FLEET_LOCK_TIMEOUT", None)
    else:
        env["FLEET_LOCK_TIMEOUT"] = str(lock_timeout)

    def run(job):
        t0 = time.perf_counter()
        o = subprocess.run(["./checkin.sh", *job], cwd=d, env=env,
                           capture_output=True, text=True)
        return o.returncode, time.perf_counter() - t0

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=jobs_n) as ex:
        results = list(ex.map(run, jobs))
    wall = time.perf_counter() - t0
    # One drain check-in: flushes any spool rows into checkins.jsonl.
    drain = subprocess.run(
        ["./checkin.sh", "drain", "drain-lane", "working", "drain"],
        cwd=d, env=env, capture_output=True, text=True)
    burst_end = int(time.time())

    with open(os.path.join(d, "checkins.jsonl")) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    note_counts = Counter((r["agent"], r["lane"], r["note"]) for r in rows)
    lost = [j for j in jobs if note_counts[(j[0], j[1], j[3])] == 0]
    duplicated = [j for j in jobs if note_counts[(j[0], j[1], j[3])] > 1]
    lost_needs = [j for j in lost if j[2] == "needs_human"]
    seqs = [r["seq"] for r in rows]
    seq_contiguous = sorted(seqs) == list(range(1, len(rows) + 1))
    seq_monotonic = seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    spool_left = os.path.exists(os.path.join(d, "checkins.spool.jsonl"))

    # Expected final state: seed + every job + drain, regardless of
    # what actually landed (that difference is the loss signal).
    expected = {(r["agent"], r["lane"]): dict(r) for r in seed_rows}
    for agent, lane, status, note in jobs:
        expected[(agent, lane)] = {"agent": agent, "lane": lane,
                                   "status": status, "note": note,
                                   "ts": burst_end, "seq": 10 ** 9}
    expected[("drain", "drain-lane")] = {
        "agent": "drain", "lane": "drain-lane", "status": "working",
        "note": "drain", "ts": burst_end, "seq": 10 ** 9}
    truth = ground_truth(list(expected.values()), burst_end)
    label = header_label(truth["counts"])
    r = run_timed(["./fleet-gif", "checkins.jsonl", "fleet.gif",
                   str(burst_end)], cwd=d)
    parsed = parse_render(r["stdout"])
    ocr = ocr_header(os.path.join(d, "fleet.gif"), label)

    violations = []
    if lost:
        violations.append(f"{len(lost)} burst rows lost after drain: {lost}")
    if duplicated:
        violations.append(f"duplicated burst rows: {duplicated}")
    if not seq_contiguous or not seq_monotonic:
        violations.append(f"seq integrity broken (contiguous="
                          f"{seq_contiguous} monotonic={seq_monotonic})")
    if drain.returncode != 0:
        violations.append(f"drain check-in rc={drain.returncode}")
    if parsed["triage"] != truth["counts"]:
        violations.append(f"final triage {parsed['triage']} != expected "
                          f"{truth['counts']}")
    if ocr is not None and ocr != label:
        violations.append(f"final frame-0 OCR {ocr!r} != {label!r}")
    return {"jobs": jobs_n, "seed_lanes": seed_lanes,
            "lock_timeout": lock_timeout if lock_timeout is not None
            else "default(10s)",
            "wall_s": wall, "rc_counts": dict(Counter(
                rc for rc, _ in results)),
            "max_job_wall_s": max(w for _, w in results),
            "rows": len(rows), "expected_rows": seed_lanes + jobs_n + 1,
            "lost": [list(j) for j in lost],
            "lost_needs_human": [list(j) for j in lost_needs],
            "duplicated": [list(j) for j in duplicated],
            "seq_contiguous": seq_contiguous,
            "seq_monotonic": seq_monotonic, "spool_left": spool_left,
            "final_truth": truth["counts"], "final_triage": parsed["triage"],
            "final_ocr": ocr, "final_label": label,
            "gif_bytes": os.path.getsize(os.path.join(d, "fleet.gif")),
            "violations": violations}


def findings(report):
    """Non-fatal findings: documented-range / kill-line observations
    that need a doc fix or a quiet-host re-measure, not a red bench."""
    out = []
    for c in report["sizes"]:
        delta = c["append_same_triage"]["bytes_added"]
        if delta > APPEND_DOC_MAX:
            out.append(
                f"D2 append +{delta}B at {c['lanes']} lanes exceeds the "
                f"documented +357-{APPEND_DOC_MAX}B range (kill line "
                f"{APPEND_KILL_BYTES}B not breached)")
    cpu = report.get("checkin_cpu")
    if cpu:
        for kind in ("same_triage", "new_lane"):
            ms = cpu[f"{kind}_cpu_ms_median"]
            if ms > CHECKIN_CPU_KILL_MS:
                out.append(
                    f"D3 check-in CPU median {ms:.0f}ms ({kind}, "
                    f"{cpu['seed_lanes']} lanes) over the "
                    f"{CHECKIN_CPU_KILL_MS}ms kill line on this host; "
                    f"re-measure on a quiet host before quoting")
    return out


def run_all(sizes=(100, 1000, 6000), repeats=5, burst_jobs=48,
            burst_lanes=1000, burst_timeout=None, skip_burst=False,
            keep=False):
    workdir = tempfile.mkdtemp(prefix="fleet-stress-", dir=ROOT)
    try:
        binp, build_s = build_binary(workdir)
        report = {"seed": SEED, "now": NOW, "build_s": build_s,
                  "binary": binp if os.environ.get("FLEET_GIF_BIN")
                  else "built from main.rs (rustc -O)",
                  "sizes": [render_case(binp, workdir, n, repeats)
                            for n in sizes],
                  "history": history_case(binp, workdir),
                  "distinct_agents": distinct_agent_case(binp, workdir),
                  "checkin_cpu": checkin_cpu_case(
                      binp, workdir, seed_lanes=max(sizes)),
                  "burst": None if skip_burst else burst_case(
                      binp, workdir, jobs_n=burst_jobs,
                      seed_lanes=burst_lanes, lock_timeout=burst_timeout)}
        report["findings"] = findings(report)
        report["violations"] = (
            [f"{c['lanes']} lanes: {v}" for c in report["sizes"]
             for v in c["violations"]]
            + [f"history: {v}" for v in report["history"]["violations"]]
            + [f"distinct-agents: {v}"
               for v in report["distinct_agents"]["violations"]]
            + ([f"burst: {v}" for v in report["burst"]["violations"]]
               if report["burst"] else []))
        if keep:
            report["workdir"] = workdir
        return report
    finally:
        if not keep:
            shutil.rmtree(workdir, ignore_errors=True)


def print_report(report):
    print(f"fleet-gif stress (synthetic, seed={report['seed']}, "
          f"epoch={report['now']}, build={report['build_s']:.1f}s)")
    print(f"{'lanes':>6} {'render wall med/max':>20} {'cpu med':>8} "
          f"{'gif B':>7} {'canvas':>8} {'disp':>4} {'append B':>8} "
          f"{'compact B':>9} {'rss MB':>6}  frame0 OCR")
    for c in report["sizes"]:
        print(f"{c['lanes']:>6} "
              f"{c['render_wall_ms_median']:>9.0f}/{c['render_wall_ms_max']:<10.0f} "
              f"{c['render_cpu_ms_median']:>7.0f}m "
              f"{c['gif_bytes']:>7} {c['width']}x{c['height']:<5} "
              f"{c['display']:>4} "
              f"+{c['append_same_triage']['bytes_added']:<7} "
              f"{c['append_triage_change']['gif_bytes']:>9} "
              f"{c['maxrss_mb']:>6.1f}  {c['ocr_label']} "
              f"(truth {c['header_label']})")
        print(f"       indiv={c['indiv_by_band']} "
              f"summaries={c['summary_by_band']} "
              f"sha256={c['corpus_sha256'][:16]}")
    h = report["history"]
    print(f"history {h['lanes']} lanes x{h['depth']} rows={h['rows']} "
          f"jsonl={h['jsonl_bytes']}B wall={h['wall_ms']:.0f}ms "
          f"cpu={h['cpu_ms']:.0f}ms gif={h['gif_bytes']}B "
          f"ocr={h['ocr_label']}")
    da = report["distinct_agents"]
    print(f"distinct-agents {da['lanes']} lanes/{da['agents']} agents "
          f"wall={da['wall_ms']:.0f}ms cpu={da['cpu_ms']:.0f}ms "
          f"gif={da['gif_bytes']}B rss={da['maxrss_mb']:.1f}MB")
    cpu = report["checkin_cpu"]
    print(f"checkin.sh CPU at {cpu['seed_lanes']} lanes: same-triage "
          f"median {cpu['same_triage_cpu_ms_median']:.0f}ms cpu / "
          f"{cpu['same_triage_wall_ms_median']:.0f}ms wall; new-lane "
          f"{cpu['new_lane_cpu_ms_median']:.0f}ms cpu / "
          f"{cpu['new_lane_wall_ms_median']:.0f}ms wall")
    b = report["burst"]
    if b:
        print(f"burst {b['jobs']} jobs on {b['seed_lanes']} lanes "
              f"(lock timeout {b['lock_timeout']}): wall={b['wall_s']:.1f}s "
              f"rc={b['rc_counts']} rows={b['rows']}/{b['expected_rows']} "
              f"lost={len(b['lost'])} (needs_human "
              f"{len(b['lost_needs_human'])}) dup={len(b['duplicated'])} "
              f"seq_contiguous={b['seq_contiguous']} "
              f"seq_monotonic={b['seq_monotonic']} "
              f"spool_left={b['spool_left']} final_ocr={b['final_ocr']}")
    for f in report["findings"]:
        print(f"FINDING {f}")
    for v in report["violations"]:
        print(f"VIOLATION {v}")
    print("STRESS " + ("FAIL" if report["violations"] else "PASS")
          + f" ({len(report['violations'])} violations, "
            f"{len(report['findings'])} findings)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sizes", default="100,1000,6000")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--burst", type=int, default=48, help="burst jobs")
    ap.add_argument("--burst-lanes", type=int, default=1000)
    ap.add_argument("--burst-timeout", type=float, default=None,
                    help="FLEET_LOCK_TIMEOUT for burst (default: unset=10s)")
    ap.add_argument("--skip-burst", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep scratch dir")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = run_all(
        sizes=tuple(int(s) for s in args.sizes.split(",")),
        repeats=args.repeats, burst_jobs=args.burst,
        burst_lanes=args.burst_lanes, burst_timeout=args.burst_timeout,
        skip_burst=args.skip_burst, keep=args.keep)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_report(report)
        if args.keep:
            print(f"scratch kept: {report['workdir']}")
    return 1 if report["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
