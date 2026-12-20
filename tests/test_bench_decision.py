import json, os, subprocess, sys, tempfile
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, R)
import bench_decision as bd
from dataclasses import replace

# Determinism: same seed -> identical simulated numbers; label is explicit.
a = bd.simulate(seed=7, days=60)
b = bd.simulate(seed=7, days=60)
assert a == b, (a, b)
rep = bd.report(seed=7, days=60)
assert rep["mode"] == "simulated" and "no human" in rep["label"]
assert rep["seed"] == 7 and rep["simulated_days"] == 60
assert set(rep["arms"]) == {"chat", "dashboard", "decision_queue"}
for m in rep["arms"].values():
    for k in ("attention_min_per_day", "decisions_per_attention_hour",
              "mean_delay_min", "p90_delay_min",
              "cost_of_delay_usd_per_day", "tokens_per_day"):
        assert k in m and m[k] >= 0, m
# Base assumptions: queue cheapest on attention/tokens, chat slowest.
q, c, d = (rep["arms"][x] for x in ("decision_queue", "chat", "dashboard"))
assert q["attention_min_per_day"] < d["attention_min_per_day"] < c["attention_min_per_day"]
assert q["tokens_per_day"] < d["tokens_per_day"] < c["tokens_per_day"]
assert q["decisions_per_attention_hour"] > c["decisions_per_attention_hour"]
# Cost-of-delay scales with the $/hr assumption (same seed, paired).
cheap = bd.simulate(replace(bd.Params(), delay_cost_per_hour=5), seed=7, days=60)
dear = bd.simulate(replace(bd.Params(), delay_cost_per_hour=100), seed=7, days=60)
assert dear["chat"]["cost_of_delay_usd_per_day"] > \
    10 * cheap["chat"]["cost_of_delay_usd_per_day"]
assert dear["chat"]["attention_min_per_day"] == cheap["chat"]["attention_min_per_day"]

# Sensitivity: every ranged param swept low+high, values match RANGES.
sens = bd.sensitivity(seed=7, days=40)
assert len(sens) == 2 * len(bd.RANGES)
for row in sens:
    lo, hi = bd.RANGES[row["param"]]
    assert row["value"] == (lo if row["setting"] == "low" else hi)
# Known break point: a 120-min queue cadence loses on delay vs dashboard.
slow_q = bd.simulate(replace(bd.Params(), queue_interval_min=120),
                     seed=7, days=200)
assert slow_q["decision_queue"]["mean_delay_min"] > \
    slow_q["dashboard"]["mean_delay_min"] + 15

# Kill criteria can FAIL (counterexample): queue service worse than both
# baselines and checked rarely must trip K1/K2, verdict FAIL.
bad = bd.simulate(replace(bd.Params(), queue_service_min=6.0,
                          queue_interval_min=180), seed=7, days=200)
kills = bd.kill_criteria(bad, sens)
verdicts = {k["id"]: k["verdict"] for k in kills}
assert verdicts["K1"] == "FAIL" and verdicts["K2"] == "FAIL", kills
assert verdicts["K5"] == "UNMEASURED"  # never faked from simulation
assert bd.kill_criteria(rep["arms"], rep["sensitivity"])[0]["verdict"] == "PASS"

# Invalid assumptions are rejected, not silently simulated.
for bad_params in (replace(bd.Params(), lanes=0),
                   replace(bd.Params(), chat_miss_prob=1.5),
                   replace(bd.Params(), decisions_per_day=-1)):
    try:
        bd.simulate(bad_params, days=1)
        raise AssertionError(f"accepted {bad_params}")
    except ValueError:
        pass

# Dogfood: REAL counts only -- notes and names never reach the output.
with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, "c.jsonl")
    rows = [
        {"agent": "alice", "lane": "secret-lane", "status": "working",
         "note": "SECRETNOTE", "ts": 1000},
        {"agent": "bob", "lane": "secret-lane", "status": "needs_human",
         "note": "SECRETNOTE2", "ts": 1000 + 86400},
        {"agent": "alice", "lane": "other-lane", "status": "bogus",
         "note": "x", "ts": 1000 + 43200},
    ]
    open(p, "w").write("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    out = bd.dogfood(p)
    blob = json.dumps(out)
    assert "SECRETNOTE" not in blob and "alice" not in blob
    assert "secret-lane" not in blob and "bob" not in blob
    assert out["total_checkins"] == 3 and out["malformed_lines"] == 1
    assert out["by_status"]["needs_human"] == 1
    assert out["by_status"]["other"] == 1
    assert out["distinct_agents"] == 2 and out["distinct_lanes"] == 2
    assert out["span_hours"] == 24.0
    assert out["needs_human_per_day_over_span"] == 1.0
    # CLI dogfood mode, counts only, exit 0; missing file exits 2.
    r = subprocess.run([sys.executable, "bench_decision.py", "--dogfood", p,
                        "--json"], cwd=R, capture_output=True, text=True)
    assert r.returncode == 0 and "SECRETNOTE" not in r.stdout, r
    assert json.loads(r.stdout)["mode"] == "dogfood_real_counts_only"
    r = subprocess.run([sys.executable, "bench_decision.py", "--dogfood",
                        os.path.join(td, "missing.jsonl")],
                       cwd=R, capture_output=True, text=True)
    assert r.returncode == 2, r

# CLI simulated mode is labelled and JSON-stable across runs.
outs = []
for _ in range(2):
    r = subprocess.run([sys.executable, "bench_decision.py", "--json",
                        "--seed", "7", "--days", "30"],
                       cwd=R, capture_output=True, text=True)
    assert r.returncode == 0, r
    outs.append(r.stdout)
assert outs[0] == outs[1]
assert json.loads(outs[0])["label"].startswith("SIMULATED")
print("bench_decision PASS")
