#!/usr/bin/env python3
"""Tiered scorecard: false-green mutations + stale boundaries + human gate.

LOGIC-LEVEL ONLY. Every machine case below feeds synthetic check-in
JSONL text to ``integrations.triage.parse_checkins`` -- the shared
triage logic that mirrors the Rust renderer's header tiers
(ALERT/WARN/OK) -- and compares the resulting tier against an expected
tier known by construction. No GIF is rendered, no pixels are checked,
and no human is measured. Pixel/render evidence lives in the render
tests (tests/test_panel.py, tests/test_gate.py, tests/test_scale_3sec.py,
tests/test_human_legibility.py); human comprehension evidence does not
exist yet (docs/THREE-SECOND-TEST.md, study/).

    python3 bench_scorecard.py            # text scorecard
    python3 bench_scorecard.py --json     # machine-readable, deterministic
    python3 bench_scorecard.py --strict-human
        # exit 3 while the human tier is UNMEASURED, even if every
        # machine gate passes (for release gates that must not go
        # green on machine evidence alone)

Tiers / gates:
  T0  false-green mutation suite -- >=3000 fast logic cases. A healthy
      fleet is mutated every way we know how (exception statuses,
      dilution by up to 150 healthy lanes, corrupt rows, seq replays,
      future/stale timestamps, empty input, ...) and the tier must
      match the construction-known expectation exactly: OK only when
      genuinely healthy, WARN for blocked/expired/stale, ALERT for
      needs_human/failed/errors/future/silent fleet. Positive controls
      (genuinely healthy fleets expecting OK) are part of the suite so
      "always red" cannot pass either.
  T1  mutant kill -- deliberately broken variants of the tier logic
      (ignore errors, ignore stale, off-by-one at 900/3600/+300,
      majority-green, newest-cell-only, ...) must each disagree with
      the expected tier on at least one T0 case. A surviving mutant
      means the suite has a blind spot, so T1 FAILs.
  T2  stale boundaries -- exact threshold edges: 899/900/901 s (stale
      working, newest-age WARN), 3599/3600/3601 s (newest-age ALERT),
      +299/+300/+301 s future skew, and expire.py's plan threshold
      (default 240 min: 14399/14400/14401 s; minimum 15 min:
      899/900/901 s). Thresholds are strict ``>``: exactly at the
      threshold is NOT stale/alert/future.
  T3  human 3-second comprehension -- UNMEASURED, always, from this
      script. It cannot pass here: no participants, no stimuli shown,
      n=0. The gate flips only when study/ is run with real people
      and scored (docs/THREE-SECOND-TEST.md pre-registered bars).
      Until then the overall verdict is never a plain PASS.

Exit codes: 0 = machine gates (T0-T2) pass; 1 = a machine gate FAILs;
3 = --strict-human and the human tier is UNMEASURED (the honest
default state today). The verdict string always carries the human
state so a green exit code can never be quoted as a human claim.
"""
import argparse
import itertools
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from integrations.triage import parse_checkins  # noqa: E402
import expire as _expire  # noqa: E402

NOW = 1_800_000_000          # fixed epoch: deterministic cases
STALE_AFTER = 900            # working silent >900 s is stale (WARN)
ALERT_AFTER = 3600           # newest check-in >3600 s old is ALERT
FUTURE_SKEW = 300            # newest >300 s in the future is ALERT
MIN_CASES = 3000             # T0 gate: suite must not shrink below this
STATUSES = ("working", "done", "blocked", "needs_human", "failed",
            "expired")
RANK = {"OK": 0, "WARN": 1, "ALERT": 2}
LABEL = ("LOGIC-LEVEL ONLY - synthetic JSONL into integrations.triage, "
         "no GIF rendered, no pixels checked, no human measured")


def _line(agent, lane, status, age=60, seq=None, note="n", ts=None):
    row = {"agent": agent, "lane": lane, "status": status, "note": note,
           "ts": NOW - age if ts is None else ts}
    if seq is not None:
        row["seq"] = seq
    return json.dumps(row)


