# Rust core (`rust/`)

Pure-Rust, **zero-dependency** modular core for fleet-gif: a single crate
(`fleet-gif-core`, lib + bin) that steals the proven conventions of the
existing `main.rs`/Python implementation — triage-first header, exact
counts, frame 0 is the whole story, silence renders as a stall — and
splits them into testable modules. Since v0.3 it is also the
**default path where parity holds**: `render` / `checkin` / `watch`
subcommands cover the grid's check-in → triage → GIF loop and add a
live terminal view, while flowchart/arch boards, themes, micro
wire, and command verbs stay in Python/`main.rs` (parity matrix
below — gaps are named, not papered over).

```sh
cd rust
cargo test                                   # acceptance suite
cargo run -- render ../examples/checkins.jsonl /tmp/fleet.gif 1797523420
cargo run -- ../examples/checkins.jsonl /tmp/fleet.gif 1797523420  # legacy form
cargo run -- --demo /tmp/fleet.gif           # synthetic labelled fleet
cargo run -- --demo /tmp/fleet.gif --keys    # opt-in stdin keyboard hook
cargo run -- checkin demo render working "frames" --file /tmp/checkins.jsonl
cargo run -- watch ../examples/checkins.jsonl --once --now 1797523420
../watch.sh                                  # live TUI (docs/WATCH.md)
```

## Modules

| Module | Responsibility |
|---|---|
| `model` | `Lane`, `Status` (unknown fails visible), staleness (>15m yellow `S`, >60m hard-stale) |
| `ingest` | Append-only JSONL check-ins, strict JSON object parser; latest per agent+lane wins (seq authority, else ts then line order); malformed lines counted as header `En`, never fatal (contract below) |
| `triage` | Urgency rank (needs → failed → blocked → stale → working → done), exact header counts `!n Fn Bn Wn Dn Sn En`, header tiers (alert/warn/ok), `HHMMZ` stamp, triage signature |
| `layout` | Adaptive geometry by lane count (below); widens for exact counts instead of clipping them; canvas hard-bounded (≤64 cells, ≤4096px wide) |
| `font` | 5×5 bitmap glyphs, pixel-width measurement, truncation with visible `..` marker |
| `gif::palette` | Fixed 16-color palette (dark preset), contrast-picked text color |
| `gif::lzw` | GIF LZW encoder **and** decoder (independent implementations; deferred clear at 4096; decoder validates min code size 2–8 and caps pixels at 16M) |
| `gif::frame` | Frames, dirty-rectangle deltas, connected-component split deltas, block serialization |
| `gif` | GIF89a encode (looping, delta frames, disposal=1; `try_encode_animation` errors instead of panicking/truncating past u16) / decode (extensions, local tables, interlace, disposal 1/2/3 compositing, transparency; allocation-capped) |
| `renderer` | Fleet → indexed canvas → animated GIF; status = shape + glyph + color, never color alone; folds past 64 lanes into summary cells |
| `hook` | Opt-in terminal-stdin keyboard state machine + terminal restore guard (incl. polling raw mode for watch) |
| `checkin` | Write side: name/status/note validation, JSON row escaping, monotonic-seq append + spool drain (std `File::try_lock`) |
| `watch` | Live TUI state + frame: exception focus, ack-confirm/assign-prompt modes, sanitized rendering, file-stamp polling, command.sh argv plans |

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
- **`seq` is the latest-wins authority when present** (grid parity):
  a plain integer in `0..=2^53-1`; when either row for a lane carries
  `seq > 0` the higher seq wins and an equal-seq replay keeps the
  first row, so a replayed older row never resurrects a lane whatever
  its `ts` claims. Legacy rows fall back to `ts`, then line order.
  Quoted/fractional/negative/oversized seq is malformed, never
  coerced to 0 (the grid coerces; this core fails visible).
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
  statuses count as failed — fail-visible), the fleet is empty, the
  data is bad (ingest errors / future-dated lanes, header `En`), or
  the whole fleet has been silent >60m (newest check-in age — grid
  `header_state` parity; flowchart/arch agree).
- **Warn** (yellow): blocked, stale working, or fleet silent >15m,
  with trustworthy data.
- **Ok** (green): everything else. A done-only fleet last heard from
  two hours ago is stale news, not an all-clear.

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

## CLI subcommands (default path)

```sh
fleet-gif-core render [checkins.jsonl] [out.gif] [now_epoch] [--frames N] [--demo] [--keys] [--state FILE]
fleet-gif-core checkin <agent> <lane> <status> <note> [--file F] [--out GIF] [--now EPOCH] [--frames N] [--no-render]
fleet-gif-core watch [checkins.jsonl] [--out GIF] [--command-sh PATH] [--from NAME] [--interval-ms N] [--now EPOCH] [--once] [--no-color] [--no-render]
fleet-gif-core [checkins.jsonl] [out.gif] [now_epoch]   # legacy render, unchanged
```

- **`render`** is the legacy positional form with a name: full
  render, atomic GIF write (temp sibling + fsync + rename), status
  line with exact header counts. A check-ins file literally named
  `render`/`checkin`/`watch` must be passed as `./render` etc.
