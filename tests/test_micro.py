#!/usr/bin/env python3
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# Hermetic standalone: the repo ships no micro-lanes.json (it is the
# user's local, gitignored registry and load_reg fails closed without
# one), so default to the synthetic example registry exactly as
# tests/run_all.sh does. An explicit FLEET_LANES still wins.
os.environ.setdefault("FLEET_LANES",
                      os.path.join(ROOT, "examples", "micro-lanes.json"))
import micro
for lvl, st, lane in [(0, "working", "agreement"), (0, "done", "spec"),
                      (1, "blocked", "fanout"), (0, "failed", "predict"),
                      (0, "needs_human", "publish")]:
    m = micro.encode(lvl, st, lane)
    d = micro.decode(m)
    assert d["status"] == st and d["lane"] == lane and d["level"] == lvl, (m, d)
d = micro.decode(micro.encode(0, "done", "agreement", "87%", "spec"))
assert d["metric"] == "87%" and d["next"] == "spec", d
d = micro.decode("^4?:oa!license")
assert d["escalate_to"] == 4 and d["status"] == "needs_human" and d["ask"] == "license", d
assert micro.rollup(1, ["working"] * 3 + ["done"] * 2 + ["blocked"]) == "1:3w2d1b"
d = micro.decode("2:9w7d1?")
assert d["kind"] == "rollup" and d["counts"] == {"w": 9, "d": 7, "?": 1}, d
reg = micro.load_reg()
assert len(set(reg.values())) == len(reg)
assert micro.lane_code("agreement")[0] == reg["agreement"]
assert micro.encode(0, "needs_human", "publish").startswith("0?:")
try:
    micro.decode("hello world"); assert False
except ValueError:
    pass
print("test_micro PASS")
