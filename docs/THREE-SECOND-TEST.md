# The 3-second test — protocol (human claim: NOT YET RUN)

> **⚠ NOT YET RUN — no human results exist.** Any "3-second" claim
> for fleet-gif today is a design target backed only by machine
> proxy tests. Do not quote it as human comprehension evidence in
> the README, posts, or briefs until this protocol is run and scored.

**Status: NOT YET RUN. No human has taken this test, so fleet-gif makes
no human 3-second comprehension claim.** What exists today is a machine
proxies (`tests/test_human_legibility.py` plain-word OCR on the
human default; `tests/test_scale_3sec.py` micro-mode scale) that
check preconditions for a fast glance — display cap, exception
visibility, first-frame triage, shape distinctness, contrast,
bounded append bytes. A proxy passing is not a
person understanding. This document is the protocol for earning (or
killing) the claim with real people; until it is run and scored, every
"3-second" mention in this repo means the design target, not a result.

## Ready-to-run kit (v0.5.0, human-first stimuli)

`study/` makes this protocol runnable without changing it:
`study/gen_stimuli.py` generates the 8 synthetic scenarios below
rendered human-first (~400px plain-word rows; FLEET_MICRO stripped
from the renderer env — the study measures the shipped default,
not the opt-in codebook) (GIF + static frame-0 PNG, ground truth cross-checked against the
renderer's triage line, seeded counterbalanced `session_plan.csv`,
sha256 manifest), `study/RECRUITMENT.md` is the posting / screener /
consent / verbatim facilitator script, and `study/score.py` scores a
responses CSV against the pre-registered bars (Wilson intervals, arms
never pooled, n<24 naive = `INSUFFICIENT_N`, no claim). The kit
existing changes nothing about the claim: **still NOT YET RUN** until
real participants are recruited and scored.

## The claim under test

> A person who has never seen fleet-gif, shown the fleet GIF (frame 0,
> static) for 3 seconds, can then correctly say: (1) whether a human is
> needed, (2) the most urgent problem present, and (3) roughly how much
> of the fleet is moving vs done vs stuck.

Sub-claims, scored separately: needs-human detection; failed vs blocked
discrimination (shape language); stale detection; count accuracy at
100+ lanes (grouped summaries); all-clear recognition (no false alarm).

## Recruitment

- **n ≥ 24** naive participants for the main arm. Rationale: at n=24, a
  90% observed pass rate has a Wilson 95% lower bound near 71% — enough
  to detect "works for most people", not enough for a precise rate.
  Report the interval, never just the point estimate.
- **Naive = has never seen fleet-gif or its README/legend.** Anyone who
  has is a separate "trained" arm; never pool the two.
- Recruit outside the maintainer's own team/agents (no dogfood bias):
  e.g. a general participant pool, coworkers in unrelated roles, or a
  public study panel. Record source per participant.
- **Color-vision arm:** recruit ≥ 6 participants with color-vision
  deficiency (self-report + Ishihara screen if available), run the
  `colorblind` theme and the default theme as separate conditions.
  Word + shape language (status words, double frame `!`, pause
  bars, X, dotted frame) is the
  hypothesis; this arm tests it. Do not pool with the main arm.
- Consent: plain-language form, what is recorded (answers + timing
  only), right to stop, compensation stated up front, no deception.
  No personal data beyond a participant ID and arm assignment.
- Exclusions (pre-registered): prior exposure to fleet-gif, uncorrected
  vision that prevents reading the stimulus at the test size, session
  interruption. Excluded sessions are logged with reason, not deleted.

## Stimuli

