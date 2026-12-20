# Human 3-second test — ready-to-run kit

**Status: NOT YET RUN. No human results exist.** This directory makes
the pre-registered protocol in
[../docs/THREE-SECOND-TEST.md](../docs/THREE-SECOND-TEST.md) runnable
end to end; it does not run it, recruit anyone, or support any human
comprehension claim. Machine proxy tests
(`tests/test_human_legibility.py`, `tests/test_scale_3sec.py`,
`tests/test_proxy_hardening.py`) check preconditions only.
Stimuli render human-first (~400px plain-word rows, the shipped
default); `gen_stimuli.py` strips `FLEET_MICRO`/`FLEET_GIF_MICRO`
from the renderer environment so ambient env cannot silently
swap in the opt-in cryptic grid.

| piece | what it does |
|---|---|
| `gen_stimuli.py` | 8 synthetic scenarios → GIF + static frame-0 PNG + `ground_truth.json` (cross-checked vs the renderer's triage line) + seeded `session_plan.csv` + sha256 `MANIFEST.json` |
| `score.py` | responses CSV → per-measure rates + Wilson 95% intervals + pre-registered bar verdicts; arms never pooled; n<24 naive ⇒ `INSUFFICIENT_N`, no claim |
| `RECRUITMENT.md` | posting, screener, consent, verbatim facilitator script, debrief |
| `responses-template.csv` | one row per participant × scenario |

## Run it (owner/facilitator)

```sh
# 1. Generate the kit (fresh dir; refuses to mix generations).
python3 study/gen_stimuli.py --out /tmp/fleet-study --participants 24
# Color-vision arm kit, separate directory:
python3 study/gen_stimuli.py --out /tmp/fleet-study-cvd \
    --participants 6 --theme colorblind

# 2. Recruit + run sessions per RECRUITMENT.md (n>=24 naive,
#    3.0 s exposure, mask, fixed questions, no legend).
#    Fill one responses CSV from responses-template.csv.

# 3. Score. Correctness is recomputed from ground truth;
#    hand-filled q*_correct columns are ignored.
python3 study/score.py responses.csv \
    --ground-truth /tmp/fleet-study/ground_truth.json
```

Determinism: same seed + same renderer ⇒ byte-identical stimuli and
session plan (asserted in `tests/test_study_kit.py`), so a published
result can name exactly what participants saw via `MANIFEST.json`.

What would change the claim: only a scored run meeting the
pre-registered bars on ≥24 naive participants. Anything less — proxy
tests, dogfood, this kit existing — leaves the claim NOT YET RUN.
