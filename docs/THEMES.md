# Themes — customizable colors & UI

One config drives all three surfaces identically: grid (`main.rs`),
flowchart (`flowchart.py`), architecture board (`arch_fleet.py`).
Preset parity between Rust and Python is test-enforced (`tests/test_theme.py`).

## Presets
`dark` (default) · `light` · `colorblind` (Okabe–Ito: green/blue/orange/
vermillion/pink, distinguishable under common color-vision deficiencies) ·
`high-contrast` (black bg, saturated status colors, white borders/text).

## Pick a theme (precedence: CLI > env > file > dark)
```sh
./fleet-gif --theme colorblind checkins.jsonl fleet.gif
FLEET_THEME=light ./checkin.sh scout lane working "note"   # grid append honors it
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
- Layout: `grid_*` = grid geometry (cols/cell/gap/header);
  `cell_w/cell_h/gap/header_h/label_w` = flowchart/board geometry.
- Glyphs: any A–Z letter per status (grid 3×5 font covers A–Z + digits;
  flowchart shows the glyph in the cell label + footer legend). Color is
  never the only signal.
- `header.show:false` removes the triage strip (grid header height 0).

## Mechanics / limits
- Grid palette is baked into the GIF header. Appending with a different
  theme detects the palette mismatch and falls back to full render
  (compaction) instead of painting new cells in old colors. Same-theme
  append stays ~200–300 B.
- Changing grid geometry likewise compacts when cells no longer fit.
- Zero added dependencies: Rust parses the same JSON/env itself;
  `theme.py` is stdlib-only. Idle drain still 0.