- Synthetic fleets only, labelled synthetic in the study materials
  (never a real fleet's check-ins). Generate with the shipped renderer
  at a fixed `now` so freshness/stale state is controlled.
- Scenario set (each participant sees a randomized subset, order
  counterbalanced; no scenario repeats for one participant):
  1. all-clear (working + done, recent)
  2. one needs-human among working/done
  3. failed + blocked, no needs-human (discrimination)
  4. stale working, nothing else wrong
  5. mixed exceptions at 12 lanes
  6. mixed exceptions at 150 lanes (grouped summaries)
  7. 100 needs-human (exception flood)
  8. done-heavy with one blocked (completion must not bury the problem)
- Conditions: **static frame 0** (primary — thumbnails/animation-off)
  vs **animated loop** (secondary). Same scenario never in both
  conditions for one participant.
- **Mobile arm:** the ≤480 px vertical board
  (`flowchart.py render --mobile --width 400`) and the human-first
  fleet GIF at phone width (~390 CSS px, its native width) are separate
  conditions, not pooled with desktop: legibility at phone scale is
  part of the claim. Record rendered px size per condition; alt-text
  sidecars are *not* shown in the visual arm (a screen-reader arm
  using `.alt.txt` is a different claim, scored separately).
- Display: fixed size on screen (record px size + viewing distance;
  default: native 400px width, ~60 cm). No zooming, no legend, no
  explanation of colors/shapes before the naive arm. A one-line task
  framing only: "This image shows a fleet of software agents."
- Exposure: stimulus 3.0 s, then a blank/mask screen. Answers after
  the mask; no re-viewing. (A separate untimed arm may measure the
  ceiling, but it does not support the 3-second claim.)

## Questions (fixed order, after each stimulus)

1. Does a human need to do something? (yes / no / unsure)
2. What is the most urgent problem, if any?
   (needs a human / something failed / something is blocked /
   something is stalled / no problem)
3. Roughly how many lanes need a human? (0 / 1 / 2–5 / 6–20 / 20+)
4. Is most of the fleet moving, done, or stuck? (moving / done / stuck)
5. Confidence (1–5). Optional free text: "What did you look at first?"

Ground truth per scenario is recorded from the renderer's stdout
triage line at generation time, before any session runs.

## Pre-registered pass bars

Registered here before data collection; changing them after seeing
data invalidates the claim (report both if changed, labelled).

| measure | bar |
|---|---|
| needs-human detection (Q1, scenarios 2/5/6/7) | ≥ 90% correct |
| false alarm (Q1 yes on all-clear/stale-only) | ≤ 10% |
| most-urgent-problem (Q2) | ≥ 80% correct |
| failed-vs-blocked discrimination (Q2 on scenario 3) | ≥ 75% |
| count bucket (Q3) | ≥ 70% in correct bucket |
| moving/done/stuck (Q4) | ≥ 80% correct |
| 150-lane vs 12-lane Q1/Q2 gap | ≤ 10 points (scale must not break the glance) |

Failing any bar = the claim is narrowed to what passed (e.g. "detects
needs-human in 3 s; counts need longer") and the failing measure gets
a design change + retest with fresh naive participants. No silent
re-runs until it passes: every run is reported.

## Scoring sheet

One row per participant × scenario. CSV template:

```csv
participant_id,scenario,condition,arm,q1_needs_human,q1_correct,q2_urgent,q2_correct,q3_count_bucket,q3_correct,q4_state,q4_correct,confidence,excluded,notes
P01,mixed150,static,naive,yes,1,needs_human,1,2-5,1,stuck,0,4,0,
```

Scoring rules: `unsure` counts as incorrect for Q1 (a glance that
cannot decide has not triaged). Q3 bucket edges are as printed in the
question. Two independent scorers for free-text Q2 mapping; disagreements
resolved before unblinding condition assignments. Analysis: per-measure
proportion + Wilson 95% interval, confusion matrix for Q2, per-scenario
breakdown, naive vs trained vs color-vision arms reported separately.
Raw CSV (IDs only, no personal data) ships with any published result.

## Threats to validity (name them in any report)

- Synthetic fleets may be cleaner than real ones (real notes, real
  lane-name habits, messier mixes).
- Lab display ≠ phone thumbnail / chat embed / dark-mode surroundings.
  The mobile arm above covers phone width in the lab; a follow-up
  arm in a real chat client is still required before claiming the
  embedded case.
- Learning across scenarios inflates later trials: report first-trial
  performance separately; it is the purest naive measure.
- 3 s in a study (attentive, expecting a question) ≠ 3 s of divided
  attention in real work. The claim, if earned, is bounded to the
  tested setting.
- Small n: intervals will be wide; do not round a pass into a promise.

## What the proxy test does instead (today)

`tests/test_scale_3sec.py` verifies, on synthetic fleets: display ≤ 60
cells at 100–1000 lanes with every exception represented (individual or
its band's summary, counts exact); urgency order with the worst band
first; frame 0 held ≥ 1 s carrying red header + exception fill; all six
band fills present in urgency positions; status shapes pairwise
distinct in pixels (not color alone); header contrast ≥ 4.5:1; append
bytes bounded (< 900 B at 150 and at 1000 lanes); freshness stamp and
stale counts preserved under grouping and time advance; extreme themes
cannot wrap the GIF u16 dimensions. These are necessary preconditions
for the human claim — and nothing more.