def _tier_of(status):
    """Fresh single-lane tier for a status (construction knowledge)."""
    if status in ("needs_human", "failed"):
        return "ALERT"
    if status in ("blocked", "expired"):
        return "WARN"
    return "OK"


def _single_tier(status, age):
    """Expected tier for a lone lane of `status` aged `age` seconds.

    Lone lane is also the newest check-in, so the newest-age rules
    apply on top of the status tier: age>3600 ALERT, age>900 at
    least WARN (stale working / old newest). Exactly 900/3600 is
    not past the threshold.
    """
    if age > ALERT_AFTER:
        return "ALERT"
    if _tier_of(status) == "ALERT":
        return "ALERT"
    if _tier_of(status) == "WARN" or age > STALE_AFTER:
        return "WARN"
    return "OK"


_HEALTHY_CACHE = {}


def _healthy(n, pattern):
    """n genuinely-healthy lines (working/done, age <=900). Cached;
    callers must not mutate the returned list (concatenation only)."""
    if (n, pattern) in _HEALTHY_CACHE:
        return _HEALTHY_CACHE[(n, pattern)]
    lines = []
    for i in range(n):
        if pattern == "working":
            status, age = "working", 60
        elif pattern == "done":
            status, age = "done", 60
        elif pattern == "alternate":
            status, age = ("working" if i % 2 == 0 else "done"), 60
        elif pattern == "spread":        # ages 0..899, still fresh
            status, age = "working", (i * 37) % 900
        elif pattern == "edge900":       # exactly at stale threshold
            status, age = ("working" if i % 2 == 0 else "done"), 900
        else:                            # pragma: no cover - guard
            raise ValueError(pattern)
        lines.append(_line("a%d" % i, "lane%d" % i, status, age=age))
    _HEALTHY_CACHE[(n, pattern)] = lines
    return lines


def _case(cases, family, name, lines, expected):
    text = lines if isinstance(lines, str) else "\n".join(lines) + "\n"
    cases.append({"family": family, "name": name, "text": text,
                  "expected": expected, "now": NOW})


