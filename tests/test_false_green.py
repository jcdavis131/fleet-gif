#!/usr/bin/env python3
"""False-green mutation suite: >=3000 fast logic-level cases.

LOGIC-LEVEL ONLY (labelled, per bench_scorecard.py): synthetic JSONL
into integrations.triage.parse_checkins, tier compared against the
construction-known expectation. No GIF is rendered here; pixel-level
fail-visible evidence is tests/test_panel.py / test_gate.py /
test_scale_3sec.py. The human tier must stay UNMEASURED -- a machine
PASS quoted as a human claim would itself be a false green.
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import bench_scorecard as bs
from integrations.triage import parse_checkins

NOW = bs.NOW


def row(agent="a", lane="l", status="working", age=60, seq=None):
    r = {"agent": agent, "lane": lane, "status": status, "note": "n",
         "ts": NOW - age}
    if seq is not None:
        r["seq"] = seq
    return json.dumps(r)


# --- independent spot checks (hand-built, not via the generator) ------
# One bad lane among many healthy ones must move the tier, exactly.
healthy = [row(agent="a%d" % i, lane="lane%d" % i,
               status="working" if i % 2 else "done") for i in range(150)]
assert parse_checkins("\n".join(healthy), now=NOW).state == "OK"
for bad, tier in (("needs_human", "ALERT"), ("failed", "ALERT"),
                  ("blocked", "WARN"), ("expired", "WARN")):
    t = parse_checkins("\n".join(healthy + [row(agent="z", lane="z",
                                                status=bad)]), now=NOW)
    assert t.state == tier, (bad, t.as_dict())
    assert t.counts[bad] == 1, (bad, t.as_dict())
# Corrupt, empty, future, silent: never green.
assert parse_checkins("", now=NOW).state == "ALERT"
assert parse_checkins("garbage\n" + "\n".join(healthy), now=NOW).state \
    == "ALERT"
assert parse_checkins(row(age=-301), now=NOW).state == "ALERT"
assert parse_checkins(row(status="done", age=3601), now=NOW).state \
    == "ALERT"
# Replay must not resurrect a resolved lane, nor bury a live alert.
t = parse_checkins("\n".join([row(status="needs_human", seq=9),
                              row(status="done", seq=5)]), now=NOW)
assert t.state == "ALERT" and t.counts["needs_human"] == 1, t.as_dict()
t = parse_checkins("\n".join([row(status="done", seq=9),
                              row(status="needs_human", seq=5)]), now=NOW)
assert t.state == "OK" and t.counts["done"] == 1, t.as_dict()

# --- the mutation suite itself (one scorecard run) --------------------
start = time.monotonic()
rep = bs.scorecard()
elapsed = time.monotonic() - start
tiers = {t["tier"]: t for t in rep["tiers"]}
assert tiers["T0"]["cases"] >= 3000, tiers["T0"]["cases"]
assert tiers["T0"]["cases"] >= bs.MIN_CASES
assert tiers["T0"]["failures"] == 0, tiers["T0"]["first_failures"]
assert tiers["T0"]["false_green"] == 0
# Positive controls exist and pass: always-red cannot pass this suite.
assert tiers["T0"]["expected_ok"] >= 100, tiers["T0"]["expected_ok"]
# Every family is represented; no family silently shrank to zero.
assert set(tiers["T0"]["families"]) == {
    "single", "anchored", "dilution", "corrupt", "seq-replay",
    "age-sweep", "combo", "silence", "healthy", "identity", "empty"}
assert all(f["cases"] > 0 and f["failures"] == 0
           for f in tiers["T0"]["families"].values())
# Deterministic generation: same cases, same order, every run.
cases = bs.generate_cases()
again = bs.generate_cases()
assert [(c["name"], c["expected"]) for c in again] == \
    [(c["name"], c["expected"]) for c in cases]
assert len(cases) == tiers["T0"]["cases"]

# --- broken-logic mutants must all be killed by the suite -------------
kills = tiers["T1"]["mutants"]
assert {k["mutant"] for k in kills} == set(bs.MUTANTS)
survivors = [k for k in kills if not k["killed"]]
assert not survivors, survivors
# Off-by-one mutants die specifically at the boundary points.
by_mutant = {k["mutant"]: k for k in kills}
assert "age=900" in by_mutant["stale-ge-900"]["first_killing_case"]
assert "age=3600" in by_mutant["alert-ge-3600"]["first_killing_case"]
assert "future=+300" in by_mutant["future-ge-300"]["first_killing_case"]

# --- scorecard tiers: machine gates pass, human stays UNMEASURED ------
assert rep["label"].startswith("LOGIC-LEVEL ONLY"), rep["label"]
assert tiers["T0"]["verdict"] == "PASS"
assert tiers["T1"]["verdict"] == "PASS" and not tiers["T1"]["survivors"]
assert tiers["T2"]["verdict"] == "PASS" and tiers["T2"]["failures"] == 0
assert tiers["T3"]["verdict"] == "UNMEASURED"
assert tiers["T3"]["participants"] == 0
assert rep["human_verdict"] == "UNMEASURED"
assert rep["machine_verdict"] == "PASS"
# The headline verdict can never be quoted as a plain/human PASS.
assert rep["verdict"] != "PASS" and "HUMAN UNMEASURED" in rep["verdict"]

# --- CLI: labelled text, deterministic JSON, strict-human exit --------
r = subprocess.run([sys.executable, "bench_scorecard.py"], cwd=ROOT,
                   capture_output=True, text=True)
assert r.returncode == 0, r
assert "LOGIC-LEVEL ONLY" in r.stdout and "UNMEASURED" in r.stdout
r = subprocess.run([sys.executable, "bench_scorecard.py", "--json"],
                   cwd=ROOT, capture_output=True, text=True)
assert r.returncode == 0, r
# CLI JSON is byte-identical to the in-process scorecard: deterministic,
# no wall-clock or host data leaks into the machine-readable form.
assert r.stdout == json.dumps(rep, indent=2, sort_keys=True) + "\n"
assert json.loads(r.stdout)["human_verdict"] == "UNMEASURED"
r = subprocess.run([sys.executable, "bench_scorecard.py",
                    "--strict-human"], cwd=ROOT,
                   capture_output=True, text=True)
assert r.returncode == 3, r  # machine PASS, human gate still shut

print("false_green PASS cases=%d ok_controls=%d mutants_killed=%d/%d "
      "human=UNMEASURED logic-level %.2fs"
      % (len(cases), tiers["T0"]["expected_ok"], len(kills),
         len(bs.MUTANTS), elapsed))
