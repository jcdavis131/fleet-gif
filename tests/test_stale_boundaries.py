#!/usr/bin/env python3
"""Stale-threshold boundaries, exact edges on every logic surface.

Thresholds are strict ``>`` everywhere: exactly 900 s is not stale,
exactly 3600 s is not silent-alert, exactly +300 s is not future.
Each surface is checked at threshold-1 / threshold / threshold+1:

  integrations.triage   stale working >900, newest >900 WARN,
                        newest >3600 ALERT, future >+300 ALERT
  expire.plan           working age > after_min*60 (240m default,
                        15m minimum = the 900 s stale band)
  command._known        --require-known freshness <=3600, skew <=+300
                        (private helper, tested directly: it is the
                        append-decision check, no cheaper seam exists)
  flowchart._header_state  _as_of age >3600 / future >+300 is stale
  arch_fleet.latest_checkins  newest >3600 is STALE, ts >+300 is error

LOGIC-LEVEL ONLY: no GIF is rendered. flowchart/arch_fleet sections
need Pillow (same requirement as tests/test_flowchart.py); without it
they print a labelled SKIP instead of silently passing.
"""
import json
import os
import sys
import tempfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import bench_scorecard as bs
import command
import expire
from integrations.triage import parse_checkins

NOW = bs.NOW
checks = 0


def row(agent="a", lane="l", status="working", age=60, ts=None):
    return json.dumps({"agent": agent, "lane": lane, "status": status,
                       "note": "n", "ts": NOW - age if ts is None else ts})


def expect(name, observed, expected):
    global checks
    checks += 1
    assert observed == expected, (name, observed, expected)


# ---------------------------------------------------------- triage edges
for age, state, stale in ((899, "OK", 0), (900, "OK", 0),
                          (901, "WARN", 1)):
    # Stale-working edge, anchor keeps newest fresh.
    t = parse_checkins("\n".join([row("anchor", "anchor", "done", age=0),
                                  row(age=age)]), now=NOW)
    expect("stale-working %d state" % age, t.state, state)
    expect("stale-working %d count" % age, t.counts["stale"], stale)
    # Newest-age WARN edge in isolation (lone done: never stale itself).
    t = parse_checkins(row(status="done", age=age), now=NOW)
    expect("newest-warn %d state" % age, t.state, state)
    expect("newest-warn %d stale" % age, t.counts["stale"], 0)
    # Blocked/expired are WARN at every age up to the alert edge.
    for status in ("blocked", "expired"):
        t = parse_checkins(row(status=status, age=age), now=NOW)
        expect("%s %d state" % (status, age), t.state, "WARN")

for age, state in ((3599, "WARN"), (3600, "WARN"), (3601, "ALERT")):
    for status in ("done", "working", "blocked", "expired"):
        t = parse_checkins(row(status=status, age=age), now=NOW)
        expect("newest-alert %s %d" % (status, age), t.state, state)
    # A fresh anchor rescues newest-age, never the lane's own tier:
    # stale working stays WARN, old done goes back to OK.
    t = parse_checkins("\n".join([row("anchor", "anchor", "done", age=0),
                                  row(age=age)]), now=NOW)
    expect("anchored working %d" % age, t.state, "WARN")
    t = parse_checkins("\n".join([row("anchor", "anchor", "done", age=0),
                                  row(status="done", age=age)]), now=NOW)
    expect("anchored done %d" % age, t.state, "OK")

for fut, state in ((299, "OK"), (300, "OK"), (301, "ALERT")):
    t = parse_checkins(row(ts=NOW + fut), now=NOW)
    expect("future +%d" % fut, t.state, state)
    # One future lane poisons an otherwise fresh fleet's newest ts.
    t = parse_checkins("\n".join([row("anchor", "anchor", "done", age=0),
                                  row(ts=NOW + fut)]), now=NOW)
    expect("anchored future +%d" % fut, t.state, state)

# Clock advance across both edges with a fixed fleet.
fleet = "\n".join([row(age=0), row("b", "m", "done", age=0)])
for advance, state, stale in ((899, "OK", 0), (900, "OK", 0),
                              (901, "WARN", 1), (3599, "WARN", 1),
                              (3600, "WARN", 1), (3601, "ALERT", 1)):
    t = parse_checkins(fleet, now=NOW + advance)
    expect("clock +%d state" % advance, t.state, state)
    expect("clock +%d stale" % advance, t.counts["stale"], stale)

# Monotonicity: aging a lone working lane never improves the tier.
rank = {"OK": 0, "WARN": 1, "ALERT": 2}
seen = [rank[parse_checkins(row(age=age), now=NOW).state]
        for age in range(0, 7201, 60)]
expect("age monotonic", seen, sorted(seen))

# Bench boundary table agrees and is complete.
bounds = bs.boundary_rows()
assert all(r["pass"] for r in bounds), [r for r in bounds if not r["pass"]]
names = " ".join(r["name"] for r in bounds)
for token in ("age=899", "age=900", "age=901", "age=3599", "age=3600",
              "age=3601", "+299s", "+300s", "+301s"):
    assert token in names, token
