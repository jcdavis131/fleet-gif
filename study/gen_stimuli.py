#!/usr/bin/env python3
"""Generate the human 3-second-test stimuli (docs/THREE-SECOND-TEST.md).

SYNTHETIC fleets only, labelled synthetic in every artifact. This script
prepares a ready-to-run study kit; it does NOT run the study and produces
NO human results. The human 3-second claim stays NOT YET RUN until real
participants are recruited (study/RECRUITMENT.md) and scored
(study/score.py).

Stimuli render HUMAN-FIRST (the v0.5.0 default: ~400px plain-word
rows), never the FLEET_MICRO=1 cryptic grid -- a human study of a
codebook nobody ships by default would measure the wrong thing.
The generator strips FLEET_MICRO/FLEET_GIF_MICRO from the renderer
environment so ambient env cannot silently change the stimulus.

For each of the 8 pre-registered scenarios it writes, into --out:
  <scenario>.jsonl        synthetic check-ins (fixed `now`)
  <scenario>.gif          animated render (secondary condition)
  <scenario>.frame0.png   static frame 0 (primary condition; needs Pillow)
  ground_truth.json       per-scenario answers, cross-checked against the
                          renderer's own triage line at generation time
  session_plan.csv        per-participant randomized order + condition,
                          seeded and reproducible; no scenario repeats for
                          one participant, same scenario never in both
                          conditions for one participant
  MANIFEST.json           sha256 of every file + generator seed/now, so a
                          published result can name exactly what was shown

Usage:
  python3 study/gen_stimuli.py --out /tmp/fleet-study --participants 24
  python3 study/gen_stimuli.py --out DIR --seed 20261220 --theme colorblind

The renderer is built from main.rs with rustc unless --bin / $FLEET_GIF_BIN
points at an existing binary. Refuses to write into a non-empty directory
unless --force (a study kit must never silently mix two generations).
"""
import argparse, csv, hashlib, io, json, os, random, re, shutil
import subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1797523500  # fixed: freshness/stale state is controlled, not wall-clock

# (label, status, count, age_seconds). Stale = working silent >900s.
# Q4 plurality must be unambiguous in every scenario (asserted below).
SCENARIOS = {
    "all_clear":        [("work", "working", 6, 60), ("done", "done", 4, 60)],
    "one_needs_human":  [("need", "needs_human", 1, 60), ("work", "working", 6, 60),
                         ("done", "done", 5, 60)],
    "failed_blocked":   [("fail", "failed", 2, 60), ("block", "blocked", 3, 60),
                         ("work", "working", 4, 60), ("done", "done", 3, 60)],
    "stale_only":       [("stale", "working", 6, 1800), ("done", "done", 3, 60)],
    "mixed12":          [("need", "needs_human", 2, 60), ("fail", "failed", 1, 60),
                         ("block", "blocked", 2, 60), ("stale", "working", 1, 1800),
                         ("work", "working", 3, 60), ("done", "done", 3, 60)],
    "mixed150":         [("need", "needs_human", 3, 60), ("fail", "failed", 5, 60),
                         ("block", "blocked", 10, 60), ("stale", "working", 12, 1800),
                         ("work", "working", 70, 60), ("done", "done", 50, 60)],
    "flood100":         [("need", "needs_human", 100, 60), ("work", "working", 10, 60),
                         ("done", "done", 10, 60)],
    "done_heavy_blocked": [("block", "blocked", 1, 60), ("work", "working", 3, 60),
                           ("done", "done", 20, 60)],
}
URGENCY = ["needs_human", "failed", "blocked", "stalled", "none"]


def rows_for(spec):
    rows = []
    for label, status, n, age in spec:
        for i in range(n):
            rows.append({"agent": f"synth-{i % 8}", "lane": f"{label}-{i}",
                         "status": status, "note": "synthetic study stimulus",
                         "ts": NOW - age - i})
    return rows


def ground_truth(spec):
    c = {"needs_human": 0, "failed": 0, "blocked": 0, "stale": 0,
         "working": 0, "done": 0}
    for _label, status, n, age in spec:
        band = "stale" if status == "working" and age > 900 else status
        c[band] += n
    q2 = ("needs_human" if c["needs_human"] else "failed" if c["failed"]
          else "blocked" if c["blocked"] else "stalled" if c["stale"] else "none")
    nh = c["needs_human"]
    q3 = "0" if nh == 0 else "1" if nh == 1 else "2-5" if nh <= 5 \
        else "6-20" if nh <= 20 else "20+"
    groups = {"moving": c["working"], "done": c["done"],
              "stuck": c["needs_human"] + c["failed"] + c["blocked"] + c["stale"]}
    top = max(groups.values())
    assert list(groups.values()).count(top) == 1, f"Q4 tie: {groups}"
    return {"counts": c, "lanes": sum(c.values()),
            "q1_needs_human": "yes" if nh else "no", "q2_urgent": q2,
            "q3_count_bucket": q3,
            "q4_state": max(groups, key=groups.get)}


def build_renderer(explicit):
    if explicit:
        return explicit
    env = os.environ.get("FLEET_GIF_BIN")
    if env:
        return env
    rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
    if not os.path.exists(rustc):
        sys.exit("rustc not found; pass --bin PATH to a built fleet-gif binary")
    out = os.path.join(tempfile.mkdtemp(prefix="fleet-study-bin-"), "fleet-gif")
    subprocess.run([rustc, "-O", "-o", out, os.path.join(ROOT, "main.rs")],
                   check=True, capture_output=True, text=True)
    return out


