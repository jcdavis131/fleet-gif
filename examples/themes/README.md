# Theme gallery — same synthetic fleet, every theme

Every image below renders the **same synthetic fleet**
(`assets/demo-checkins.jsonl`, 36 lanes: 2 needs-human, 1 failed,
2 blocked, 6 working, 25 done, fixed timestamp, agent name
`synthetic` in the data itself) with the shipped renderer,
human-first by default, so the only variable is the theme. Header
in plain words ("2 NEED YOU"), one named row per exception/working
lane, done collapsed to one "DONE 25 LANES" row, legend footer.
Gallery GIFs and the README hero `assets/demo.gif` (the `hero`
render) are native size 400×398 — no presentation upscaling;
what you see is what a real fleet GIF looks like. Design rationale and proxy metrics:
[docs/VISUAL.md](../../docs/VISUAL.md). Human 3-second comprehension:
**not yet run** — see [docs/THREE-SECOND-TEST.md](../../docs/THREE-SECOND-TEST.md);
nothing here is human evidence.

Use any of these as-is (they are plain theme JSON files, merged over a
preset — no code change needed):

```sh
./fleet-gif --theme examples/themes/terminal.json checkins.jsonl fleet.gif
python3 flowchart.py --theme examples/themes/paper.json render spec.json board.gif --mobile --width 400
FLEET_THEME=examples/themes/midnight.json ./checkin.sh scout lane working "note"
```

## Presets (shipped in `theme.py` / `main.rs`)

The four preset files here carry preset colors unchanged. Their
pinned grid geometry (`grid_cols 4, grid_cell_w 48, grid_cell_h 28`)
now applies only to the opt-in micro grid (`FLEET_MICRO=1`); human
mode applies palette + header show/hide at fixed 400px row geometry.
`--theme dark` etc. remains the canonical preset invocation.

| theme | first frame (synthetic, plain words) |
|---|---|
| `dark` (default) | <img src="dark.gif" width="400" alt="dark theme theme, synthetic fleet, human-first: header 2 NEED YOU, named needs-human, failed and blocked rows first, done collapsed to one DONE 25 LANES row"> |
| `light` | <img src="light.gif" width="400" alt="light theme theme, synthetic fleet, human-first: header 2 NEED YOU, named exception rows first, done collapsed to one DONE 25 LANES row"> |
| `colorblind` (Okabe–Ito) | <img src="colorblind.gif" width="400" alt="colorblind theme theme, synthetic fleet, human-first: header 2 NEED YOU, vermillion needs-human, amber blocked, done collapsed to one DONE 25 LANES row"> |
| `high-contrast` | <img src="high-contrast.gif" width="400" alt="high-contrast theme theme, synthetic fleet, human-first: header 2 NEED YOU, saturated status colors on black, done collapsed to one DONE 25 LANES row"> |

## Gallery themes (JSON only, no preset registration)

New in v0.3. These are example theme files, not built-in presets:
`--theme terminal` will not resolve, `--theme examples/themes/terminal.json`
will. Registering them as presets would need a `theme.py` + `main.rs`
change (parity is test-enforced) — deliberately not done here.
All pass `theme.py` validation (ink/bg ≥ 4.5, status colors pairwise
distinct, distinct glyphs) and render through both the Rust grid and
the Python flowchart.

| theme | intent | first frame (synthetic, plain words) |
|---|---|---|
| `hero` | README/docs hero: `dark` with working/done muted (`#1e7a3c` / `#33507e`) so exceptions — unchanged default hex — pop; white-on-working contrast 3.0→4.8, white-on-done 5.5→7.2 | <img src="hero.gif" width="400" alt="hero theme theme, synthetic fleet, human-first: header 2 NEED YOU, muted working and done, exceptions at full saturation, done collapsed to one DONE 25 LANES row"> |
| `terminal` | phosphor green on near-black; amber blocked, violet failed, pink-red needs-human | <img src="terminal.gif" width="400" alt="terminal theme theme, synthetic fleet, human-first: header 2 NEED YOU, green-on-black, named exception rows first, done collapsed to one DONE 25 LANES row"> |
| `midnight` | deep indigo night palette, softer working/done | <img src="midnight.gif" width="400" alt="midnight theme theme, synthetic fleet, human-first: header 2 NEED YOU, indigo background, named exception rows first, done collapsed to one DONE 25 LANES row"> |
| `paper` | warm light theme for print/docs embeds; ink on cream | <img src="paper.gif" width="400" alt="paper theme theme, synthetic fleet, human-first: header 2 NEED YOU, warm cream background, named exception rows first, done collapsed to one DONE 25 LANES row"> |

## Regenerate

```sh
rustc -O -o fleet-gif main.rs   # or ./install.sh
for t in hero dark light colorblind high-contrast terminal midnight paper; do
  ./fleet-gif --theme examples/themes/$t.json \
    assets/demo-checkins.jsonl examples/themes/$t.gif 1797523500
done
./fleet-gif --theme examples/themes/hero.json \
  assets/demo-checkins.jsonl assets/demo.gif 1797523500
# native 400x398, no upscale. assets/flowchart.gif =
python3 flowchart.py --theme examples/themes/hero.json \
  render examples/flowchart.spec.json assets/flowchart.gif \
  --mobile --width 400 --alt
```

Counts in every gallery frame must match the synthetic data
(2 needs-human, 1 failed, 2 blocked, 6 working, 25 done; GIF
comments `fleet-human:…` + `fleet-triage:!2F1B2W6D25S0E0R1A1`);
if they do not, the gallery is stale, not the data.
