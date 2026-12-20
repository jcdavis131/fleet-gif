# Decision bench — decision queue vs dashboard vs chat

> **SIMULATED.** Every comparative number below is output of the seeded
> model in `bench_decision.py` under the stated assumptions. No human
> was measured and no claim about human speed, comprehension, or
> adoption is made or implied. The only real data is the `--dogfood`
> counts snapshot (§4), which reads counts only — no notes, no names,
> no behaviour. A simulated PASS means "the assumptions imply the
> queue wins", nothing more; §5 lists where that implication breaks
> and §6 the kill lines, including the human test simulation cannot
> pass (K5, UNMEASURED).

Rerun (byte-stable `--json` for a given seed/days):

```sh
python3 bench_decision.py            # simulated, seed 20261220, 2000 days
python3 bench_decision.py --json
python3 bench_decision.py --dogfood  # real counts: ~/workspace/fleet-gif/checkins.jsonl
python3 tests/test_bench_decision.py
```

## 1. Model

Paired Monte Carlo: each simulated day draws one set of decision
arrivals (Poisson mean `decisions_per_day`, uniform over a 10 h
workday), one lognormal difficulty factor per decision (median 1,
σ=0.5), and status-message volume (Poisson). All three arms face the
**same** arrivals and difficulty, so differences come from interface
parameters, not sampling luck. The human checks each surface on a
fixed interval (final sweep at end of workday clears the queue),
pays per-check overhead plus surface scanning, services pending
decisions FIFO, and can miss a decision at its first eligible check
(buried) with arm-specific probability, waiting one more interval.

- **chat** — decisions buried among status messages; human skims
  every status message and reloads thread context per decision.
- **dashboard** — human polls a fleet board; scanning scales with
  lane count per poll; decisions handled in situ.
- **decision_queue** — fleet-gif style: only `needs_human` items
  surface, pre-digested with options; no status scanning.

Metrics: human attention min/day; decisions per **attention** hour
(not per clock hour — arrivals are identical across arms); mean/p90
decision delay (arrival → decided); cost-of-delay $/day (delay
hours × assumed $/hr of a blocked lane); conductor tokens/day.

## 2. Assumptions (defaults; all swept in §5)

| assumption | chat | dashboard | decision_queue |
|---|---|---|---|
| check interval | 45 min | 60 min | 30 min |
| per-check overhead | 1.0 min | 0.5 min | 0.2 min |
| scanning | 0.12 min/status msg | 0.04 min/lane/poll | none |
| service per decision | 4.0 min | 2.5 min | 1.5 min |
| miss prob. at first check | 0.25 | 0.05 | 0.02 |
| tokens/status msg | 19.1 | 5 | 5 |
| tokens/decision | 250 | 80 | 40 |
| tokens/check | 200 | 300 | 60 |

Shared: 36 lanes, 10 h workday, 12 decisions/day, 120 status
messages/day, delay cost $25/hr per blocked lane. Token-per-message
figures are anchored to BENCHMARKS.md §2 (English ≈19 tok, v2
realistic wire ≈5 tok, cl100k proxy); tokens/decision and
tokens/check are **assumed**, not measured. Service times, miss
probabilities, intervals, and the $25/hr delay cost are arguable
guesses — that is exactly what the sensitivity sweep is for. The
queue's assumed 1.5 min service (pre-digested options) is the single
most load-bearing guess; §5 shows the claim weakening as it rises.

## 3. Base result (simulated, seed 20261220, 2,000 days)

| arm | attention min/day | decisions/attention-hr | delay mean | delay p90 | cost-of-delay $/day | tokens/day |
|---|---|---|---|---|---|---|
| chat | 83.16 | 8.64 | 39.01 min | 74.52 min | 194.74 | 8,094.8 |
| dashboard | 53.59 | 13.41 | 37.12 min | 59.74 min | 185.28 | 4,560.4 |
| **decision_queue** | **24.52** | **29.32** | **17.81 min** | **29.40 min** | **88.90** | **2,281.2** |

Under these assumptions the queue uses 54.2% less attention than the
best baseline (dashboard), decides ~19 min sooner on average, and
halves both delay cost and tokens. This is arithmetic on guesses,
not evidence about people.

