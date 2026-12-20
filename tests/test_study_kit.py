#!/usr/bin/env python3
"""Study-kit tests: stimuli generator + scorer (study/).

All responses here are SYNTHETIC fixtures written by this test to check
the scoring arithmetic and honesty guards. They are not human data and
must never be reported as such; the human claim stays NOT YET RUN.
"""
import csv, hashlib, json, os, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
d = tempfile.mkdtemp(prefix="fleet-study-kit-", dir=ROOT)
metrics = []
try:
    def gen(out, *extra):
        cmd = [PY, os.path.join(ROOT, "study", "gen_stimuli.py"),
               "--out", out, "--participants", "24", *extra]
        if os.environ.get("FLEET_GIF_BIN"):
            cmd += ["--bin", os.environ["FLEET_GIF_BIN"]]
        return subprocess.run(cmd, capture_output=True, text=True)

    kit1, kit2 = os.path.join(d, "kit1"), os.path.join(d, "kit2")
    for kit in (kit1, kit2):
        o = gen(kit)
        assert o.returncode == 0, o.stderr
        assert "human results: NONE" in o.stdout, o.stdout
    # determinism: identical manifest (sha256 of every stimulus file)
    m1 = json.load(open(os.path.join(kit1, "MANIFEST.json")))
    m2 = json.load(open(os.path.join(kit2, "MANIFEST.json")))
    assert m1 == m2 and m1["human_results"] is None
    assert len(m1["files"]) == 8 * 3 + 2  # jsonl+gif+png per scenario +2
    for fn, meta in m1["files"].items():
        data = open(os.path.join(kit1, fn), "rb").read()
        assert hashlib.sha256(data).hexdigest() == meta["sha256"], fn
    # refuses to mix generations
    o = gen(kit1)
    assert o.returncode != 0 and "non-empty" in o.stderr, o.stderr
    metrics.append("gen: deterministic manifest, sha256 verified, "
                    "refuses non-empty out dir")

    # session plan: 24x8, no repeat per participant, conditions balanced
    plan = list(csv.DictReader(open(os.path.join(kit1, "session_plan.csv"))))
    assert len(plan) == 24 * 8
    for p in {r["participant_id"] for r in plan}:
        rows = [r for r in plan if r["participant_id"] == p]
        assert len({r["scenario"] for r in rows}) == 8, p
        assert sorted(int(r["trial"]) for r in rows) == list(range(1, 9)), p
    for scen in {r["scenario"] for r in plan}:
        conds = [r["condition"] for r in plan if r["scenario"] == scen]
        assert conds.count("static") == conds.count("animated") == 12, scen
    metrics.append("plan: 24 participants x 8 trials, no repeats, "
                    "static/animated balanced 12/12 per scenario")

    gt_doc = json.load(open(os.path.join(kit1, "ground_truth.json")))
    assert "human-first" in gt_doc["mode"], gt_doc.get("mode")
    truth = gt_doc["scenarios"]
    # stimuli are the human default: ~400px wide (widens only so exact
    # header counts never clip), never the 170px micro grid
    for name, gt in truth.items():
        assert 400 <= gt["frame0_px"][0] <= 440, (name, gt["frame0_px"])
    assert len(truth) == 8
    assert truth["flood100"]["q3_count_bucket"] == "20+"
    assert truth["all_clear"]["q2_urgent"] == "none"
    assert truth["stale_only"]["q1_needs_human"] == "no"

    def write_responses(path, participants, correct=True, arm="naive",
                        excluded_first=False):
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["participant_id", "trial", "scenario", "condition",
                        "arm", "q1_needs_human", "q2_urgent",
                        "q3_count_bucket", "q4_state", "confidence",
                        "excluded", "notes", "q1_correct"])
            for r in plan:
                if int(r["participant_id"][1:]) > participants:
                    continue
                gt = truth[r["scenario"]]
                ans = [gt["q1_needs_human"], gt["q2_urgent"],
                       gt["q3_count_bucket"], gt["q4_state"]] if correct \
                    else ["unsure", "none", "0", "done"]
                w.writerow([r["participant_id"], r["trial"], r["scenario"],
                            r["condition"], arm, *ans, 4,
                            1 if excluded_first and r["trial"] == "1"
                            and r["participant_id"] == "P01" else 0,
                            "synthetic fixture", 1])  # lying q1_correct col

    def score(path):
        o = subprocess.run([PY, os.path.join(ROOT, "study", "score.py"),
                            path, "--ground-truth",
                            os.path.join(kit1, "ground_truth.json"),
                            "--json"], capture_output=True, text=True)
        assert o.returncode == 0, o.stderr
        return json.loads(o.stdout)

    # perfect synthetic answers at full n -> PASS, intervals sane
    full = os.path.join(d, "full.csv")
    write_responses(full, 24, excluded_first=True)
    rep = score(full)
    assert rep["verdict"].startswith("PASS"), rep["verdict"]
    assert rep["excluded_rows"] == 1
    det = rep["arms"]["naive"]["measures"]["q1_detection"]
    assert det["p"] == 1.0 and det["wilson95"][0] > 0.9, det
    assert rep["first_trial_naive"]["n"] == 23  # P01 trial 1 excluded
    metrics.append("score: perfect synthetic n=24 -> PASS, Wilson CI, "
                    "excluded row logged not scored")

    # same perfection at n=5 -> INSUFFICIENT_N, no claim
    small = os.path.join(d, "small.csv")
    write_responses(small, 5)
    rep = score(small)
    assert rep["verdict"].startswith("INSUFFICIENT_N"), rep["verdict"]

    # all-wrong at full n -> FAIL despite q1_correct=1 column (recomputed)
    wrong = os.path.join(d, "wrong.csv")
    write_responses(wrong, 24, correct=False)
    rep = score(wrong)
    assert rep["verdict"].startswith("FAIL"), rep["verdict"]
    assert rep["arms"]["naive"]["measures"]["q1_detection"]["p"] == 0.0
    metrics.append("score guards: n=5 perfect -> INSUFFICIENT_N; "
                    "all-wrong -> FAIL (correctness recomputed, "
                    "hand-filled columns ignored)")

    # trained arm never pooled into naive verdict
    trained = os.path.join(d, "trained.csv")
    write_responses(trained, 24, arm="trained")
    rep = score(trained)
    assert rep["verdict"].startswith("INSUFFICIENT_N"), rep["verdict"]
    assert rep["arms"]["trained"]["participants"] == 24
    metrics.append("score guards: trained arm reported separately, "
                    "never pooled")

    # empty responses -> error, no manufactured result
    empty = os.path.join(d, "empty.csv")
    open(empty, "w").write("participant_id,scenario\n")
    o = subprocess.run([PY, os.path.join(ROOT, "study", "score.py"), empty,
                        "--ground-truth",
                        os.path.join(kit1, "ground_truth.json")],
                       capture_output=True, text=True)
    assert o.returncode != 0 and "no response rows" in o.stderr, o.stderr

    # recruitment script must not promise a result / must keep naive guard
    rec = open(os.path.join(ROOT, "study", "RECRUITMENT.md")).read()
    for needle in ("not yet run", "never pool", "3 seconds",
                   "synthetic", "excluded=1"):
        assert needle.lower() in rec.lower(), needle
    metrics.append("recruitment script: naive/no-pool/exclusion guards "
                    "present, no result promised")

    print("test_study_kit PASS (synthetic fixtures only; "
          "human 3s claim UNPROVEN)")
    for m in metrics:
        print(" ", m)
finally:
    shutil.rmtree(d, ignore_errors=True)
