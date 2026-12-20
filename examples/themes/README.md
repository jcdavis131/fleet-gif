# Theme gallery — same synthetic fleet, every theme

Every image below renders the **same synthetic fleet**
(`assets/demo-checkins.jsonl`, 36 lanes: `!2 F1 B2 W6 D25`, fixed
timestamp, agent name `synthetic` in the data itself) with the shipped
grid renderer, so the only variable is the theme. Done is collapsed to
one `D25` summary cell (past 24 lanes); row 1 is exceptions only.
Gallery GIFs are the native 202×106 render at 2× nearest-neighbour
presentation scale (404×212, pixel-exact, no new information); the
README hero `assets/demo.gif` is the `hero` render at 3× (606×318).
Real fleets render at native size. Design rationale and proxy metrics:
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

The four preset files here carry preset colors unchanged; they only pin
the hero grid geometry (`grid_cols 4, grid_cell_w 48, grid_cell_h 28`)
so the gallery compares like with like. `--theme dark` etc. remains the
canonical preset invocation.

| theme | first frame (synthetic `!2 F1 B2 W6 D25`) |
|---|---|
| `dark` (default) | <img src="dark.gif" width="404" alt="dark theme grid, synthetic fleet: header !2 F1 B2 W6 D25, needs-human, failed and blocked cells first, done collapsed to one D25 cell"> |
| `light` | <img src="light.gif" width="404" alt="light theme grid, synthetic fleet: header !2 F1 B2 W6 D25, exceptions first, done collapsed to one D25 cell"> |
| `colorblind` (Okabe–Ito) | <img src="colorblind.gif" width="404" alt="colorblind theme grid, synthetic fleet: header !2 F1 B2 W6 D25, vermillion needs-human, amber blocked, done collapsed to one D25 cell"> |
| `high-contrast` | <img src="high-contrast.gif" width="404" alt="high-contrast theme grid, synthetic fleet: header !2 F1 B2 W6 D25, saturated status colors on black, done collapsed to one D25 cell"> |

## Gallery themes (JSON only, no preset registration)

New in v0.3. These are example theme files, not built-in presets:
`--theme terminal` will not resolve, `--theme examples/themes/terminal.json`
will. Registering them as presets would need a `theme.py` + `main.rs`
change (parity is test-enforced) — deliberately not done here.
All pass `theme.py` validation (ink/bg ≥ 4.5, status colors pairwise
distinct, distinct glyphs) and render through both the Rust grid and
the Python flowchart.

| theme | intent | first frame (synthetic `!2 F1 B2 W6 D25`) |
|---|---|---|
| `hero` | README/docs hero: `dark` with working/done muted (`#1e7a3c` / `#33507e`) so exceptions — unchanged default hex — pop; white-on-working contrast 3.0→4.8, white-on-done 5.5→7.2 | <img src="hero.gif" width="404" alt="hero theme grid, synthetic fleet: header !2 F1 B2 W6 D25, muted working and done, exceptions at full saturation, done collapsed to one D25 cell"> |
| `terminal` | phosphor green on near-black; amber blocked, violet failed, pink-red needs-human | <img src="terminal.gif" width="404" alt="terminal theme grid, synthetic fleet: header !2 F1 B2 W6 D25, green-on-black, exceptions first, done collapsed to one D25 cell"> |
| `midnight` | deep indigo night palette, softer working/done | <img src="midnight.gif" width="404" alt="midnight theme grid, synthetic fleet: header !2 F1 B2 W6 D25, indigo background, exceptions first, done collapsed to one D25 cell"> |
| `paper` | warm light theme for print/docs embeds; ink on cream | <img src="paper.gif" width="404" alt="paper theme grid, synthetic fleet: header !2 F1 B2 W6 D25, warm cream background, exceptions first, done collapsed to one D25 cell"> |

## Regenerate

```sh
rustc -O -o fleet-gif main.rs   # or ./install.sh
for t in hero dark light colorblind high-contrast terminal midnight paper; do
  ./fleet-gif --theme examples/themes/$t.json \
    assets/demo-checkins.jsonl /tmp/$t-native.gif 1797523500
done
# then nearest-neighbour upscale for presentation (2x gallery, 3x hero),
# preserving frame durations, loop and the fleet-triage GIF comment.
# assets/demo.gif = hero at 3x; assets/flowchart.gif =
python3 flowchart.py --theme examples/themes/hero.json \
  render examples/flowchart.spec.json assets/flowchart.gif \
  --mobile --width 400 --alt
```

Counts in every gallery frame must match the synthetic data
(`!2 F1 B2 W6 D25`, GIF comment `fleet-triage:!2F1B2W6D25S0E0R1A1`);
if they do not, the gallery is stale, not the data.
