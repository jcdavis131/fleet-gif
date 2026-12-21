# Visual design — 3-second triage, no legend (target, not a human result)

> **Human claim: NOT YET RUN.** No person has taken the 3-second test
> ([THREE-SECOND-TEST.md](THREE-SECOND-TEST.md) is the pre-registered
> protocol). Everything measured below is a machine **proxy** —
> preconditions for a fast glance, not evidence that a human glances
> successfully. Do not quote any number here as comprehension.

North star: a first frame that triages in ~3 seconds with no legend —
*who needs me, what's broken, what's moving, what's done* — at
thumbnail size, animation off, color vision varying.

## What the v2.0.0 hero changed, and why

The hero is the current renderer's output at native size:
`assets/demo.gif` is 400×472, 16,837 B, 4 frames, hero theme,
synthetic 36-lane fleet at fixed timestamp 1797523500, regenerated
from `main.rs` (`./fleet-gif --theme examples/themes/hero.json
assets/demo-checkins.jsonl assets/demo.gif 1797523500`) with alt
sidecars (`assets/demo.gif.alt.txt` / `.alt.json`). Header counts
each lane once ("2 NEED YOU" / "1 FAILED  2 BLOCKED  6 WORKING" /
"25 DONE  DEC 17 16:05Z" — dated stamp, `WORKING` fresh-only),
exceptions sort oldest-waiting first, and each needs-you/failed lane
gets an ask row under it (the decision, not just who; blocked only
for a named `TAP:` ask, negation-guarded). The status word is no
longer repeated per row — shape + fill + band order carry it, the
freed width shows the full lane name + waiting age, and the 56px
legend footer repeats shape + plain word per band (stale dotted
clock vs expired grey framed X differ by shape, word, and fill).
Ages freeze at the stamp ("AGES AT STAMP" in the legend), bounded
by the append compaction threshold. Proxy: `tests/test_v2_visual.py`
+ `tests/test_human_legibility.py` OCR header/ask/legend words from
frame-0 pixels. Human claim still **NOT YET RUN**.

