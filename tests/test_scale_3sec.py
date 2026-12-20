#!/usr/bin/env python3
"""Scale (100+ lanes) + 3-second-comprehension PROXY test -- MICRO mode.

This file asserts the opt-in cryptic grid (FLEET_MICRO=1): 60-cell cap,
coded-header OCR, narrow-theme widening, <650B appends. The human-first
default (400px plain-word rows, 18 named + summaries) is asserted in
tests/test_human_legibility.py; do not read micro bounds as human ones.

SYNTHETIC fleets only. The proxy checks machine-measurable preconditions
for a 3-second glance -- display cap, exception visibility, first-frame
triage, shape/color distinctness, contrast, bounded append bytes. It does
NOT prove any human comprehends anything in 3 seconds; that claim stays
UNPROVEN until the human protocol in docs/THREE-SECOND-TEST.md is run.
"""
import json, os, re, shutil, subprocess, tempfile, time
from collections import Counter
from PIL import Image
os.environ["FLEET_VERBOSE"]="1"
os.environ["FLEET_MICRO"]="1"  # micro grid scale/quota/OCR (see docstring)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1797523038
RED, AMBER, GREEN = (210, 35, 35), (240, 210, 40), (34, 160, 70)
FILL = {"needs_human": RED, "failed": (185, 40, 140), "blocked": (215, 125, 25),
        "stale": AMBER, "working": GREEN, "done": (45, 95, 180)}
RANK = {"needs_human": 0, "failed": 1, "blocked": 2, "stale": 3,
        "working": 4, "done": 5}
d = tempfile.mkdtemp(prefix="fleet-scale-test-", dir=ROOT)
metrics = []

def lanes(spec):
    """spec: (label, status, n, age_s). Distinct lane names per band."""
    out = []
    for label, status, n, age in spec:
        for i in range(n):
            out.append({"agent": f"a{i % 10}", "lane": f"{label}-{i}",
                        "status": status, "note": "synthetic",
                        "ts": NOW - age - i})
    return out

