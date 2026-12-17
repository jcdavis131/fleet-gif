#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import codec
assert codec.checkin("agreement", "done", "87", "spec") == "oa done 87 oc"
assert codec.checkin("fanout", "b", ask="paths") == "fa b paths"
assert codec.rollup({"w": 3, "d": 2, "b": 1}) == "w3 d2 b1"
assert codec.escalate("license") == "? license"
t = codec.task("agreement", "agreement", "85", "85", "spec")
assert t == "oa G agr M 85 K 85 N oc", t
d = codec.decode(t)
assert d["lane"] == "agreement" and d["goal"] == "agreement"
assert d["metric"] == "85" and d["next"] == "spec"
assert codec.decode("oa done 87 oc")["status"] == "done"
assert codec.decode("w3 d2 b1")["counts"] == {"w": 3, "d": 2, "b": 1}
assert codec.decode("? license")["ask"] == "license"
assert codec.expand(codec.abbrev("agreement metric")) == "agreement metric"
print("test_codec PASS")
