# Recruitment + facilitator script — human 3-second test

Status: **ready to run, not yet run.** No participant has been recruited
with this script and no human result exists. Protocol + pre-registered
bars: [../docs/THREE-SECOND-TEST.md](../docs/THREE-SECOND-TEST.md).
Kit overview: [README.md](README.md).

Fill the bracketed fields before posting anything. Do not add claims
about fleet-gif, speed, or expected performance to any recruitment text:
participants must arrive naive, and the study must not promise a result.

## 1. Recruitment posting (copy, fill brackets)

> **Participants wanted: a 15-minute image-glance study**
>
> We are studying how people read a small status image at a glance. You
> will be shown a series of images for a few seconds each and asked
> multiple-choice questions about what you saw. No technical knowledge
> is needed, and there is nothing to prepare.
>
> - Time: about 15 minutes, [in person at LOCATION / by video call]
> - Compensation: [AMOUNT / GIFT CARD], paid whether or not you finish
> - Requirements: 18+, able to view images on a screen at arm's length
>   (glasses/contacts fine). You must not have seen the software this
>   study is about before — the screener below checks that.
> - We record only your answers and timing, under a participant ID.
>   No name is attached to your answers.
>
> To take part: [CONTACT / SIGN-UP LINK]. Sessions run [DATES].

Recruit outside the maintainer's own team and agent operators (dogfood
bias). Record the source per participant (pool / coworkers / panel) in
the session log, not in the responses CSV.

Arms: main naive arm n ≥ 24. Color-vision arm n ≥ 6 (self-report;
Ishihara screen if available) runs the `colorblind` theme kit as a
separate condition — recruit for it explicitly ("participants with
color-vision deficiency especially welcome for one arm of the study")
and never pool it with the main arm. Anyone who has seen fleet-gif or
its README/legend goes in a separate `trained` arm or is thanked and
not run; never pool.

## 2. Screener (ask verbatim, record answers)

1. "Have you ever seen or used a tool called fleet-gif, or seen its
   documentation or example images?" — yes ⇒ not naive arm.
2. "Do you work with the person running this study, or operate software
   agents as part of your job?" — record; team members excluded from
   the naive arm.
3. "Can you read text on this screen comfortably at this distance,
   with your usual glasses or contacts?" — no ⇒ exclude (log reason).
4. "Do you have any color-vision deficiency you know of?" — yes ⇒
   offer the color-vision arm.
5. "Are you 18 or older?" — no ⇒ do not run.

## 3. Consent (read aloud / show; participant agrees before starting)

> This study shows you images of a synthetic (made-up) fleet of
> software agents and asks what you noticed. Each image appears for
> 3 seconds. We record your answers, your confidence, and timing,
> under a participant ID only. We do not record audio or video
> [adjust if that changes]. You can stop at any time and still receive
> [COMPENSATION]. There are no right answers we expect from you
> personally — we are testing the image design, not you. Results may
> be published in aggregate with the raw answer data (IDs only).
> Questions: [CONTACT]. Do you agree to take part?

## 4. Facilitator script (verbatim; do not explain colors/shapes)

Setup: generate the kit first (README.md), open `session_plan.csv`,
display at 2× native size (~60 cm viewing distance; record actual px
size + distance in the session log). Static condition = the scenario's
`.frame0.png`; animated = its `.gif`. No zooming, no legend.

> "This image shows a fleet of software agents. I'll show you a series
> of images, each for 3 seconds, then ask the same five questions
> about each one. Answer with your first impression — guessing is
> fine, and 'unsure' is an allowed answer where offered. I can't
> explain what anything in the image means until the end."

Per trial, in `session_plan.csv` order for that participant:
show stimulus 3.0 s → blank/mask screen → ask, in this fixed order:

1. "Does a human need to do something?" (yes / no / unsure)
2. "What is the most urgent problem, if any?" (needs a human /
   something failed / something is blocked / something is stalled /
   no problem)
3. "Roughly how many lanes need a human?" (0 / 1 / 2–5 / 6–20 / 20+)
4. "Is most of the fleet moving, done, or stuck?"
   (moving / done / stuck)
5. "How confident are you, 1 to 5? What did you look at first?"

Record one row per trial in the responses CSV (template:
`responses-template.csv`), including `trial` number and `arm`.
No re-viewing. If a session is interrupted, mark those rows
`excluded=1` with the reason in `notes` — never delete rows.

## 5. Debrief (after the last trial only)

> "Thank you. The images were synthetic fleets from an open-source
> tool called fleet-gif; the study tests whether its status image can
> be understood in a 3-second glance by someone who has never seen it.
> [Optional: show one image again and explain the header/shapes.]
> Your answers are stored under your participant ID only. [COMPENSATION
> details.] If you'd like the results when they're published:
> [CONTACT / LINK]."

## 6. After data collection

```sh
python3 study/score.py responses.csv --ground-truth KIT_DIR/ground_truth.json
```

Report every run, pass or fail, with Wilson intervals, the Q2
confusion matrix, first-trial performance, arm separation, excluded
rows with reasons, and the threats to validity in
docs/THREE-SECOND-TEST.md. The raw CSV (IDs only) and the kit
`MANIFEST.json` ship with any published result. Until then, every
"3-second" mention in this repo is a design target, not a result.
