# Themes — customizable colors & UI

One config drives all three surfaces: fleet GIF (`main.rs`,
human-first rows by default; grid keys apply to the opt-in micro
grid), flowchart (`flowchart.py`), architecture board
(`arch_fleet.py`). Palette + header show/hide apply everywhere;
layout/glyph keys are surface-specific (below).
Preset parity between Rust and Python is test-enforced (`tests/test_theme.py`).

## Presets
`dark` (default) · `light` · `colorblind` (Okabe–Ito: green/blue/orange/
vermillion/pink, distinguishable under common color-vision deficiencies) ·
`high-contrast` (black bg, saturated status colors, white borders/text).

## Gallery + example themes (v0.3)

[examples/themes/](../examples/themes/README.md) renders one synthetic
fleet (`assets/demo-checkins.jsonl`, 2 needs-human / 1 failed / 2 blocked / 6 working / 25 done, human-first native 400×398, done collapsed to one row)
in every preset plus four JSON-only example themes — usable today via
`--theme examples/themes/<name>.json`, no code change:

| file | base | character |
|---|---|---|
| `hero.json` | dark | README/docs hero: working `#1e7a3c`, done `#33507e` muted so exceptions (default hex, unchanged) pop; ink-on-working contrast 3.0→4.8, ink-on-done 5.5→7.2 |
| `terminal.json` | dark | phosphor green `#c8f7c5` on `#0a0f0a`, amber blocked, violet failed |
| `midnight.json` | dark | deep indigo `#0b1026`, softer working/done |
| `paper.json` | light | warm cream `#f7f2e7`, ink `#26221a`, for print/docs embeds |

These are deliberately **not** registered presets: adding a preset name
needs `theme.py` + `main.rs` in parity (`tests/test_theme.py`), which is
a code change, not a gallery addition. Until then `--theme terminal`
fails loud (unknown preset) and the file path is the invocation. All
eight gallery files pass `theme.py` validation (ink/bg contrast
14.2–21.0 measured, status colors pairwise distinct, glyphs distinct)
and pin the same grid geometry (`grid_cols 4, grid_cell_w 48,
grid_cell_h 28`, micro mode only) so micro renders compare like
with like; preset colors in
`dark/light/colorblind/high-contrast.json` are unchanged from the
built-ins. Rationale + proxy metrics: [VISUAL.md](VISUAL.md).

## Pick a theme (precedence: CLI > env > file > dark)
```sh
./fleet-gif --theme colorblind checkins.jsonl fleet.gif
FLEET_THEME=light ./checkin.sh scout lane working "note"   # append honors it
python3 flowchart.py --theme high-contrast render spec.json out.gif
python3 flowchart.py --theme ./my-theme.json update spec.json out.gif "te done 2100"
./fleet-gif --theme light print-theme    # resolved palette + geometry
python3 theme.py colorblind              # resolved JSON
```
Flowchart spec may also carry `"theme": "light"` or a theme object.
Flowchart updates remember the base frame's theme via the `.state.json`
sidecar, so stacked cells never repaint in the wrong palette.

## Custom theme file (`theme.json`, merged over a preset)
```json
{"preset": "dark",
 "colors": {"working": "#00c853", "needs_human": "#ff1744", "bg": "#0b0e14"},
 "layout": {"grid_cols": 6, "grid_cell_w": 40, "grid_cell_h": 28, "grid_gap": 3,
            "grid_header_h": 12, "cell_w": 200, "cell_h": 60, "gap": 10,
            "header_h": 44, "label_w": 110},
 "glyphs": {"working": "W", "done": "D", "blocked": "B",
            "failed": "F", "needs_human": "N", "stalled": "S"},
 "header": {"show": true}}
```
- Colors (hex `#rgb`/`#rrggbb`): `bg ink muted arrow border working done
  blocked failed needs_human stalled pulse header_ok header_warn header_alert`.
  Header triage colors are separate from status colors.
- Layout: `grid_*` = micro-grid geometry (cols/cell/gap/header,
  `FLEET_MICRO=1` only — human rows are fixed ~400px geometry);
  `cell_w/cell_h/gap/header_h/label_w` = flowchart/board geometry.
- Glyphs: any A–Z letter per status (micro grid 3×5 font covers
  A–Z + digits; flowchart shows the glyph in the cell label +
  footer legend). Human rows always show the full status word.
  Color is never the only signal.
- `header.show:false` removes the header band/strip (height 0).

## Mechanics / limits
- Palette is baked into the GIF header. Appending with a different
  theme detects the palette mismatch and falls back to full render
  (compaction) instead of painting new rows in old colors.
- Changing micro grid geometry likewise compacts when cells no
  longer fit; switching human↔micro compacts (mode-distinct layout
  signatures).
- Zero added dependencies: Rust parses the same JSON/env itself;
  `theme.py` is stdlib-only. Idle drain still 0.