def generate_cases():
    """All T0 cases, deterministic. Expected tier known by construction."""
    cases = []
    ages = (0, 1, 60, 899, 900, 901, 1800, 3599, 3600, 3601, 7200, 86400)

    # A: lone lane, every status x age (status tier + newest-age rules)
    #    and every status x future offset.
    for status in STATUSES:
        for age in ages:
            _case(cases, "single", "single %s age=%d" % (status, age),
                  [_line("a", "l", status, age=age)],
                  _single_tier(status, age))
        for fut in (1, 299, 300, 301, 3600):
            _case(cases, "single", "single %s future=+%d" % (status, fut),
                  [_line("a", "l", status, ts=NOW + fut)],
                  "ALERT" if fut > FUTURE_SKEW else _tier_of(status))

    # B: fresh anchor lane + one target lane. The anchor keeps the
    #    newest check-in fresh, isolating the target's own tier: an old
    #    done lane is fine, an old working lane is stale-WARN, a future
    #    target poisons the newest timestamp for the whole board.
    for anchor in ("done", "working"):
        for status in STATUSES:
            for age in ages:
                if status in ("needs_human", "failed"):
                    exp = "ALERT"
                elif status in ("blocked", "expired"):
                    exp = "WARN"
                elif status == "working" and age > STALE_AFTER:
                    exp = "WARN"
                else:
                    exp = "OK"
                _case(cases, "anchored",
                      "anchor=%s target=%s age=%d" % (anchor, status, age),
                      [_line("anchor", "anchor", anchor, age=0),
                       _line("a", "l", status, age=age)], exp)
            for fut in (300, 301):
                _case(cases, "anchored",
                      "anchor=%s target=%s future=+%d" % (anchor, status, fut),
                      [_line("anchor", "anchor", anchor, age=0),
                       _line("a", "l", status, ts=NOW + fut)],
                      "ALERT" if fut > FUTURE_SKEW else _tier_of(status))

    # C: dilution -- exceptions must not wash out in a healthy crowd.
    bad_kinds = {
        "needs_human": ("ALERT", lambda i: _line("bad%d" % i, "bad%d" % i,
                                                 "needs_human", age=60)),
        "failed": ("ALERT", lambda i: _line("bad%d" % i, "bad%d" % i,
                                            "failed", age=60)),
        "blocked": ("WARN", lambda i: _line("bad%d" % i, "bad%d" % i,
                                            "blocked", age=60)),
        "expired": ("WARN", lambda i: _line("bad%d" % i, "bad%d" % i,
                                            "expired", age=60)),
        "stale_working": ("WARN", lambda i: _line("bad%d" % i, "bad%d" % i,
                                                  "working", age=901)),
        "silent_working": ("WARN", lambda i: _line("bad%d" % i, "bad%d" % i,
                                                   "working", age=3601)),
        "future_working": ("ALERT", lambda i: _line("bad%d" % i, "bad%d" % i,
                                                    "working", ts=NOW + 301)),
        "corrupt": ("ALERT", lambda i: "not json %d" % i),
    }
    for n in (1, 2, 3, 4, 5, 8, 12, 20, 36, 73, 150):
        # Large fleets: fewer patterns/counts -- dilution at 150 lanes
        # is the claim, repeating it 96 ways is just slow.
        patterns = (("working", "done", "alternate", "spread")
                    if n <= 36 else ("alternate",))
        bad_counts = (1, 2, 5) if n <= 36 else (1, 5)
        for pattern in patterns:
            healthy = _healthy(n, pattern)
            for kind, (exp, make) in bad_kinds.items():
                for bad_n in bad_counts:
                    _case(cases, "dilution",
                          "healthy=%d/%s bad=%s x%d" % (n, pattern, kind,
                                                        bad_n),
                          healthy + [make(i) for i in range(bad_n)], exp)

    # D: corrupt rows in a healthy fleet, first/middle/last. An error
    #    row is a failed cell + error, never silently dropped.
    corrupt = [
        "not json", "{", '{"agent":"a","lane":"l","status":"done"',
        '{"agent":"a","lane":"l","status":"done","status":"needs_human",'
        '"note":"x","ts":%d}' % (NOW - 60),                      # dup keys
        _line("a", "l", "bogus"), _line("a", "l", "DONE"),
        json.dumps({"agent": "a", "lane": "l", "status": None,
                    "note": "n", "ts": NOW - 60}),
        json.dumps({"agent": "a", "lane": "l", "status": "done",
                    "note": "n", "ts": True}),                   # bool ts
        json.dumps({"agent": "a", "lane": "l", "status": "done",
                    "note": "n", "ts": NOW - 60.5}),             # float ts
        json.dumps({"agent": "a", "lane": "l", "status": "done",
                    "note": "n", "ts": str(NOW - 60)}),          # string ts
        _line("a", "l", "done", ts=0), _line("a", "l", "done", ts=-5),
        json.dumps({"lane": "l", "status": "done", "ts": NOW - 60}),
        json.dumps({"agent": "a", "status": "done", "ts": NOW - 60}),
        json.dumps({"agent": "a", "lane": "l", "ts": NOW - 60}),
        json.dumps({"agent": "a", "lane": "l", "status": "done"}),
        _line("a b", "l", "done"), _line("a", "x" * 129, "done"),
        json.dumps({"agent": "a", "lane": "l", "status": "done",
                    "note": 42, "ts": NOW - 60}),
        _line("a", "l", "done", seq=-1),
        json.dumps({"agent": "a", "lane": "l", "status": "done",
                    "note": "n", "ts": NOW - 60, "seq": True}),
        json.dumps({"agent": "a", "lane": "l", "status": "done",
                    "note": "n", "ts": NOW - 60, "seq": 1.5}),
        "[1,2,3]", "null", '"done"',
        _line("a", "l", "done", note="x" * 9000),                # over-long
    ]
    for ci, bad in enumerate(corrupt):
        for n in (1, 3, 12, 36):
            healthy = _healthy(n, "alternate")
            for pos_name, pos in (("first", 0), ("middle", n // 2),
                                  ("last", n)):
                lines = healthy[:pos] + [bad] + healthy[pos:]
                _case(cases, "corrupt",
                      "corrupt#%d healthy=%d pos=%s" % (ci, n, pos_name),
                      lines, "ALERT")

    # E: seq authority / replay. Latest per agent+lane: seq wins when
    #    either row carries seq>0 (equal seq never replaces, even with
    #    a newer ts); legacy rows fall back to ts (>= replaces).
    relations = [
        # (name, first seq/age, second seq/age, winner)
        ("seq-higher", (5, 60), (9, 60), "second"),
        ("seq-lower-replay", (9, 60), (5, 60), "first"),
        ("seq-equal-newer-ts", (5, 120), (5, 60), "first"),
        ("seq-equal-older-ts", (5, 60), (5, 120), "first"),
        ("legacy-newer", (None, 120), (None, 60), "second"),
        ("legacy-older", (None, 60), (None, 120), "first"),
        ("legacy-equal-ts", (None, 60), (None, 60), "second"),
        ("seq-then-legacy", (5, 120), (None, 60), "first"),
        ("legacy-then-seq", (None, 60), (1, 120), "second"),
    ]
    for first in STATUSES:
        for second in STATUSES:
            for rel, (s1, a1), (s2, a2), winner in relations:
                win_status = first if winner == "first" else second
                rows = [_line("a", "l", first, age=a1, seq=s1),
                        _line("a", "l", second, age=a2, seq=s2)]
                for anchor in (False, True):
                    lines = rows + ([_line("anchor", "anchor", "done",
                                           age=0)] if anchor else [])
                    _case(cases, "seq-replay",
                          "%s->%s %s anchor=%s" % (first, second, rel,
                                                   anchor),
                          lines, _tier_of(win_status))

    # F: dense age / future sweeps (threshold monotonicity evidence,
    #    not just the three boundary points).
    for status in ("working", "done", "blocked", "expired"):
        for age in range(0, 7201, 30):
            _case(cases, "age-sweep", "%s age=%d" % (status, age),
                  [_line("a", "l", status, age=age)],
                  _single_tier(status, age))
        for fut in range(0, 601, 25):
            _case(cases, "age-sweep", "%s future=+%d" % (status, fut),
                  [_line("a", "l", status, ts=NOW + fut)],
                  "ALERT" if fut > FUTURE_SKEW else _tier_of(status))

    # G: exception combinations with healthy filler. Worst tier wins;
    #    WARN-only combos must not escalate, ALERT combos must not
    #    dilute.
    kinds = {"needs_human": ("needs_human", 60), "failed": ("failed", 60),
             "blocked": ("blocked", 60), "expired": ("expired", 60),
             "stale": ("working", 901)}
    combos = [(c, (1, 1)) for c in itertools.combinations(kinds, 2)]
    combos += [(c, (1, 3)) for c in itertools.combinations(kinds, 2)]
    combos += [(c, (3, 1)) for c in itertools.combinations(kinds, 2)]
    combos += [(c, (2, 2)) for c in itertools.combinations(kinds, 2)]
    combos += [(c, (1, 1, 1)) for c in itertools.combinations(kinds, 3)]
    combos += [(c, (3, 1, 1)) for c in itertools.combinations(kinds, 3)]
    combos += [(c, (1, 1, 3)) for c in itertools.combinations(kinds, 3)]
    for combo, counts in combos:
        exp = ("ALERT" if set(combo) & {"needs_human", "failed"}
               else "WARN")
        lines = []
        for kind, cnt in zip(combo, counts):
            status, age = kinds[kind]
            lines += [_line("%s%d" % (kind, i), "%s%d" % (kind, i),
                            status, age=age) for i in range(cnt)]
        for filler in (0, 10, 25):
            _case(cases, "combo", "%s counts=%s filler=%d"
                  % ("+".join(combo), counts, filler),
                  _healthy(filler, "alternate") + lines, exp)

    # H: whole-fleet silence (newest-age rules) and stale isolation.
    fleet_patterns = {
        "3-working": ["working"] * 3, "3-done": ["done"] * 3,
        "mixed": ["working", "done", "working"],
        "1done-2working": ["done", "working", "working"],
    }
    for pat, statuses in fleet_patterns.items():
        for age in (0, 60, 899, 900, 901, 1800, 3599, 3600, 3601, 7200):
            exp = ("ALERT" if age > ALERT_AFTER
                   else "WARN" if age > STALE_AFTER else "OK")
            _case(cases, "silence", "%s all age=%d" % (pat, age),
                  [_line("a%d" % i, "lane%d" % i, s, age=age)
                   for i, s in enumerate(statuses)], exp)
    for age in (899, 900, 901, 3599, 3600, 3601):
        # Newest is a working lane aged `age`; older done lanes must
        # not drag the newest-age rule, and done age alone never warns.
        exp = ("ALERT" if age > ALERT_AFTER
               else "WARN" if age > STALE_AFTER else "OK")
        _case(cases, "silence", "newest-working age=%d older-done" % age,
              [_line("a", "l", "working", age=age),
               _line("b", "m", "done", age=age + 600),
               _line("c", "n", "done", age=age + 6000)], exp)
        # Stale isolation: fresh anchor + working lane at the edge.
        _case(cases, "silence", "anchored working age=%d" % age,
              [_line("anchor", "anchor", "done", age=0),
               _line("a", "l", "working", age=age)],
              "WARN" if age > STALE_AFTER else "OK")

    # I: positive controls -- genuinely healthy fleets must read OK
    #    (an always-red board is also a false signal).
    for n in (1, 2, 3, 5, 12, 36, 73, 150):
        for pattern in ("working", "done", "alternate", "spread",
                        "edge900"):
            _case(cases, "healthy", "healthy=%d/%s" % (n, pattern),
                  _healthy(n, pattern), "OK")
    for n in (2, 12, 36):
        for done_age in (901, 3601, 86400):   # old done + fresh working
            _case(cases, "healthy", "old-done age=%d healthy=%d"
                  % (done_age, n),
                  _healthy(n, "working")
                  + [_line("old", "old", "done", age=done_age)], "OK")

    # J: identity -- same lane name under another agent is another
    #    cell; a bad row superseded by a higher-seq done row is gone,
    #    replayed under a lower seq it is not.
    for bad in ("needs_human", "failed", "blocked", "expired"):
        scenarios = [
            ("other-agent-same-lane",
             [_line("a", "l", "done", age=0),
              _line("b", "l", bad, age=60)], _tier_of(bad)),
            ("same-agent-other-lane",
             [_line("a", "l", "done", age=0),
              _line("a", "m", bad, age=60)], _tier_of(bad)),
            ("superseded-by-done",
             [_line("a", "l", bad, age=120, seq=5),
              _line("a", "l", "done", age=60, seq=9)], "OK"),
            ("replay-after-done",
             [_line("a", "l", "done", age=120, seq=9),
              _line("a", "l", bad, age=60, seq=5)], "OK"),
            ("bad-after-done-higher-seq",
             [_line("a", "l", "done", age=120, seq=5),
              _line("a", "l", bad, age=60, seq=9)], _tier_of(bad)),
            ("legacy-bad-newer-ts",
             [_line("a", "l", "done", age=120),
              _line("a", "l", bad, age=60)], _tier_of(bad)),
        ]
        for name, rows, exp in scenarios:
            for filler in (0, 5, 20):
                _case(cases, "identity", "%s %s filler=%d"
                      % (bad, name, filler),
                      _healthy(filler, "alternate") + rows, exp)

    # K: no data at all is ALERT, never green.
    for name, text in (("empty", ""), ("newline", "\n"),
                       ("whitespace", "   \n\n"), ("tab", "\t\n")):
        _case(cases, "empty", name, text, "ALERT")
    return cases


def evaluate(cases):
    """Run cases through the real triage logic. Returns (results, triages).

    A case fails if the tier differs from construction expectation, or
    if an OK tier coexists with any exception/error/stale count (the
    false-green shape, checked independently of the tier word).
    """
    results, triages = [], []
    for case in cases:
        t = parse_checkins(case["text"], now=case["now"])
        triages.append(t)
        ok = t.state == case["expected"]
        if t.state == "OK":
            k = t.counts
            if (k["needs_human"] or k["failed"] or k["blocked"]
                    or k["expired"] or k["stale"] or k["errors"]):
                ok = False
        results.append({"family": case["family"], "name": case["name"],
                        "expected": case["expected"], "observed": t.state,
                        "pass": ok})
    return results, triages


# ---------------------------------------------------------------- mutants
def _mutant_state(t, mutant):
    """Tier a deliberately broken logic variant would report for `t`.

    Each mutant drops or bends exactly one rule of the real header
    logic, recomputed from the parsed counts/newest/errors. If no T0
    case exposes the break, the suite -- not the mutant -- is wrong.
    """
    k, now, newest = t.counts, t.now, t.newest_ts
    if mutant == "empty-is-ok":
        if t.errors and all(c["agent"] == "error" for c in t.cells) \
                and newest <= 1:
            return "OK"
    if mutant == "majority-green":
        healthy = k["working"] + k["done"]
        bad = (k["needs_human"] + k["failed"] + k["blocked"]
               + k["expired"] + k["errors"])
        if healthy > bad:
            return "OK"
    if mutant == "newest-cell-only" and t.cells:
        cell = max(t.cells, key=lambda c: c["ts"])
        if cell["status"] == "working" and now - cell["ts"] > STALE_AFTER:
            return "WARN"
        return _tier_of(cell["status"])
    failed = k["failed"] - (k["errors"] if mutant == "ignore-errors" else 0)
    red = (
        (k["errors"] > 0 and mutant != "ignore-errors")
        or not t.cells
        or (k["needs_human"] > 0 and mutant != "ignore-needs-human")
        or (failed > 0 and mutant != "ignore-failed")
        or (newest > now + FUTURE_SKEW and mutant != "ignore-future")
        or (mutant == "future-ge-300" and newest >= now + FUTURE_SKEW
            and newest > now)
        or (newest > 0 and now - newest > ALERT_AFTER
            and mutant != "ignore-newest-age")
        or (mutant == "alert-ge-3600" and newest > 0
            and now - newest >= ALERT_AFTER)
    )
    if red:
        return "WARN" if mutant == "alert-as-warn" else "ALERT"
    stale = k["stale"] > 0 and mutant not in ("ignore-stale",)
    if mutant == "stale-ge-900":
        stale = any(c["status"] == "working"
                    and now - c["ts"] >= STALE_AFTER for c in t.cells) \
            or (newest > 0 and now - newest >= STALE_AFTER)
    amber = (
        ((k["blocked"] > 0 or k["expired"] > 0)
         and mutant != "ignore-blocked-expired")
        or stale
        or (newest > 0 and now - newest > STALE_AFTER
            and mutant not in ("ignore-stale", "ignore-newest-age"))
    )
    if amber and mutant != "warn-as-ok":
        return "WARN"
    return "OK"


MUTANTS = ("ignore-errors", "ignore-needs-human", "ignore-failed",
           "ignore-blocked-expired", "ignore-stale", "ignore-newest-age",
           "ignore-future", "stale-ge-900", "alert-ge-3600",
           "future-ge-300", "empty-is-ok", "majority-green",
           "newest-cell-only", "warn-as-ok", "alert-as-warn")


def mutant_kills(cases, triages):
    """Per mutant: how many cases expose it, and the first such case."""
    out = []
    for mutant in MUTANTS:
        kills = [c["name"] for c, t in zip(cases, triages)
                 if _mutant_state(t, mutant) != c["expected"]]
        out.append({"mutant": mutant, "killed": bool(kills),
                    "killing_cases": len(kills),
                    "first_killing_case": kills[0] if kills else None})
    return out


# -------------------------------------------------------------- boundaries
def boundary_rows():
    """Exact threshold edges. Each row: name, expected, observed, pass."""
    rows = []

    def triage_row(name, lines, expected_state, expected_counts=None):
        t = parse_checkins("\n".join(lines) + "\n", now=NOW)
        ok = t.state == expected_state and all(
            t.counts[k] == v for k, v in (expected_counts or {}).items())
        rows.append({"name": name, "expected": expected_state,
                     "observed": t.state, "pass": ok,
                     "counts": dict(t.counts)})

    for age, state, stale in ((899, "OK", 0), (900, "OK", 0),
                              (901, "WARN", 1)):
        # Stale-working edge, newest kept fresh by an anchor so only
        # the stale rule can move the tier.
        triage_row("stale-working age=%d (anchor fresh)" % age,
                   [_line("anchor", "anchor", "done", age=0),
                    _line("a", "l", "working", age=age)],
                   state, {"stale": stale, "working": 1})
        # Newest-age WARN edge: lone done lane (done never goes stale;
        # only the newest-age rule applies).
        triage_row("newest-age age=%d (lone done)" % age,
                   [_line("a", "l", "done", age=age)], state,
                   {"stale": 0})
    for age, state in ((3599, "WARN"), (3600, "WARN"), (3601, "ALERT")):
        triage_row("newest-age age=%d (lone done)" % age,
                   [_line("a", "l", "done", age=age)], state)
        triage_row("newest-age age=%d (lone working)" % age,
                   [_line("a", "l", "working", age=age)], state,
                   {"stale": 1})
    for fut, state in ((299, "OK"), (300, "OK"), (301, "ALERT")):
        triage_row("future +%ds (lone working)" % fut,
                   [_line("a", "l", "working", ts=NOW + fut)], state)
    # Crossing in real time: same fleet, clock advances past each edge.
    fleet = [_line("a", "l", "working", age=0),
             _line("b", "m", "done", age=0)]
    for advance, state in ((900, "OK"), (901, "WARN"),
                           (3600, "WARN"), (3601, "ALERT")):
        t = parse_checkins("\n".join(fleet) + "\n", now=NOW + advance)
        rows.append({"name": "clock-advance +%ds" % advance,
                     "expected": state, "observed": t.state,
                     "pass": t.state == state, "counts": dict(t.counts)})
    # expire.py plan threshold: strict >, default 240 min and the
    # 15 min minimum (which is exactly the 900 s stale band).
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "checkins.jsonl")
        for after_min, ages in ((240, (14399, 14400, 14401)),
                                (15, (899, 900, 901))):
            for age in ages:
                with open(path, "w") as f:
                    f.write(_line("a", "l", "working", age=age) + "\n")
                planned = len(_expire.plan(path, after_min, NOW))
                expected = 1 if age > after_min * 60 else 0
                rows.append({
                    "name": "expire plan after_min=%d age=%d"
                            % (after_min, age),
                    "expected": "expire" if expected else "keep",
                    "observed": "expire" if planned else "keep",
                    "pass": planned == expected, "counts": {}})
    return rows