- **`checkin`** is `checkin.sh`'s loop in Rust: validate
  agent/lane/status/note (name rule is command.py's stricter one),
  append one row with monotonic `seq` under the **same
  `.fleet-gif.lock` lock file** `checkin.sh` flocks — std
  `File::try_lock` (`flock(2)` on Unix, so shell and Rust writers
  exclude each other; `LockFileEx` on Windows, so native Windows
  appends with no `flock` program; rustc ≥ 1.89 for the core) —
  fsync file + directory, drain
  `checkins.spool.jsonl` first in spool order (corrupt spool row →
  visible `error/spool` failed row), then full-render the sibling
  `fleet.gif`. Lock unavailable/timeout (`FLEET_LOCK_TIMEOUT`,
  default 10s) spools the row and exits **3** — never dropped.
  Spool append and drain rename-aside serialize on the same
  `checkins.spool.lock` lock checkin.sh uses (D1 fix,
  docs/STRESS.md), so shell and Rust writers cannot lose each
  other's spooled rows. A poison spool row (bare `123`, empty
  agent, duplicate keys, bool/float `ts`, invalid UTF-8) drains
  as a visible `error/spool` failed row in both writers — it
  never wedges the drain or drops the live check-in behind it —
  and `checkin.sh` rejects an empty agent/lane up front.
  The post-append render is freshness-guarded (K2): rendered
  unlocked, renamed only if the input still matches the rendered
  snapshot under the lock, re-rendered fresh on a change, with
  a final render-under-lock fallback. An unlocked render must
  never rename a stale GIF over a concurrent check-in's newer
  one and bury its `needs_human`; `watch`'s sibling-GIF render
  uses the same guard. (`checkin.sh`'s grid render already runs
  under its flock.)
  Render failure after a saved row records `.render-spool` debt and
  exits **4**. Validation/usage exits **2**. Receipt names seq,
  triage header, tier, and GIF bytes.
- **`watch`** is the live terminal triage view (docs/WATCH.md):
  poll-mtime refresh, `j`/`k` exception focus, confirm-gated
  ack/assign delegated to `command.sh` as argv, sibling GIF kept
  current, raw mode restored on quit/error/panic. `--once` prints
  one plain frame for scripts and writes nothing.

## Parity matrix (honest gaps)

Grid = `main.rs` + `checkin.sh`; Python = flowchart/arch/command/
micro/theme tools. "Parity" means same semantics, not same bytes.

| Capability | Rust core | Grid / Python | Verdict |
|---|---|---|---|
| Triage header counts + order `! F B W D S E` + `HHMMZ` | exact, spaced (`!1 F1 …`) | exact, unspaced (`!1F1…`) | parity (spacing differs) |
| Header tier incl. fleet silence >15m/>60m | alert/warn/ok as above | red/amber/green, same rules | parity |
| Urgency sort bands + identity order in band | needs→failed→blocked→stale→working→done | same | parity |
| Future-dated lane rank | ranks with failures (non-needs) | ranks by claimed status; header still red | Rust stricter |
| Unknown status | kept as lane, counts failed, no `E` | error row synthesized, counts failed **and** `E` | counts differ in `E` |
| Malformed row | counted `E`, no lane | error lane + `E` (also counts `F`) | counts differ in `F` |
| Latest-wins | seq authority, else ts/line | seq authority, else ts | parity (bad seq: Rust malformed, grid coerces 0) |
| Check-in append: lock/seq/fsync/spool/drain | yes (std `File::try_lock`, all platforms) | yes (checkin.sh, POSIX shell) | parity; name rule stricter in Rust |
| Check-in render | full render every time, frame 0 always current | micro-append when triage unchanged, else compact | Rust simpler, more bytes; no append debt model beyond `.render-spool` |
| Display cap + folding | 64 cells, most-urgent individual + per-status summaries | 60 cells, exception-first weighted quota, done collapse >24, newest exception guaranteed individual | **gap**: >64 exceptions can fold in Rust GIF (watch shows all) |
| Layout | adaptive cards/flowchart/clustered/heatmap | fixed grid geometry (theme-tunable) | different by design |
| Frames/delays | 10 default (cap 60), 200cs + 50cs deltas | 4 frames, 120cs + 50cs | different by design |
| Themes/presets/glyph overrides | dark palette only | 4 presets + theme.json (grid + Python) | **gap** |
| Flowchart spec / arch map boards, mobile, PNG + alt sidecars | no | flowchart.py / arch_fleet.py | **gap** (Python stays) |
| Micro/codec wire, `--micro` check-in | no | micro.py / codec.py / checkin.sh | **gap** |
| Command verbs assign/ack/redirect/kill/poll/status | delegate to `command.sh` (watch ack/assign only) | command.py native | **gap** (no native verbs, no redirect/kill in watch) |
| Live watch TUI | yes (`watch`/`watch.sh`) | no equivalent | Rust-only |
| GIF decode/validate | yes (own decoder) | no | Rust-only |

Default-path rule: use Rust `checkin`/`render`/`watch` for the
grid loop; keep Python for boards/themes/micro/commands. Nothing
here claims the human 3-second test — it is not yet run
(docs/THREE-SECOND-TEST.md).

## Acceptance (measured)

`cargo test` — 35 tests, all passing, covering: zero dependencies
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
forced modes/selection, fleet-silence tiers, seq-authority ingest,
checkin validation/row roundtrip/spool drain, CLI render/checkin/
watch-once end-to-end, concurrent check-ins (8 processes, seqs
1..8 unique under the main lock), lock-timeout spool (exit 3) then drain —
  both now run on Windows CI too, not `cfg(unix)`,
watch exception focus + ack-confirm/assign-prompt state machine,
watch frame sanitization (no escape injection), command argv
plans, file-stamp change detection, terminal-guard panic-unwind
restore, and a PTY watch end-to-end (header, exception focus,
poll refresh, ack/assign argv against a fake command.sh, q quit,
tty restore).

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
  flowchart-spec input, no native command verbs — those live in
  `main.rs`/Python today (parity matrix above). This crate is the
  default path for the grid loop, not a replacement for the boards.
- No global keyboard hook, ever, by default (above).
- Release-profile size/speed not benchmarked here; GIF byte counts
  above are profile-independent, timings are not claimed.
