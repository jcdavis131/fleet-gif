# Rust core (`rust/`)

Pure-Rust, **zero-dependency** modular core for fleet-gif: a single crate
(`fleet-gif-core`, lib + bin) that steals the proven conventions of the
existing `main.rs`/Python implementation — triage-first header, exact
counts, frame 0 is the whole story, silence renders as a stall — and
splits them into testable modules. It does not replace `main.rs` or the
Python tools; it is the library-shaped version of the same ideas, plus
adaptive layout and an opt-in keyboard hook.

```sh
cd rust
cargo test                                   # acceptance suite
cargo run -- ../examples/checkins.jsonl /tmp/fleet.gif 1797523420
cargo run -- --demo /tmp/fleet.gif           # synthetic labelled fleet
cargo run -- --demo /tmp/fleet.gif --keys    # opt-in stdin keyboard hook
```

## Modules

| Module | Responsibility |
|---|---|
| `model` | `Lane`, `Status` (unknown fails visible), staleness (>15m yellow `S`, >60m hard-stale) |
| `ingest` | Append-only JSONL check-ins, strict JSON object parser; latest per agent+lane wins (ts, then line order); malformed lines counted as header `En`, never fatal (contract below) |
| `triage` | Urgency rank (needs → failed → blocked → stale → working → done), exact header counts `!n Fn Bn Wn Dn Sn En`, header tiers (alert/warn/ok), `HHMMZ` stamp, triage signature |
| `layout` | Adaptive geometry by lane count (below); widens for exact counts instead of clipping them; canvas hard-bounded (≤64 cells, ≤4096px wide) |
| `font` | 5×5 bitmap glyphs, pixel-width measurement, truncation with visible `..` marker |
| `gif::palette` | Fixed 16-color palette (dark preset), contrast-picked text color |
| `gif::lzw` | GIF LZW encoder **and** decoder (independent implementations; deferred clear at 4096; decoder validates min code size 2–8 and caps pixels at 16M) |
| `gif::frame` | Frames, dirty-rectangle deltas, connected-component split deltas, block serialization |
| `gif` | GIF89a encode (looping, delta frames, disposal=1; `try_encode_animation` errors instead of panicking/truncating past u16) / decode (extensions, local tables, interlace, disposal 1/2/3 compositing, transparency; allocation-capped) |
| `renderer` | Fleet → indexed canvas → animated GIF; status = shape + glyph + color, never color alone; folds past 64 lanes into summary cells |
| `hook` | Opt-in terminal-stdin keyboard state machine + terminal restore guard |

## Ingest contract (fail-visible)

Parsing is a strict JSON object parser, not substring extraction:

- Only **top-level** keys count. Nested objects (`{"meta":{"agent":…}}`)
  and string contents (`"note":"\"agent\":\"evil\""`) cannot spoof fields.
- Keys compare **after unescaping** (`"ag\u0065nt"` is `agent`), and
  **duplicate keys** at any depth — including differently-escaped
  spellings — are malformed lines, never first/last-wins.
- `agent`/`lane`/`status` are required non-empty strings; `note` must
  be a string when present; unknown fields may hold any valid JSON
  (e.g. `"spooled":true`) but are validated. Trailing garbage, bad
  escapes, and lone surrogates are malformed.
- `ts` is **required**, a plain JSON integer in `1..=4102444800`
  (2100-01-01). Missing, quoted, fractional, exponent, boolean/null,
  zero/negative, millisecond-scale, and overflowing values are counted
  errors — never defaulted or coerced.
- **Empty, garbage, and future-dated data render red.** An empty file
  is `E1`; malformed lines are `En`; a lane stamped >300s in the
  future (past clock-skew allowance) counts in `En`, ranks with
  failures, and paints failed with `?`/`FUT` instead of staying
  fresh forever. The binary also warns on stderr in all three cases.

## Adaptive layout

| Lanes | Mode | Shape |
|---|---|---|
| 1–4 | Cards | Big cards: glyph, lane, agent, note, age |
| 5–12 | Flowchart | Stage-like cells with connector arrows |
| 13–36 | Clustered | Compact cells; urgency bands read as clusters |
| 37–64 | Heatmap | Dense glyph + index tiles; pattern over detail |
| 65+ | Heatmap + fold | Most urgent lanes individual; overflow folds into per-status summary cells (`+N done`…), footer states folded count |

Geometry widens to fit the exact header label + stamp (`D1234`, never
`D1K`, never clipped). Cell text truncates to whole glyphs with a `..`
marker so a clipped label never looks complete; counts are the one
thing that is never truncated.

**Scale cap:** at most 64 cells are ever drawn. Past 64 visible lanes
the most urgent stay individual and the rest fold into per-status
summary cells, with an on-canvas footer (`+N FOLDED INTO SUMMARY
CELLS - HEADER COUNTS EXACT`), a stderr warning from the binary, and
`folded=N` in its status line. Header counts always describe the
whole fleet. Layout also hard-caps cells (64) and width (4096px), so
canvas dimensions stay far below the GIF u16 limit at any fleet size
— no panic, no unbounded allocation (tested at 100,000 lanes).
Animation phases cap at 60 (`--frames` past that warns and caps).

## Delta frames

Frame 0 is the full canvas, held longest (200cs) and steady — a static
thumbnail still triages. Later phases pulse working lanes only, and
each phase is written as the dirty rectangle vs. the previous canvas
with **disposal=1 (keep)**, so playback accumulates exactly the
renderer's canvases. Unchanged phases become a 1×1 no-op frame so
their delay is honoured.

When one bounding box would cover more than a quarter of the canvas
but the changes are scattered components (pulse dots across a
heatmap) totalling less than half that box, the phase splits into
per-component sub-frames (max 26). Sub-frames carry 2cs each —
browsers clamp 0–1cs delays to 10cs, which would stall playback —
and the last sub-frame carries the remainder, so phase timing is
preserved. Small deltas stay exactly one frame per phase.