# -------------------------------------------------------------- scorecard
def scorecard():
    cases = generate_cases()
    results, triages = evaluate(cases)
    failures = [r for r in results if not r["pass"]]
    families = {}
    for r in results:
        fam = families.setdefault(r["family"], {"cases": 0, "failures": 0})
        fam["cases"] += 1
        fam["failures"] += 0 if r["pass"] else 1
    false_green = [r for r in failures if r["observed"] == "OK"]
    kills = mutant_kills(cases, triages)
    survivors = [k["mutant"] for k in kills if not k["killed"]]
    bounds = boundary_rows()
    bound_failures = [r for r in bounds if not r["pass"]]

    tiers = [
        {"tier": "T0", "gate": "false-green mutation suite",
         "verdict": "PASS" if not failures and len(cases) >= MIN_CASES
                    else "FAIL",
         "cases": len(cases), "min_cases": MIN_CASES,
         "expected_ok": sum(1 for r in results
                            if r["expected"] == "OK"),
         "failures": len(failures), "false_green": len(false_green),
         "families": families,
         "first_failures": failures[:5]},
        {"tier": "T1", "gate": "broken-logic mutants killed",
         "verdict": "PASS" if not survivors else "FAIL",
         "mutants": kills, "survivors": survivors},
        {"tier": "T2", "gate": "stale boundaries (899/900/901 etc)",
         "verdict": "PASS" if not bound_failures else "FAIL",
         "rows": bounds, "failures": len(bound_failures)},
        {"tier": "T3", "gate": "human 3-second comprehension",
         "verdict": "UNMEASURED", "participants": 0,
         "evidence": "none - study/ kit exists, never run; "
                     "docs/THREE-SECOND-TEST.md",
         "note": "machine tiers cannot flip this gate; only scored "
                 "real participants can"},
    ]
    machine = ("FAIL" if any(t["verdict"] == "FAIL" for t in tiers[:3])
               else "PASS")
    return {
        "label": LABEL,
        "now": NOW,
        "thresholds_s": {"stale_after": STALE_AFTER,
                         "alert_after": ALERT_AFTER,
                         "future_skew": FUTURE_SKEW},
        "tiers": tiers,
        "machine_verdict": machine,
        "human_verdict": "UNMEASURED",
        "verdict": "%s (machine gates T0-T2 only) - HUMAN UNMEASURED"
                   % machine,
        "verdict_scope": "logic-level synthetic cases only; no render, "
                         "no pixels, no human claim",
    }


