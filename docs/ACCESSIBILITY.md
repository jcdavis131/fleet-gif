# Accessibility: mobile, static PNG, alt text, reduced motion

The board is a picture; these modes make sure nobody needs the picture —
or a wide screen, or motion — to get the triage story. Everything here is
additive: default desktop GIFs, stacked updates, and existing APIs are
unchanged (`render()` still returns `((w, h), counts, bytes)`,
`arch_fleet.render()` still returns `(w, h, counts)`).

## Mobile flowchart mode (narrow, vertical, large text)

One full-width cell per row, stage band above its cells, sessions last.
Width is 400px by default and must be 280–480px; anything else fails
loudly instead of shrinking text below legibility.

```sh
python3 flowchart.py render spec.json board.gif --mobile
python3 flowchart.py render spec.json board.gif --mobile --width 360
python3 arch_fleet.py render --mobile --out board.gif
```

```python
flowchart.render(spec, "board.gif", mobile=True, width=360)
flowchart.layout_mobile(spec, 360)          # (w, h, pos-by-wire)
arch_fleet.render(["board.gif"], mobile=True)
```

- Font sizes (px): title 18 bold, triage 16 bold, stage 15 bold,
  component 17 bold, metric 15 bold, bar/wire 14 bold, stamp/legend
  13 bold — no mobile text under 13px. Stage and legend words render
  in theme ink (not muted); ink-on-fill contrast is ≥4.5 in every
  preset (asserted in `tests/test_mobile_a11y.py`).
- Narrow boards (≤340px) use taller 4-line cells (component /
  metric / bar / wire, each full-width) so metric and gate text
  never truncate to fit the status word; wider boards keep 3 lines
  with wire/status riding the metric line and the bar full-width.
- The triage header wraps instead of abbreviating: title wraps to at most
  three lines, then full-word counts (`NEEDS YOU 1  FAILED 1  BLOCKED 1` /
  `WORKING 5  DONE 5`, packed to fit), then `as of HH:MMZ - ALERT|WARN|OK`
  (plus `STALE/ERROR` when true). Header height grows with the lines, so
  title and counts can never overlap. All five counts always show,
  including zeros.
- Every cell writes its full status word (`N pub NEEDS_HUMAN`), and the
  shape language still applies: double frame + `!!` = needs you, pause
  bars = blocked, X = failed. Color is never the only signal.
- Mobile boards keep stacking partial-frame updates like desktop ones,
  except the header patch is the full header width, so a status change
  repaints the whole triage header, not just the counts corner.
- Mode is remembered in `<out>.state.json` (`_mobile`, `_width`), so later
  `update`/compaction renders stay mobile. `--desktop` switches back.
  Precedence is explicit flag > environment > state sidecar, so
  `FLEET_MOBILE=0` (likewise `FLEET_REDUCED_MOTION=0`, `FLEET_ALT=0`)
  overrides a remembered mode without editing the sidecar.
- Font fallback is sized: where DejaVu is absent (stock macOS paths),
  Pillow >= 10.1 `load_default(size=...)` keeps the large mobile sizes
  instead of shrinking to the tiny bitmap default.

Desktop headers got the same legibility pass: the title shrinks, then
truncates with an ellipsis, so it never runs under the rollup counts; the
stamp carries the health word; header ink is black/white by luminance
(never white on the yellow WARN header — that was an `arch_fleet.py` bug).
Frame 0 is always the steady, full-strength frame: on the arch board the
working pulse and needs-human flash live only in frame 1, so a paused GIF,
a screenshot, or a chat preview still tells the whole story.

## Static PNG + alt text export

```sh
python3 flowchart.py export spec.json board.png --mobile   # PNG + alt sidecars
python3 arch_fleet.py export --mobile --out board.png
python3 flowchart.py alt spec.json          # print alt text
python3 arch_fleet.py alt                   # print alt text
```

```python
flowchart.export_static(spec, "board.png", mobile=True)
flowchart.alt_text(spec); flowchart.alt_json(spec); flowchart.write_alt(spec, "board.png")
arch_fleet.export_static("board.png", mobile=True)
arch_fleet.alt_text(); arch_fleet.alt_json()
```