checks += len(bounds)

# ---------------------------------------------------------- expire edges
with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "checkins.jsonl")
    for after_min, ages in ((240, (14399, 14400, 14401)),
                            (15, (899, 900, 901)),
                            (60, (3599, 3600, 3601))):
        for age in ages:
            with open(path, "w") as f:
                f.write(row(age=age) + "\n")
            expect("expire %dm age=%d" % (after_min, age),
                   len(expire.plan(path, after_min, NOW)),
                   1 if age > after_min * 60 else 0)
    # Only working lanes expire; done/blocked at any age are kept.
    for status in ("done", "blocked", "needs_human", "failed",
                   "expired"):
        with open(path, "w") as f:
            f.write(row(status=status, age=999999) + "\n")
        expect("expire keeps %s" % status,
               len(expire.plan(path, 15, NOW)), 0)
# --after-min below the 15m stale band is refused, not clamped.
expect("expire after-min floor", expire.main(["--after-min", "14"]), 2)

# ------------------------------------------------- command freshness edge
expect("KNOWN_FRESH", command.KNOWN_FRESH, 3600)
expect("SKEW", command.SKEW, 300)
with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "checkins.jsonl")
    for age, ok in ((3599, True), (3600, True), (3601, False),
                    (-299, True), (-300, True), (-301, False)):
        with open(path, "w") as f:
            f.write(row(age=age) + "\n")
        try:
            command._known(path, "a", "l", NOW)
            got = True
        except command.CommandError:
            got = False
        expect("require-known age=%d" % age, got, ok)

# ------------------------------------------- flowchart / arch board edges
try:
    import arch_fleet
    import flowchart
except ImportError as e:  # Pillow absent: labelled skip, never silent
    print("stale_boundaries SKIP flowchart/arch sections: %s" % e)
else:
    # flowchart header: _as_of age >3600 or >+300 future is stale/ALERT;
    # exactly at the edge is not. No _as_of is unknown age, never fresh.
    for age, health, stale in ((3599, "OK", False), (3600, "OK", False),
                               (3601, "ALERT", True)):
        with mock.patch.object(flowchart.time, "time", return_value=NOW):
            _, got_health, got_stale = flowchart._header_state(
                {"_as_of": NOW - age}, {"working": 1})
        expect("flowchart age=%d health" % age, got_health, health)
        expect("flowchart age=%d stale" % age, got_stale, stale)
    for fut, health, stale in ((300, "OK", False), (301, "ALERT", True)):
        with mock.patch.object(flowchart.time, "time", return_value=NOW):
            _, got_health, got_stale = flowchart._header_state(
                {"_as_of": NOW + fut}, {"working": 1})
        expect("flowchart future=+%d health" % fut, got_health, health)
        expect("flowchart future=+%d stale" % fut, got_stale, stale)
    with mock.patch.object(flowchart.time, "time", return_value=NOW):
        _, got_health, got_stale = flowchart._header_state(
            {}, {"working": 1})
    expect("flowchart no-as-of health", got_health, "ALERT")
    expect("flowchart no-as-of stale", got_stale, True)
    # Expired-only / blocked-only boards are WARN, never false-green OK
    # (parity with triage + arch_fleet); healthy-only stays OK.
    for counts, health in (({"expired": 1}, "WARN"),
                           ({"expired": 2, "done": 3}, "WARN"),
                           ({"blocked": 1}, "WARN"),
                           ({"working": 1, "done": 1}, "OK")):
        with mock.patch.object(flowchart.time, "time", return_value=NOW):
            _, got_health, got_stale = flowchart._header_state(
                {"_as_of": NOW}, counts)
        expect("flowchart %s health" % counts, got_health, health)
        expect("flowchart %s stale" % counts, got_stale, False)

    # arch board ingest: newest >3600 sets STALE; a row >+300 in the
    # future is an error row, exactly +300 is accepted.
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "checkins.jsonl")
        old = arch_fleet.CHECKINS
        arch_fleet.CHECKINS = path
        try:
            for age, stale in ((3599, 0), (3600, 0), (3601, 1)):
                with open(path, "w") as f:
                    f.write(row(age=age) + "\n")
                arch_fleet.latest_checkins(now=NOW)
                expect("arch newest age=%d STALE" % age,
                       arch_fleet.STALE, stale)
            # +301: row rejected (1 error) and the board is then empty
            # (1 more) -- fail-visible twice, never green.
            for fut, errors in ((300, 0), (301, 2)):
                with open(path, "w") as f:
                    f.write(row(ts=NOW + fut) + "\n")
                latest = arch_fleet.latest_checkins(now=NOW)
                expect("arch future=+%d errors" % fut,
                       arch_fleet.ERRORS, errors)
                expect("arch future=+%d lanes" % fut,
                       len(latest), 1 if fut == 300 else 0)
        finally:
            arch_fleet.CHECKINS = old

print("stale_boundaries PASS checks=%d (899/900/901, 3599/3600/3601, "
      "+299/+300/+301, expire 15m/60m/240m) logic-level" % checks)