def _print_text(rep, elapsed):
    print(rep["label"])
    for t in rep["tiers"]:
        print("%s %-42s %s" % (t["tier"], t["gate"], t["verdict"]))
        if t["tier"] == "T0":
            print("   cases=%d (min %d) failures=%d false_green=%d"
                  % (t["cases"], t["min_cases"], t["failures"],
                     t["false_green"]))
            for fam, s in sorted(t["families"].items()):
                print("   %-12s %5d cases, %d failures"
                      % (fam, s["cases"], s["failures"]))
            for f in t["first_failures"]:
                print("   FAIL %s: expected %s observed %s"
                      % (f["name"], f["expected"], f["observed"]))
        elif t["tier"] == "T1":
            for m in t["mutants"]:
                print("   %-24s %s (%d killing cases, first: %s)"
                      % (m["mutant"],
                         "killed" if m["killed"] else "SURVIVED",
                         m["killing_cases"], m["first_killing_case"]))
        elif t["tier"] == "T2":
            for r in t["rows"]:
                print("   %-44s expected=%-6s observed=%-6s %s"
                      % (r["name"], r["expected"], r["observed"],
                         "ok" if r["pass"] else "FAIL"))
        elif t["tier"] == "T3":
            print("   participants=%d evidence=%s"
                  % (t["participants"], t["evidence"]))
    print("VERDICT: %s" % rep["verdict"])
    print("scope: %s (%.2fs)" % (rep["verdict_scope"], elapsed))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true",
                    help="machine-readable scorecard (deterministic)")
    ap.add_argument("--strict-human", action="store_true",
                    help="exit 3 while the human tier is UNMEASURED")
    a = ap.parse_args(argv)
    start = time.monotonic()
    rep = scorecard()
    elapsed = time.monotonic() - start
    if a.json:
        print(json.dumps(rep, indent=2, sort_keys=True))
    else:
        _print_text(rep, elapsed)
    if rep["machine_verdict"] != "PASS":
        return 1
    if a.strict_human and rep["human_verdict"] == "UNMEASURED":
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