def session_plan(names, participants, seed):
    """Seeded counterbalanced plan: shuffled order per participant, static /
    animated alternating so each scenario is static for ~half the sample and
    no participant sees a scenario twice."""
    rng = random.Random(seed)
    plan = []
    for p in range(1, participants + 1):
        order = names[:]
        rng.shuffle(order)
        for trial, name in enumerate(order, 1):
            # Parity on (participant, scenario) balances each scenario
            # 50/50 static/animated across an even sample and gives each
            # participant half static, half animated.
            cond = "static" if (p + names.index(name)) % 2 == 0 \
                else "animated"
            plan.append({"participant_id": f"P{p:02d}", "trial": trial,
                         "scenario": name, "condition": cond})
    return plan


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--participants", type=int, default=24)
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument("--theme", default=None,
                    help="renderer theme preset/path (e.g. colorblind arm)")
    ap.add_argument("--bin", default=None, help="prebuilt fleet-gif binary")
    ap.add_argument("--force", action="store_true",
                    help="allow writing into a non-empty --out")
    a = ap.parse_args()
    if a.participants < 1:
        sys.exit("--participants must be >= 1")
    if os.path.isdir(a.out) and os.listdir(a.out) and not a.force:
        sys.exit(f"{a.out} is non-empty; pick a fresh dir or pass --force "
                 "(never mix two stimulus generations)")
    os.makedirs(a.out, exist_ok=True)
    binp = build_renderer(a.bin)
    try:
        from PIL import Image
    except ImportError:
        Image = None
        print("WARNING: Pillow missing; frame0 PNGs skipped (static "
              "condition needs them: pip install 'Pillow>=10.1,<12')",
              file=sys.stderr)

    truth, files = {}, {}
    for name, spec in SCENARIOS.items():
        gt = ground_truth(spec)
        jl = os.path.join(a.out, name + ".jsonl")
        gif = os.path.join(a.out, name + ".gif")
        with open(jl, "w") as f:
            for r in rows_for(spec):
                f.write(json.dumps(r) + "\n")
        cmd = [binp] + (["--theme", a.theme] if a.theme else []) + \
              [jl, gif, str(NOW)]
        env = {k: v for k, v in os.environ.items()
               if k not in ("FLEET_MICRO", "FLEET_GIF_MICRO")}
        o = subprocess.run(cmd, check=True, capture_output=True,
                           text=True, env=env)
        # Cross-check ground truth against the renderer's own triage line,
        # before any session runs (protocol requirement).
        m = re.search(r"triage=!(\d+) F(\d+) B(\d+) W(\d+) D(\d+) S(\d+)",
                      o.stdout)
        assert m, o.stdout
        got = dict(zip(["needs_human", "failed", "blocked", "working",
                        "done", "stale"], (int(x) for x in m.groups())))
        # Renderer W counts all working; S is the stale subset of W.
        expect = dict(gt["counts"])
        expect["working"] += expect["stale"]
        assert got == expect, (name, got, expect)
        gt["renderer_stdout"] = o.stdout.strip().splitlines()[0]
        truth[name] = gt
        if Image:
            im = Image.open(gif)
            im.seek(0)
            png = os.path.join(a.out, name + ".frame0.png")
            im.convert("RGB").save(png)
            gt["frame0_px"] = list(im.size)
            im.close()

    plan = session_plan(list(SCENARIOS), a.participants, a.seed)
    with open(os.path.join(a.out, "session_plan.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["participant_id", "trial",
                                          "scenario", "condition"])
        w.writeheader()
        w.writerows(plan)
    with open(os.path.join(a.out, "ground_truth.json"), "w") as f:
        json.dump({"synthetic": True, "now": NOW,
                   "mode": "human-first (plain-word rows; not FLEET_MICRO)",
                   "theme": a.theme or "default",
                   "seed": a.seed, "scenarios": truth}, f, indent=2)
        f.write("\n")
    for fn in sorted(os.listdir(a.out)):
        if fn == "MANIFEST.json":
            continue
        data = open(os.path.join(a.out, fn), "rb").read()
        files[fn] = {"sha256": hashlib.sha256(data).hexdigest(),
                     "bytes": len(data)}
    with open(os.path.join(a.out, "MANIFEST.json"), "w") as f:
        json.dump({"synthetic": True, "human_results": None,
                   "mode": "human-first (plain-word rows; not FLEET_MICRO)",
                   "note": "Stimuli only. No human has taken this test; "
                           "see docs/THREE-SECOND-TEST.md.",
                   "seed": a.seed, "now": NOW, "participants_planned":
                   a.participants, "files": files}, f, indent=2)
        f.write("\n")
    print(f"stimuli: {len(SCENARIOS)} scenarios x (jsonl+gif"
          f"{'+frame0.png' if Image else ''}) -> {a.out}")
    print(f"session_plan: {a.participants} participants x "
          f"{len(SCENARIOS)} trials (seed {a.seed})")
    print("human results: NONE (kit only; claim NOT YET RUN)")


if __name__ == "__main__":
    main()