`export` writes three files: `board.png`, `board.png.alt.txt`,
`board.png.alt.json`. Sidecar names include the full image name, so
`board.gif` and `board.png` in one directory have separate sidecars
(`board.gif.alt.txt` vs `board.png.alt.txt`) and can never overwrite
each other; pre-rename root-named sidecars (`board.alt.txt`) are removed
when alt is written or deleted. The PNG also carries the alt text in its
`Description` chunk (and the title in `Title`) — embedded text and
sidecars come from one snapshot, so they always agree. Rendering any
board to a `.png` path defaults to alt sidecars, as does `--alt` on a
GIF; sidecars are rewritten on every update, so they never describe the
previous state. `--no-alt` is explicit: it deletes the sidecars and
embeds no alt (no PNG `Description`, no GIF comment) rather than leaving
stale alt behind. Flowchart `export` is a pure snapshot of the spec as
given — it neither reads nor writes the state sidecar, and a spec with
no `_as_of` stamps `as of unknown` with alert health instead of
fabricating the current time.

Alt text is triage-first, in reading order:

```text
EXAMPLE PIPELINE architecture flowchart (synthetic)
Triage: NEEDS YOU 1, FAILED 1, BLOCKED 1, WORKING 5, DONE 5. Health: alert. As of 2026-12-20T03:24:10Z.
Needs attention first:
- Repo readiness [pub] needs_human: staged; license decision (stage PUBLISH)
- Predict lane [prd] failed: greedy; dead end (example) (stage PUBLISH)
- Fanout [fan] blocked: 5.4k pages; scaling 2.05x (stage CURATE)
Stages in reading order:
SOURCE:
- Ingest [ing] done: 2100 labels; gate: dedup
...
Legend: N means needs you, F means failed, B means blocked, W means working, D means done. ...
```

The JSON form carries the same content structured: `title`, `health`
(`alert|warn|ok`), `stale`, `errors`, `as_of`, `triage` (label + count in
triage order), `counts`, `attention` (needs-human/failed/blocked cells,
triage-sorted), `stages` (cells in reading order; arch cells add `lane`,
`source`, `doc_only`), `legend`, `reading_order`, and `alt_text`.

Alt fields are sanitized to a single line (newlines, control and bidi
characters collapsed; `<`, `>`, `"` neutralised), so a component/metric
cannot forge extra triage lines or break out of an alt attribute. Long
wire codes truncate with an ellipsis on the board; the status word
always stays visible. Malformed cells/specs render a red FAIL-VISIBLE
error board (and raise) instead of crashing or rendering green.

Honest limits: a sidecar only helps if the publishing surface uses it —
put the `.alt.txt` contents in the image's `alt` attribute / markdown alt
text yourself. PNG `Description` support in screen readers is spotty; the
sidecar is canonical. A tall mobile board is still a tall image; the
attention section of the alt text is the short version.

## Reduced motion

```sh
python3 flowchart.py render spec.json board.gif --reduced-motion --alt
python3 arch_fleet.py render --reduced-motion --alt --out board.gif
FLEET_REDUCED_MOTION=1 python3 arch_fleet.py render --out board.gif
```

```python
flowchart.render_reduced_motion(spec, "board.gif", mobile=True)
flowchart.render(spec, "board.png", reduced_motion=True)   # PNG works too
arch_fleet.render(["board.gif"], reduced_motion=True, alt=True)
```

- Exactly one frame, forever. Flowchart updates to a reduced-motion (or
  PNG) board re-render the single frame instead of stacking partial
  frames; the arch board drops the pulse/flash frame entirely.
- The single frame is the steady frame 0 described above, and a
  reduced-motion GIF with alt enabled embeds the alt text as a GIF
  comment (re-rendered on every update, so it cannot go stale; with
  `--no-alt` nothing is embedded and sidecars are deleted). `--static`
  is shorthand for `--reduced-motion --alt`; `--motion` switches a
  board back.
- `FLEET_REDUCED_MOTION=1` / `FLEET_ALT=1` opt in by environment. Bad
  boolean values fail loudly rather than silently animating.

## Themes

Pair these modes with the existing presets for vision needs:
`--theme high-contrast` or `--theme colorblind` (Okabe–Ito). See
[THEMES.md](THEMES.md). Status glyphs are enforced distinct per status,
and ink-on-fill contrast is chosen by luminance in every theme.

## Verify

```sh
python3 tests/test_flowchart.py
python3 tests/test_mobile_a11y.py
```

The a11y test is hermetic (synthetic spec/checkins, temp dir) and covers
the counterexamples: out-of-bounds mobile widths, white-on-yellow header
ink, alt sidecars going stale after an update or `--no-alt`, GIF/PNG
sidecar collision, env-vs-state precedence, unknown export stamp, alt
injection, long-wire fit, malformed cells, PNG embedded/sidecar
consistency, and a reduced-motion board stacking frames.