## 4. Dogfood calibration (real counts only, 2026-12-20 snapshot)

`python3 bench_decision.py --dogfood` on the live fleet log
(counts only; rerun for current numbers — the log grows):

| count | value |
|---|---|
| total check-ins | 244 |
| working / done / blocked / needs_human / failed | 158 / 63 / 13 / 10 / 0 |
| distinct agents / lanes | 7 / 75 |
| span (first→last ts) | 74.97 h |
| needs_human share | 4.1% |
| needs_human/day over span | 3.2 |
| check-ins/day over span | 78.11 |

Calibration honesty: the simulated base (12 decisions/day, 120
status/day, 36 lanes) is **busier** than this observed floor
(3.2 needs_human/day, ~78 check-ins/day over a span that includes
nights; 75 distinct lanes over the span is not 75 concurrent lanes).
Per-day rates over the raw span are floor estimates, not decision
rates. The low sensitivity settings (4 decisions/day, 40 status/day)
bracket the observed floor; the queue's simulated saving there is
larger, not smaller (64.9% at 4 decisions/day), because fixed
polling/scanning overhead dominates baselines at low load. That is
still simulation — the counts say nothing about how long any human
spent or how fast they decided.

## 5. Sensitivity (one-at-a-time, 500 days each, same seed)

Queue attention saving vs best baseline, and delay vs dashboard.
Full table: `python3 bench_decision.py`.

| varied assumption | low | high |
|---|---|---|
| lanes 12 / 73 | 44.3% | 64.2% |
| decisions/day 4 / 30 | 64.9% | 47.3% |
| status/day 40 / 300 | 54.4% | 54.3% |
| delay cost $5 / $100 per hr | 54.3% (cost scales, attention unchanged) | 54.3% |
| dashboard interval 30 / 120 min | 66.5% | 44.2% |
| dashboard service 1.5 / 4.0 min | 38.6% | 66.9% |
| **queue interval 15 / 120 min** | 46.8%, delay −27.5 min | 59.9%, **delay +28.3 min vs dashboard** |
| **queue service 1.0 / 3.0 min** | 67.0% | **16.0% — below the K1 kill line** |
| queue miss prob. 0 / 0.15 | 54.3% | 54.3%, delay −15.9 min |
| chat interval/miss/service | no effect on saving (dashboard is the best baseline throughout) | — |

Where it breaks, plainly:

1. **Queue service time is the claim.** If pre-digestion does not
   actually cut per-decision handling (3.0 min, worse than the
   dashboard's assumed 2.5), the attention saving falls to 16.0%,
   under the 20% kill line. The bench cannot tell us the real
   service time; only timed human use can.
2. **Cadence trades delay for attention.** Checking the queue every
   120 min saves the most attention but decisions wait +28.3 min
   longer than the dashboard arm — past the K2 line. The queue is
   not magic; it is a polling surface with cheaper checks.
3. Chat parameters never bind because the dashboard beats chat on
   attention in every scenario swept; "queue beats chat" is the
   weak claim, "queue beats dashboard" is the one at risk.

## 6. Kill criteria

Evaluated by `bench_decision.py` on every run (exit 1 on FAIL):

| id | rule | base observed | verdict |
|---|---|---|---|
| K1 | queue attention saving vs best baseline ≥ 20% | 54.2% | PASS (simulated) |
| K2 | queue mean delay ≤ dashboard + 15 min | −19.31 min | PASS (simulated) |
| K3 | queue tokens/day < dashboard tokens/day | −2,279.2 | PASS (simulated) |
| K4 | queue loses on attention in ≤ 25% of sensitivity scenarios | 0/24 | PASS (simulated) |
| K5 | real human comprehension/adoption test (THREE-SECOND-TEST.md) | unmeasured | **UNMEASURED** |

Park the decision-queue claim if, in real use: timed per-decision
handling is not below dashboard handling (K1's premise); the human's
actual check cadence stretches past ~2 h while delay matters (K2);
or the K5 human test fails. Simulation PASS + K5 UNMEASURED is the
honest status until a person is timed deciding from the queue vs a
dashboard vs chat on comparable decisions.