## Triage header tiers

- **Alert** (red): a lane needs a human, a lane failed (unknown
  statuses count as failed — fail-visible), the fleet is empty, or
  the data is bad (ingest errors / future-dated lanes, header `En`).
- **Warn** (yellow): blocked or stale working, with trustworthy data.
- **Ok** (green): everything else.

Needs-human = double frame + `!` (waiting on you); blocked = pause
bars + hatch (waiting on someone else); failed = X corners; stale =
dotted frame + `S`.

## Keyboard hook: opt-in stdin only, no global hook

`--keys` reads keys from **this process's stdin** — the terminal it
was launched in, while focused on this process:

| Key | Action |
|---|---|
| `j` / `k` (or ↓/↑) | Move cursor (clamps, never wraps) |
| `Enter` | Toggle expanded-detail footer |
| `t` | Triage-only filter (exceptions + stale) |
| `v` | Cycle view: auto → cards → flowchart → clustered → heatmap |
| `p` | Pause animation (single frame) |
| `r` | Refresh (re-read check-ins) |
| `q` / Ctrl-C | Quit (raw mode has no SIGINT, so byte 0x03 quits in the state machine) |

There is deliberately **no global keyboard hook**: no `/dev/input`
reads, no X11/Wayland capture, no accessibility APIs, no daemon
listening while other apps are focused. A global hook would need
unsafe platform FFI (breaking zero-dependency), elevated permissions
on most systems, and would observe keystrokes meant for other
programs — a keylogger-shaped surface for a status GIF. That trade is
declined. A future host that wants global keys can feed bytes to
`HookState::apply` itself; the state machine stays pure and safe.

Restore guarantees: `TerminalGuard` restores cursor/screen and the
saved `stty` mode on drop (including panic unwind), idempotently.
Every `stty` call **inherits stdin explicitly** — `Command::output()`
defaults stdin to null, which makes `stty -g` capture fail in a real
terminal (raw mode entered, never saved, never restored). The binary
never exits the process abruptly: refresh/write failures inside the
guard return as errors and the guard restores before reporting.
`--state FILE` serializes/restores the hook UI state
(`v1;cursor=…;expanded=…;view=…`) across sessions; restore is strict
(all fields exactly once, bounded numbers, known view — no silent
half-restore, no duplicate last-wins) and the cursor is clamped to
the live display list before use. A PTY end-to-end test
(`rust/tests/pty_hook.rs` + `pty_hook.py`) proves raw entry, `j`
move, Ctrl-C quit, and tty-mode restore on a real pseudo-terminal.

## Acceptance (measured)

`cargo test` — 22 tests, all passing, covering: zero dependencies
(manifest asserted empty), GIF roundtrip through the crate's own
decoder with per-frame composite equality, decoding the foreign
`assets/demo.gif`, LZW dictionary-reset roundtrip, dirty-rect/no-op/
split deltas, layout at 1/4/5/6/12/13/24/36/37/64 lanes (mode,
in-canvas, non-overlap), exact-count widening, triage tiers/order,
truncation widths, hook keys (incl. Ctrl-C) + strict state restore +
cursor clamp + terminal-guard restore + no-abrupt-exit/stty-inherit
source guards, PTY hook end-to-end, ingest latest-wins + strict
duplicate/nested/escaped-key rejection + `ts` validation +
empty/future/garbage-red, scale folding at 65/128/1,000/100,000
lanes with bounded canvas, decoder min-code/allocation guards,
forced modes/selection.

Sizes (10 phases; reproduce with `cargo run --example size_table`).
Fleet mix is labelled: statuses cycle
[needs_human, failed, blocked, working, working, done], agents
`agent{i%5}`, lanes `lane{i}`, notes `synthetic note {i}`, all
stamped 60s before `now` — except the demo row, which is
`examples/checkins.jsonl` verbatim. GIF bytes are deterministic and
profile-independent.

| Fleet | Lanes | Mode | Canvas | Folded | GIF frames | Bytes |
|---|---|---|---|---|---|---|
| cycle mix n=1 | 1 | cards | 175x76 | 0 | 10 | 1206 |
| cycle mix n=6 | 6 | flowchart | 344x124 | 0 | 10 | 3983 |
| cycle mix n=12 | 12 | flowchart | 344x224 | 0 | 10 | 13633 |
| cycle mix n=24 | 24 | clustered | 417x167 | 0 | 10 | 16117 |
| cycle mix n=64 | 64 | heatmap | 386x174 | 0 | 190 | 11629 |
| cycle mix n=65 | 65 | heatmap | 386x192 | 2 | 199 | 12445 |
| cycle mix n=128 | 128 | heatmap | 386x192 | 67 | 10 | 7314 |
| cycle mix n=1000 | 1000 | heatmap | 386x192 | 941 | 10 | 6003 |
| examples/checkins.jsonl (!1 F1 B1 W3 D2) | 8 | flowchart | 344x174 | 0 | 10 | 5126 |

Past the cap the canvas stops growing (386x192 at 65, 128, and 1,000
lanes alike); only header digits and summary labels change. The
10-frame demo GIF is 5,126B against a 15KB budget. Cross-checked
with Pillow (format, frame count, delays, tile rects) and visually
(frame 0 of each mode + expanded footer).

## Non-goals / not yet

- No theme files/presets, no micro-append to an existing GIF file, no
  flowchart-spec input — those live in `main.rs`/Python today; this
  crate is the core, not a replacement binary.
- No global keyboard hook, ever, by default (above).
- Release-profile size/speed not benchmarked; GIF byte counts above
  are profile-independent, timings are not claimed.