try:
    binp = os.environ.get("FLEET_GIF_BIN") or os.path.join(d, "fleet-gif")
    if not os.environ.get("FLEET_GIF_BIN"):
        rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
        subprocess.run([rustc, "-O", "-o", binp, os.path.join(ROOT, "main.rs")],
                       check=True, capture_output=True)

    def render(rows, name, now=NOW, extra=()):
        jl, gif = os.path.join(d, name + ".jsonl"), os.path.join(d, name + ".gif")
        open(jl, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
        t0 = time.time()
        o = subprocess.run([binp, *extra, jl, gif, str(now)],
                           check=True, capture_output=True, text=True)
        return jl, gif, o.stdout, time.time() - t0

    def legend(out):
        cells = []
        for line in out.splitlines()[1:]:
            m = re.match(r"(\S+) (\S+) age=(-?\d+)s x(\d+) (.*)", line)
            assert m, line
            band = "stale" if m.group(2) == "working" and int(m.group(3)) > 900 \
                else m.group(2)
            cells.append({"id": m.group(1), "status": m.group(2), "band": band,
                          "age": int(m.group(3)), "x": int(m.group(4)),
                          "note": m.group(5)})
        return cells

    def head(out):
        m = re.match(r"cells=(\d+) display=(\d+) (\d+)x(\d+) frames=4 bytes=(\d+)",
                     out)
        assert m, out
        return tuple(int(m.group(i)) for i in range(1, 6))

    def frame0(gif):
        im = Image.open(gif); im.seek(0)
        return im, im.convert("RGB")

    def cell_fills(gif, ncells):
        """Most-common color per cell (default theme 40x24, gap 2, header 14)."""
        im, rgb = frame0(gif)
        cols = (im.size[0] - 2) // 42
        fills = []
        for i in range(ncells):
            x0, y0 = 2 + (i % cols) * 42, 16 + (i // cols) * 26
            crop = rgb.crop((x0, y0, x0 + 40, y0 + 24))
            fills.append(Counter(crop.getdata()).most_common(1)[0][0])
        return fills

    # 5x5 glyph templates (main.rs) for OCR-ing counts out of the IMAGE:
    # exactness is asserted on pixels, not on stdout.
    GLYPH = {
        "!": ["00100","00100","00100","00000","00100"],
        "F": ["11111","10000","11110","10000","10000"],
        "B": ["11110","10001","11110","10001","11110"],
        "W": ["10001","10001","10101","10101","01010"],
        "D": ["11110","10001","10001","10001","11110"],
        "S": ["01111","10000","01110","00001","11110"],
        "E": ["11111","10000","11110","10000","11111"],
        "0": ["01110","10001","10011","10101","01110"],
        "1": ["00100","01100","00100","00100","01110"],
        "2": ["01110","10001","00010","00100","11111"],
        "3": ["11110","00001","01110","00001","11110"],
        "4": ["00010","00110","01010","11111","00010"],
        "5": ["11111","10000","11110","00001","11110"],
        "6": ["01110","10000","11110","10001","01110"],
        "7": ["11111","00001","00010","00100","00100"],
        "8": ["01110","10001","01110","10001","01110"],
        "9": ["01110","10001","01111","00001","01110"]}

    def ocr(pixels, label):
        out = ""
        for pat in pixels:
            match = [c for c, g in GLYPH.items() if g == pat]
            assert match, (label, pat)  # clipped/abbreviated glyph
            out += match[0]
        assert out == label, (out, label)

    def ocr_header(gif, label):
        im, rgb = frame0(gif)
        w = im.size[0]
        scale = 2 if len(label) * 12 + 38 <= w else 1  # header_h=14 here
        adv = 12 if scale == 2 else 6
        ink = Counter(rgb.crop((0, 0, w, 14)).getdata()).most_common(2)[1][0]
        ocr([["".join("1" if rgb.getpixel(
                (3 + j * adv + rx * scale, 2 + ry * scale)) == ink else "0"
                for rx in range(5)) for ry in range(5)]
             for j in range(len(label))], label)

    def ocr_summary(gif, idx, cols, cw, count, ch=24):
        im, rgb = frame0(gif)
        x0, y0 = 2 + (idx % cols) * (cw + 2), 16 + (idx // cols) * (ch + 2)
        s = str(count)
        big = count < 100 and 15 + (len(s) - 1) * 11 + 10 <= cw
        # digit ink is palette bg or ink, whichever contrasts the fill
        region = rgb.crop((x0, y0, x0 + cw, y0 + ch))
        cand = [c for c in ((18, 20, 26), (240, 242, 245))
                if c in Counter(region.getdata())]
        assert len(cand) == 1, cand
        ink = cand[0]
        pats = []
        for j in range(len(s)):
            if big:
                gx, gy, sc, adv = x0 + 15, y0 + 4, 2, 11
            else:
                gx, gy, sc, adv = x0 + 12, y0 + 14, 1, 5
            pats.append(["".join("1" if rgb.getpixel(
                (gx + j * adv + rx * sc, gy + ry * sc)) == ink else "0"
                for rx in range(5)) for ry in range(5)])
        ocr(pats, s)

    def check_scale(rows, name, expect_bands):
        jl, gif, out, dt = render(rows, name)
        cells_n, disp, w, h, nbytes = head(out)
        assert cells_n == len(rows), out.splitlines()[0]
        # bounded display + canvas however large the fleet (no height wrap)
        assert disp <= 60, (name, disp)
        assert (w, h) == Image.open(gif).size and w <= 8192 and h <= 8192
        assert w <= 338 and h <= 224, (name, w, h)  # default-theme cap
        # every lane represented exactly once: individual or its band summary
        leg = legend(out)
        assert len(leg) == disp
        rep = Counter()
        for c in leg:
            rep[c["band"]] += c["x"]
        truth = Counter()
        for r in rows:
            band = "stale" if r["status"] == "working" and NOW - r["ts"] > 900 \
                else r["status"]
            truth[band] += 1
        assert rep == truth, (name, rep, truth)  # exceptions never dropped
        # urgency order: bands non-decreasing, worst band first cell
        ranks = [RANK[c["band"]] for c in leg]
        assert ranks == sorted(ranks), (name, ranks)
        assert leg[0]["band"] == min(expect_bands, key=RANK.get), (name, leg[0])
        # summary cells name their agent groups in the legend
        for c in leg:
            if c["x"] > 1:
                assert "collapsed [" in c["note"] and "a" in c["note"], c
        metrics.append(f"{name}: cells={cells_n} display={disp} {w}x{h} "
                       f"{nbytes}B render={dt*1000:.0f}ms rep={dict(rep)}")
        return jl, gif, out, leg

    # --- scale scenarios -------------------------------------------------
    mixed = lanes([("need", "needs_human", 5, 10), ("fail", "failed", 5, 10),
                   ("block", "blocked", 10, 10), ("stale", "working", 20, 2000),
                   ("fresh", "working", 60, 10), ("done", "done", 50, 10)])
    jl, gif, out, leg = check_scale(mixed, "mixed150",
                                    ["needs_human", "failed", "blocked",
                                     "stale", "working", "done"])
    assert "triage=!5 F5 B10 W80 D50 S20" in out, out.splitlines()[0]
    _, _, _, leg100 = check_scale(
        lanes([("need", "needs_human", 100, 10)]), "needs100",
        ["needs_human"])
    indiv100 = {c["id"].split("/")[1] for c in leg100 if c["x"] == 1}
    # newest exception (need-0) AND oldest waiting (need-99) individual;
    # only the middle folds into the summary
    assert "need-0" in indiv100 and "need-99" in indiv100, sorted(indiv100)[:5]
    assert any(c["x"] == 41 for c in leg100), leg100[-1]
    check_scale(lanes([("block", "blocked", 60, 10),
                       ("stale", "working", 60, 2000),
                       ("done", "done", 60, 10)]), "mix180",
                ["blocked", "stale", "done"])
    jl1k, gif1k, out1k, _ = check_scale(
        lanes([("fresh", "working", 500, 10), ("done", "done", 500, 10)]),
        "fleet1000", ["working", "done"])
    check_scale(lanes([("done", "done", 200, 10)]), "done200", ["done"])

    # --- append bytes bounded at scale (no full re-render) ---------------
    def append(jl, gif, agent, lane, status, ts):
        open(jl, "a").write(json.dumps(
            {"agent": agent, "lane": lane, "status": status,
             "note": "synthetic update", "ts": ts}) + "\n")
        before = Image.open(gif).n_frames
        o = subprocess.run([binp, "append", jl, gif, agent, lane, str(ts)],
                           check=True, capture_output=True, text=True)
        assert o.stdout.startswith("append "), o.stdout + o.stderr  # micro, not compaction
        delta = int(o.stdout.split("bytes_added=")[1].split()[0])
        return delta, Image.open(gif).n_frames - before, o.stdout

    # folded lane (inside done summary) at 150 lanes
    delta150, dframes, _ = append(jl, gif, "a0", "done-0", "done", NOW + 30)
    assert 0 < delta150 < 650 and dframes == 2, (delta150, dframes)
    # same at 1000 lanes: bounded = does not grow with fleet size
    delta1k, dframes, _ = append(jl1k, gif1k, "a0", "fresh-0", "working", NOW + 30)
    assert 0 < delta1k < 650 and dframes == 2, (delta1k, dframes)
    assert delta1k < 2 * delta150, (delta150, delta1k)
    # K1 at scale: a count-move (done->working, W70 D90 -> W71 D89) changes
    # triage, so append must COMPACT -- frame 0 counts current -- not
    # micro-stack over a stale frame 0. File stays cap-bounded.
    jl2, gif2, _, _ = check_scale(
        lanes([("done", "done", 90, 100), ("fresh", "working", 70, 10)]),
        "countmove160", ["working", "done"])
    open(jl2, "a").write(json.dumps(
        {"agent": "a0", "lane": "done-0", "status": "working",
         "note": "synthetic update", "ts": NOW + 30}) + "\n")
    o = subprocess.run([binp, "append", jl2, gif2, "a0", "done-0",
                        str(NOW + 30)], check=True, capture_output=True,
                       text=True)
    assert o.stdout.startswith("cells="), o.stdout + o.stderr  # compaction
    assert "triage=!0 F0 B0 W71 D89" in o.stdout, o.stdout.splitlines()[0]
    im2, rgb2 = frame0(gif2)
    assert im2.n_frames == 4 and rgb2.getpixel((1, 12)) == GREEN
    ocr_header(gif2, "!0B0W71D89")  # frame-0 header counts are the NEW counts
    compact_bytes = os.path.getsize(gif2)
    assert compact_bytes < 40000, compact_bytes  # cap-bounded full rewrite
    metrics.append(f"append same-triage: 150lanes=+{delta150}B "
                   f"1000lanes=+{delta1k}B; triage-change count-move="
                   f"compact {compact_bytes}B/4frames frame0 current")

    # --- K4 exception-first quota -----------------------------------------
    # 40 each needs/failed/blocked/working/done: exceptions fold (summary
    # x>1) yet NO working lane may take an individual cell ahead of them.
    _, _, _, legq = check_scale(
        lanes([("need", "needs_human", 40, 10), ("fail", "failed", 40, 10),
               ("block", "blocked", 40, 10), ("fresh", "working", 40, 10),
               ("done", "done", 40, 10)]),
        "quota200", ["needs_human", "failed", "blocked", "working", "done"])
    indiv = [c for c in legq if c["x"] == 1]
    assert not [c for c in indiv if c["band"] == "working"], legq
    for band, newest in (("needs_human", "need-0"), ("failed", "fail-0"),
                         ("blocked", "block-0")):
        band_indiv = [c for c in indiv if c["band"] == band]
        assert len(band_indiv) >= 10, (band, len(band_indiv))
        assert any(c["band"] == band and c["x"] > 1 for c in legq), band
        # newest exception of each band is individual, never folded
        assert newest in {c["id"].split("/")[1] for c in band_indiv}, band
    assert [c for c in legq if c["band"] == "working" and c["x"] == 40]
    metrics.append("quota200: exception indiv "
                   + ",".join(str(len([c for c in indiv
                                        if c["band"] == b]))
                              for b in ("needs_human", "failed", "blocked"))
                   + " working indiv=0 (summary x40), newest exceptions visible")

    # --- K4 exact counts >=1000 IN THE IMAGE (OCR, not stdout) ------------
    def flat(label, status, n, age=10):
        return [{"agent": f"a{i % 10}", "lane": f"{label}-{i}",
                 "status": status, "note": "synthetic", "ts": NOW - age}
                for i in range(n)]
    _, gifd, _, _ = check_scale(flat("done", "done", 1234), "done1234",
                                ["done"])
    ocr_header(gifd, "!0B0W0D1234")
    ocr_summary(gifd, 0, 4, 40, 1234)          # summary cell reads 1234
    _, gifn, _, legn = check_scale(flat("need", "needs_human", 1234),
                                   "needs1234", ["needs_human"])
    ocr_header(gifn, "!1234B0W0D0")
    assert legn[-1]["x"] == 1175, legn[-1]
    ocr_summary(gifn, 59, 8, 40, 1175)         # folded remainder exact too
    # every band >=1000 at once: header label is 30 glyphs, still exact
    rows6k = (flat("need", "needs_human", 1000) + flat("fail", "failed", 1000)
              + flat("block", "blocked", 1000)
              + flat("stale", "working", 1000, age=2000)
              + flat("fresh", "working", 1000) + flat("done", "done", 1000))
    _, gif6k, _, leg6k = check_scale(
        rows6k, "fleet6000",
        ["needs_human", "failed", "blocked", "stale", "working", "done"])
    ocr_header(gif6k, "!1000F1000B1000W2000D1000S1000")
    assert not [c for c in leg6k if c["x"] == 1
                and c["band"] in ("working", "stale")], leg6k
    metrics.append("exact counts OCR: D1234 summary, !1234 + x1175 summary, "
                   "6000-lane header !1000F1000B1000W2000D1000S1000")

    # --- K4 narrow theme: widen, never clip -------------------------------
    narrow = os.path.join(d, "narrow-theme.json")
    open(narrow, "w").write(json.dumps({"layout": {
        "grid_cols": 1, "grid_cell_w": 24, "grid_cell_h": 18,
        "grid_gap": 2, "grid_header_h": 14}}))
    rows40 = (flat("done", "done", 30) + flat("work", "working", 5)
              + flat("block", "blocked", 3) + flat("need", "needs_human", 2))
    _, gifnar, outnar, _ = render(rows40, "narrow40",
                                  extra=("--theme", narrow))
    # cols=1 kept, cells widened 24->86 so header+summary fit whole
    assert "display=11 90x269" in outnar, outnar.splitlines()[0]
    ocr_header(gifnar, "!2B3W5D30")
    ocr_summary(gifnar, 10, 1, 86, 30, ch=21)  # D30 big digits unclipped
    # narrow + >=1000: canvas widened past theme cell width, counts exact,
    # and same-triage append still micro-stacks on the widened geometry
    rows_big = flat("w", "working", 1234) + flat("done", "done", 5)
    jln, gifnb, outnb, _ = render(rows_big, "narrow1239",
                                  extra=("--theme", narrow))
    assert "display=60 322x200" in outnb, outnb.splitlines()[0]
    ocr_header(gifnb, "!0B0W1234D5")
    ocr_summary(gifnb, 58, 8, 38, 1176, ch=21)        # working-more exact
    # folded lane (inside working-more) re-checks in: same triage, same
    # identity sequence -> micro-stack on the widened geometry
    open(jln, "a").write(json.dumps(
        {"agent": "a1", "lane": "w-1", "status": "working",
         "note": "synthetic update", "ts": NOW + 30}) + "\n")
    o = subprocess.run([binp, "--theme", narrow, "append", jln, gifnb,
                        "a1", "w-1", str(NOW + 30)], check=True,
                       capture_output=True, text=True)
    assert o.stdout.startswith("append "), o.stdout + o.stderr
    assert int(o.stdout.split("bytes_added=")[1].split()[0]) < 650, o.stdout
    metrics.append("narrow theme: 90x269 header/summary OCR exact; "
                   "1239 lanes widened to 322px, x1176 exact, append micro")

    # --- 3-second proxy: first frame carries the whole story -------------
    jl3, gif3, out3, leg3 = check_scale(mixed, "glance150",
                                        ["needs_human", "failed", "blocked",
                                         "stale", "working", "done"])
    im, rgb = frame0(gif3)
    assert im.info.get("duration", 0) >= 100, im.info  # frame 0 held longest
    assert rgb.getpixel((1, 12)) == RED                 # header: human needed
    fills = cell_fills(gif3, len(leg3))
    # first cell = worst exception, steady (no flash inversion on frame 0)
    assert fills[0] == RED, fills[0]
    # every present band's fill is on frame 0, in urgency positions
    for band in ("needs_human", "failed", "blocked", "stale", "working", "done"):
        assert FILL[band] in fills, (band, Counter(fills))
    first = {b: fills.index(FILL[b]) for b in FILL}
    assert first["needs_human"] < first["failed"] < first["blocked"] \
        < first["stale"] < first["working"] < first["done"], first
    # information-load budget (design budget, NOT a human result)
    assert len(leg3) <= 60 and len(set(c["band"] for c in leg3)) <= 6
    # shape language: status cells differ by pixels, not color alone --
    # recolor-blind check: binarize each band's first cell, pairwise differ
    def shape(band):
        i = next(i for i, c in enumerate(leg3) if c["band"] == band)
        cols = (im.size[0] - 2) // 42
        x0, y0 = 2 + (i % cols) * 42, 16 + (i // cols) * 26
        crop = rgb.crop((x0, y0, x0 + 40, y0 + 24))
        return [1 if px == FILL[band] else 0 for px in crop.getdata()]
    bands = list(FILL)
    for i, a in enumerate(bands):
        for b in bands[i + 1:]:
            diff = sum(x != y for x, y in zip(shape(a), shape(b)))
            assert diff >= 20, (a, b, diff)  # glyph/frame/hatch/pause/X/ticks
    metrics.append("glance proxy: frame0 red header+needs cell, 6 band fills "
                   "in urgency order, shape diffs >=20px pairwise")

    # header contrast (WCAG ratio of header fill vs its ink, sampled live)
    def lum(px):
        f = lambda v: (v / 255 / 12.92 if v / 255 <= 0.03928
                       else ((v / 255 + 0.055) / 1.055) ** 2.4)
        return 0.2126 * f(px[0]) + 0.7152 * f(px[1]) + 0.0722 * f(px[2])
    header_px = Counter(rgb.crop((0, 0, im.size[0], 14)).getdata())
    bg, ink = header_px.most_common(2)[0][0], header_px.most_common(2)[1][0]
    ratio = (max(lum(bg), lum(ink)) + 0.05) / (min(lum(bg), lum(ink)) + 0.05)
    assert ratio >= 4.5, (bg, ink, ratio)
    metrics.append(f"header contrast {ratio:.2f}:1 (bg={bg} ink={ink})")

    # --- freshness / stale preserved --------------------------------------
    rows = lanes([("fresh", "working", 30, 10), ("done", "done", 30, 10)])
    jl4, gif4, out4, _ = render(rows, "fresh60")
    assert "amber=false" in out4 and "S0" in out4
    _, rgb_fresh = frame0(gif4)
    assert rgb_fresh.getpixel((1, 12)) == GREEN
    # same fleet 30m later: working lanes stale, header amber, stamp moves
    o = subprocess.run([binp, jl4, gif4, str(NOW + 1800)],
                       check=True, capture_output=True, text=True)
    assert "S30" in o.stdout and "amber=true" in o.stdout \
        and "red=false" in o.stdout, o.stdout
    _, rgb_stale = frame0(gif4)
    assert rgb_stale.getpixel((1, 12)) == AMBER
    # 2h later with no check-in at all: whole fleet silent -> red, never green
    o = subprocess.run([binp, jl4, gif4, str(NOW + 7200)],
                       check=True, capture_output=True, text=True)
    assert "S30" in o.stdout and "red=true" in o.stdout, o.stdout
    _, rgb_dead = frame0(gif4)
    assert rgb_dead.getpixel((1, 12)) == RED
    stamp = lambda r: list(r.crop((r.size[0] - 40, 0, r.size[0], 14)).getdata())
    assert stamp(rgb_fresh) != stamp(rgb_stale)  # HHMMZ freshness stamp moved
    # stale summary keeps oldest age (never hidden by grouping)
    _, _, out5, leg5 = check_scale(
        lanes([("stale", "working", 100, 2000), ("fresh", "working", 50, 10)]),
        "stale150", ["stale", "working"])
    stale_cells = [c for c in leg5 if c["band"] == "stale"]
    assert sum(c["x"] for c in stale_cells) == 100
    assert max(c["age"] for c in stale_cells) >= 2099  # oldest folded age kept
    metrics.append("freshness: green->amber(S30,+30m)->red(silent,+2h), stamp moves; "
                   "stale summary keeps oldest age")

    # --- geometry: extreme themes cannot wrap u16 or explode height ------
    for name, layout in [
            ("wide", {"grid_cols": 64, "grid_cell_w": 512, "grid_cell_h": 18,
                      "grid_gap": 2, "grid_header_h": 14}),
            ("tall", {"grid_cols": 1, "grid_cell_w": 24, "grid_cell_h": 512,
                      "grid_gap": 2, "grid_header_h": 14})]:
        tf = os.path.join(d, name + "-theme.json")
        open(tf, "w").write(json.dumps({"layout": layout}))
        _, gifx, outx, _ = render(lanes([("need", "needs_human", 100, 10)]),
                                  name, extra=("--theme", tf))
        _, disp, w, h, _ = head(outx)
        assert disp <= 60 and (w, h) == Image.open(gifx).size, (name, w, h)
        assert w <= 8192 and h <= 8192, (name, w, h)
        metrics.append(f"theme {name}: {w}x{h} display={disp} (no wrap)")

    # --- protocol doc: human claim must stay unproven ----------------------
    doc = open(os.path.join(ROOT, "docs", "THREE-SECOND-TEST.md")).read()
    for needle in ("NOT YET RUN", "no human", "Scoring sheet",
                   "participant_id,scenario,condition"):
        assert needle in doc, needle

    print("test_scale_3sec PASS micro-mode (proxy only; human 3s claim UNPROVEN)")
    for m in metrics:
        print(" ", m)
finally:
    shutil.rmtree(d, ignore_errors=True)
