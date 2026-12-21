# Scorecard — tiered gates, honest human state

> **Logic-level only, human UNMEASURED.** The machine tiers below feed
> synthetic check-in JSONL into `integrations.triage.parse_checkins`
> (the shared triage logic mirroring the Rust renderer's header tiers)
> and compare tiers. No GIF is rendered, no pixels are checked, and
> **no human has been measured**. A machine PASS here is never a
> human-comprehension claim; the headline verdict always carries the
> human state so it cannot be quoted as one.

```sh
python3 bench_scorecard.py                # text scorecard
python3 bench_scorecard.py --json         # deterministic machine form
python3 bench_scorecard.py --strict-human # exit 3 while human UNMEASURED
python3 tests/test_false_green.py         # T0/T1/T3 assertions + CLI
python3 tests/test_stale_boundaries.py    # T2 edges on every surface
```

Exit codes: `0` machine gates T0–T2 pass · `1` a machine gate FAILs ·
`3` `--strict-human` and the human tier is still UNMEASURED (today's
honest state). Use `--strict-human` in any release gate that must not
go green on machine evidence alone.

## Tiers / gates

| tier | gate | verdict rule |
|---|---|---|
| T0 | false-green mutation suite | ≥3,000 cases, 0 failures, 0 false-green |
| T1 | broken-logic mutants killed | every mutant exposed by ≥1 T0 case |
| T2 | stale boundaries | every threshold edge exact (see below) |
| T3 | human 3-second comprehension | **UNMEASURED** until `study/` is run with real people and scored |

T3 cannot pass from `bench_scorecard.py`: participants = 0, evidence =
none. The kit exists (`study/`, protocol + pre-registered bars in
[THREE-SECOND-TEST.md](THREE-SECOND-TEST.md)); it has never been run.
Only scored real participants flip this gate — machine tiers, OCR
proxies, and simulations (e.g. `bench_decision.py` K5, also
UNMEASURED) do not.

## T0 — false-green mutation suite (3,577 cases at time of writing)

A healthy fleet is mutated every way we know how, and the resulting
tier (ALERT/WARN/OK) must match the expectation known by construction
— not re-derived from the code under test. OK is expected only when
genuinely healthy (451 positive-control cases, so "always red" fails
too). A case also fails if an OK tier coexists with any
needs_human/failed/blocked/expired/stale/error count.

| family | cases | what it mutates |
|---|---:|---|
| age-sweep | 1,064 | dense age 0–7200 s / future 0–+600 s sweeps per status |
| dilution | 896 | 1/2/5 bad lanes (exception, stale, silent, future, corrupt) among 1–150 healthy |
| seq-replay | 648 | every status→status transition × 9 seq/ts relations (replay, equal-seq, legacy) |
| corrupt | 312 | 26 corrupt-row shapes (dup keys, bool/float/string ts, unknown status, over-long, …) × fleet size × position |
| combo | 210 | exception pairs/triples × counts × healthy filler; worst tier wins, WARN never escalates |
| anchored | 168 | fresh anchor + target lane: isolates stale vs newest-age vs future-poisoning |
| single | 102 | lone lane, every status × age / future offset |
| identity | 72 | same lane/other agent, superseded vs replayed bad rows |
| silence | 52 | whole-fleet aging, newest-age isolation |
| healthy | 49 | positive controls incl. exactly-900 s fleets and old-done + fresh-working |
| empty | 4 | empty / whitespace input is ALERT, never green |

Counts are asserted ≥3,000 in code (`MIN_CASES`): if the suite ever
shrinks below the floor, T0 FAILs instead of quietly passing smaller.

## T1 — mutant kill (suite sensitivity)

Fifteen deliberately broken variants of the tier logic are recomputed
over the same cases; each must disagree with the expected tier at
least once, or the suite has a blind spot and T1 FAILs. Current kill
counts (cases exposing each mutant): ignore-errors 424,
ignore-needs-human 333, ignore-failed 333, ignore-blocked-expired
632, ignore-stale 449, ignore-newest-age 599, ignore-future 176,
stale-ge-900 20, alert-ge-3600 13, future-ge-300 16, empty-is-ok 4,
majority-green 1,648, newest-cell-only 2,325, warn-as-ok 1,302,
alert-as-warn 1,824. The off-by-one mutants (`>=` instead of `>`) die
specifically at age=900 / age=3600 / future=+300.

## T2 — stale boundaries (strict `>` everywhere)

Exactly at a threshold is **not** past it. Checked at
threshold−1 / threshold / threshold+1:

| rule | edge | below/at | above |
|---|---|---|---|
| stale working (anchor fresh) | 900 s | 899/900 → OK, stale=0 | 901 → WARN, stale=1 |
| newest check-in age | 900 s | 899/900 → OK | 901 → WARN |
| newest check-in age | 3600 s | 3599/3600 → WARN | 3601 → ALERT |
| future skew | +300 s | +299/+300 → OK | +301 → ALERT |
| clock advance, fixed fleet | 900/3600 s | OK→WARN at 901 | WARN→ALERT at 3601 |
| `expire.plan` default 240 min | 14,400 s | 14399/14400 keep | 14401 expire |
| `expire.plan` minimum 15 min | 900 s | 899/900 keep | 901 expire |

`tests/test_stale_boundaries.py` (130 checks) repeats the edges on
every logic surface, not just triage: `expire.plan` at 15/60/240 min,
`command._known` (`--require-known`: age 3599/3600 accepted, 3601
refused; future +299/+300 accepted, +301 refused),
`flowchart._header_state` (`_as_of` 3599/3600 OK, 3601 stale/ALERT;
+300 OK, +301 ALERT; missing `_as_of` is unknown age → ALERT), and
`arch_fleet.latest_checkins` (newest 3600 not stale, 3601 STALE;
ts +300 accepted, +301 error row). Flowchart/arch sections need
Pillow and print a labelled SKIP without it.

## What this does not cover (labelled gaps)

- **Rendering/pixels.** Logic tiers only. Pixel fail-visible evidence:
  `tests/test_panel.py`, `tests/test_gate.py`,
  `tests/test_scale_3sec.py`, `tests/test_human_legibility.py`.
- **Rust renderer parity.** Cases run against the Python mirror
  (`integrations/triage.py`, documented to mirror `main.rs`); they do
  not execute `main.rs`. Renderer parity evidence lives in the grid /
  scale / stress tests.
- **Flowchart expired-only header (fixed in v2.0.0).** Observed
  while writing T2: `flowchart._header_state` returned OK for counts
  `{"expired": 1}` (blocked warned; expired did not), unlike
  triage/arch where expired is WARN. It now returns WARN, pinned in
  `tests/test_stale_boundaries.py` (expired/blocked-only → WARN,
  healthy-only → OK).
- **Humans.** T3 above. No comprehension, adoption, or 3-second claim
  is supported by anything in this scorecard.
