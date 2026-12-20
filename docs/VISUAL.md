# Visual design — 3-second triage, no legend (target, not a human result)

> **Human claim: NOT YET RUN.** No person has taken the 3-second test
> ([THREE-SECOND-TEST.md](THREE-SECOND-TEST.md) is the pre-registered
> protocol). Everything measured below is a machine **proxy** —
> preconditions for a fast glance, not evidence that a human glances
> successfully. Do not quote any number here as comprehension.

North star: a first frame that triages in ~3 seconds with no legend —
*who needs me, what's broken, what's moving, what's done* — at
thumbnail size, animation off, color vision varying.

## What the v0.3 hero changed, and why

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
   cells — 400×1430, 45,795 B)
   with `--alt` sidecars (`flowchart.gif.alt.txt/.json`). Its layout
   is stage-ordered, so exceptions still sit in their stage rows —
   the header (`!NEEDS 1 FAILED 1 BLOCKED 1 WORKING 5 DONE 5 · ALERT`)
   carries triage, color muting only helps the eye land on
   red/magenta/orange when scanning. Area shares are unchanged by
   design; no layout claim is made for it.

Shape language is unchanged and remains the color-independent channel:
needs-human double frame + `!`, blocked pause bars + hatch, failed X,
stale dotted frame + `S`, distinct glyph per status in every theme.

## Proxy results (machine-measured, 2026-12-20, this repo's renderer)

First-frame counts match the synthetic data exactly: data
`needs_human 2, failed 1, blocked 2, working 6, done 25` = header
`!2F1B2W6D25` = GIF comment `fleet-triage:!2F1B2W6D25S0E0R1A1` in
`assets/demo.gif` and all 8 gallery GIFs. All GIFs decode under PIL
(every frame loaded); flowchart counts `!1 F1 B1 W5 D5` match
`examples/flowchart.spec.json`.

| proxy | v0.2 hero | v0.3 hero |
|---|---|---|
| lanes / display cells | 8 / 8 | 36 / 12 (done collapsed ×25) |
| natural size in README | 170×68, 5,692 B | 606×318 (202×106 native), 21,430 B |
| header glyph height at natural size | 10 px | 30 px |
| exception fill, % of cell region¹ | 22.9% | 27.8% |
| done fill, % of cell region¹ | 16.6% (D2) | 5.6% (D25) |
| working fill, % of cell region¹ | 25.1% | 36.4%, at lower saturation |
| ink-on-working / ink-on-done contrast | 3.0 / 5.5 | 4.8 / 7.2 |

¹ Frame 0, header strip excluded, exact fill-color pixel share.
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
pass `theme.py` validation and render through the Rust grid; the four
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
claim.** The v0.3 hero and gallery are candidate stimuli for that
protocol (synthetic, labelled, counts recorded above); running it —
not another proxy — is what earns or kills the claim.

## Known visual limits (need code, not assets — not done here)

- **Header counts have no separators** (`!2F1B2W6D25`): at thumbnail
  size `2F`/`W6` glyph pairs visually merge. Fix is in `main.rs`
  `header_label` (e.g. thin-space advance between groups) — outside
  the visual-assets lane; reported, not patched.
- **Glyph scale is fixed** (cell letter and header at font scale ≤ 2)
  regardless of cell size, so larger theme geometry adds color area,
  not larger type. A `grid_font_scale` theme key would need
  `theme.py` + `main.rs` parity work.
- **New themes are files, not presets** (`--theme terminal` fails
  loud). Registering `terminal/midnight/paper` as presets is the same
  parity change; the gallery proves the palettes first.
- Blocked cells render glyph/bars in `bg` ink (contrast-chosen), so
  `B` is dark-on-orange while neighbours are light-on-fill. Legible
  and shape-distinct, but the odd one out; worth a human-test probe,
  not a silent change.