Honest cost: ask rows make the board taller (472px vs the v0.5.0
hero's 398px) and raise the exception fill share (below) — the ask
is bought with vertical space. The theme gallery GIFs
(`examples/themes/*.gif`) still show the pre-v2 geometry until
regenerated with the same recipe; the hero is the current artifact.

## What the v0.5.0 hero changed, and why (superseded geometry)

Human-first became the default render, and the hero was that render
at native size: `assets/demo.gif` was 400×398, 36,403 B, hero theme,
synthetic 36-lane fleet. Header in plain words ("2 NEED YOU" /
"1 FAILED  2 BLOCKED  6 WORKING" / "25 DONE  16:05Z"), one named
row per exception/working lane (shape + status word +
`synthetic/<lane>`), done one "DONE 25 LANES" row, legend footer.
No presentation upscaling — the README image is the real artifact.
The coded micro grid survives opt-in only (`FLEET_MICRO=1` /
`FLEET_GIF_MICRO=1`). Proxy: `tests/test_human_legibility.py` OCRs
header/row/legend words from frame-0 pixels (!6 B6 W4 D57 S1
synthetic). Human claim still **NOT YET RUN**; study stimuli render
human-first.

## What the v0.3 hero changed, and why (superseded micro grid)

The v0.2 hero (`assets/demo.gif`, 170×68) showed 8 lanes at natural
size in the README: header glyphs 10 px tall, done occupying 2 of 8
cells at full saturation, working green competing with the exceptions
it should yield to. The v0.3 hero is a **synthetic** 36-lane fleet
(`assets/demo-checkins.jsonl`, agent name `synthetic`, every note
labelled synthetic, fixed timestamp 1797523500 = 16:05Z):

```
!2 F1 B2 W6 D25        12 display cells, 4 cols × 3 rows
row 1:  N  N  F  B     ← exceptions only
row 2:  B  W  W  W
row 3:  W  W  W  D25   ← 25 done lanes, one collapsed cell
```

1. **Exceptions own the top.** Urgency sort already did this; the fleet
   size was chosen so row 1 is exceptions only (the second blocked lane
   leads row 2), and done (past the 24-lane collapse
   threshold) is a single `D25` summary instead of 25 cells or a
   full-saturation minority. Completions cannot bury problems because
   they are one muted cell, bottom-right, last in reading order.
2. **Done/working recede, exceptions don't move.** The `hero` theme
   (`examples/themes/hero.json`, gallery in
   [examples/themes/](../examples/themes/README.md)) is `dark` with
   only `working #22a046→#1e7a3c`, `done #2d5fb4→#33507e`,
   `pulse` softened. Needs/failed/blocked keep their default hex, so
   the hero does not advertise colors users won't get; what changes is
   that green/blue stop shouting over red/magenta/orange. Side effect,
   measured: ink-on-working contrast 3.0→4.8, ink-on-done 5.5→7.2
   (WCAG ratio, same formula as `theme.py`).
3. **Presentation scale, disclosed.** Native render is 202×106
   (8,611 B). `assets/demo.gif` is that render at 3× nearest-neighbour
   (606×318, 21,430 B, frame 0 pixel-exact vs the native render,
   durations 1200/500/500/500 ms, loop and `fleet-triage` comment
   preserved). Upscaling adds **no information**; it fixes README
   presentation, where a 170 px image renders at 170 px and the header
   is 10 px tall. Real fleet GIFs are native size. Gallery renders are
   2× (404×212) for the same reason.
4. **Flowchart hero, same theme.** `assets/flowchart.gif` re-rendered
   mobile 400 px in `hero` (muted done/working, exceptions unchanged;
   v0.4 mobile legibility: bar/wire bold 14, stamp/legend 13 bold,
   stage/legend at ink contrast, 3-line title wrap, ≤340px 4-line
   cells — 400×1430, 45,928 B)
   with `--alt` sidecars (`flowchart.gif.alt.txt/.json`). Its layout
   is stage-ordered, so exceptions still sit in their stage rows —
   the header (`NEEDS YOU 1 FAILED 1 BLOCKED 1 WORKING 5 DONE 5 · ALERT`)
   carries triage, color muting only helps the eye land on
   red/magenta/orange when scanning. Area shares are unchanged by
   design; no layout claim is made for it.

Shape language remains a color-independent channel, paired with
the plain word in the legend (v2: not repeated per row): needs-human
double frame + `!`, blocked pause bars, failed X, stale dotted
frame + clock, expired grey solid frame + X, working play triangle,
done check — distinct in every theme.

## Proxy results (machine-measured, this repo's renderer)

First-frame counts match the synthetic data exactly: data
`needs_human 2, failed 1, blocked 2, working 6, done 25` = plain-word
header = GIF comments `fleet-human:…` +
`fleet-triage:!2F1B2W6D25S0X0E0R1A1` + `fleet-asof:1797523500`
(machine signature) in `assets/demo.gif` (400×472, 16,837 B,
4 frames, 15 display rows: 11 named + 3 ask + 1 done summary).
The GIF decodes under PIL (every frame loaded); flowchart counts
match `examples/flowchart.spec.json`. Gallery GIFs are pre-v2
geometry (400×398) until regenerated — see above.

| proxy | v0.2 hero | v0.3 hero (micro) | v0.5.0 hero (human) | v2.0.0 hero (ask rows) |
|---|---|---|---|---|
| lanes / display | 8 / 8 cells | 36 / 12 cells (done ×25) | 36 / 12 rows (done ×25) | 36 / 15 rows (11 named + 3 ask + 1 done summary ×25) |
| natural size in README | 170×68, 5,692 B | 606×318 (202×106 native), 21,430 B | 400×398 native, 36,403 B | 400×472 native, 16,837 B |
| header type at natural size | 10 px glyphs | 30 px glyphs (3× upscale) | headline glyphs 15 px, count lines 10 px, plain words | same, dated stamp |
| exception fill, % of row/cell region¹ | 22.9% | 27.8% | 27.0% | 35.8% (ask rows included) |
| done fill, % of row/cell region¹ | 16.6% (D2) | 5.6% (D25) | 6.0% (DONE 25 LANES) | 4.8% (DONE 25 LANES) |
| working fill, % of row/cell region¹ | 25.1% | 36.4%, at lower saturation | 33.0%, at lower saturation | 27.5%, at lower saturation |
| ink-on-working / ink-on-done contrast | 3.0 / 5.5 | 4.8 / 7.2 | 4.8 / 7.2 (hero palette unchanged) | 4.8 / 7.2 (hero palette unchanged) |

¹ Frame 0, header excluded, exact fill-color pixel share (v0.5.0 human: rows region y80–342; v2.0.0: y80–408).
Exception share rises modestly; the large move is done collapsing
from a sixth of the picture to a twentieth while representing 12×
more lanes.

Honest counter-proxy: at **equal display width** the new header
glyphs are *smaller* (more counts, wider native canvas): at 320 px
display, glyph height 15.8 px new vs 18.8 px old; at a 160 px
thumbnail, 7.9 vs 9.4 px. The win is natural-size presentation plus
hierarchy (exception row, collapsed done, muted greens), not glyph
size per pixel. A 120 px thumbnail (5.9 px glyphs) is color-and-shape
triage only in both versions — which is why shape language, not the
header digits, has to carry that size, and why the human protocol
includes a phone-width arm.

Gallery themes (all synthetic, same fleet): ink/bg contrast
`dark` 16.4 · `light` 16.5 · `colorblind` 16.2 · `high-contrast` 21.0 ·
`hero` 16.4 · `terminal` 16.2 · `midnight` 15.6 · `paper` 14.2 — all
pass `theme.py` validation and render through the Rust renderer; the four
new themes are JSON files only (see [THEMES.md](THEMES.md)).

## 3-second test: protocol summary + status

Full pre-registered protocol: [THREE-SECOND-TEST.md](THREE-SECOND-TEST.md).
In short: n ≥ 24 naive participants (never seen fleet-gif or its
legend), static frame 0 shown 3.0 s then masked, fixed questions
(needs-human? most urgent problem? count bucket? moving/done/stuck?),
pass bars registered before data collection (needs-human ≥ 90%,
false alarm ≤ 10%, most-urgent ≥ 80%, failed-vs-blocked ≥ 75%),
color-vision and mobile arms scored separately, first-trial
performance reported apart. **Status: not run, no human data, no
claim.** The human-first hero/gallery and `study/gen_stimuli.py`
stimuli (human-first, synthetic, labelled) are candidate stimuli
for that protocol; running it —
not another proxy — is what earns or kills the claim.

## Known visual limits (need code, not assets — not done here)

- **Micro header counts have no separators** (`!2F1B2W6D25`):
  fixed for humans by the plain-word default; micro mode keeps the
  coded strip for agent surfaces.
- **Glyph scale is fixed** in micro mode (cell letter and header at
  font scale ≤ 2); human mode fixes headline scale 3 / rows scale 2
  at 400 px. Larger type would need a font-scale theme key with
  `theme.py` + `main.rs` parity work.
- **New themes are files, not presets** (`--theme terminal` fails
  loud). Registering `terminal/midnight/paper` as presets is the same
  parity change; the gallery proves the palettes first.
- Blocked/stale rows render word/shape in dark ink
  (contrast-chosen) while neighbours are light-on-fill. Legible
  and shape-distinct, but the odd ones out; worth a human-test
  probe, not a silent change.
