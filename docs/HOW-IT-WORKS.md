# How fleet-gif works — practical use and fine mechanics

This is the complete write-up: what you do with it day to day, then
every mechanism in the code, file by file, including the defects we
know about. Measured numbers are dated; synthetic examples are
labelled synthetic. Nothing here needs a server, account, or network.

---

## 1. The problem and the shape of the solution

A fleet of agents (subagents, coding agents, scheduled workers,
humans-in-the-loop) produces status as prose scattered across chats
and logs. The human conductor cannot glance at it, so stalls and
human-blockers surface late. Status meetings and dashboard servers
fix visibility by adding overhead: another service to run, another
format to feed, tokens spent narrating state.

fleet-gif's bet: **state is one append-only text file; the view is
one animated image in plain words; updates are partial GIF frames.**

```
agent ──checkin.sh──▶ checkins.jsonl ──append mode──▶ fleet.gif ──▶ human glance
                         (SSOT)          (2 partial frames)   header red? act
                                                              yellow STALE? ping
                                                              green/blue? leave it
architecture spec.json ──flowchart.py──▶ board.gif ──▶ human board
wire msg "cur done 87" ──stack_update──▶  +2 partial frames (~2 KB)
```

Four layers, independently adoptable (v0.2):

1. **Fleet GIF** (`main.rs` + `checkin.sh`): human-first by
   default (v0.5.0) — ~400 px, plain-word header, one named row per
   exception/working/stale lane (status word + shape + color, 18
   named rows max), done collapsed to one row, legend footer. The
   old cryptic micro grid (coded header, 60-cell cap) is opt-in
   only: `FLEET_MICRO=1` here, `FLEET_GIF_MICRO=1` in the rust/
   crate. Stall detection from check-in age either way.
2. **Flowchart board** (`flowchart.py`, `arch_fleet.py`): readable
   architecture cells (component / metric / gate) with the same
   partial-frame stacking, plus a sessions row (main chat always-on,
   side chats, voice) so conversations are fleet cells too. Mobile
   mode (≤480 px vertical, large text), static PNG + alt-text
   sidecars, and reduced-motion single frame are first-class
   (`docs/ACCESSIBILITY.md`).
3. **Micro wire** (`micro.py`, `codec.py`): how agents talk to each
   other about the fleet without burning tokens — rollups and
   escalations instead of prose, done-must-name-next instead of idle.
4. **Command verbs** (`command.py` + `command.sh`): cooperative
   intent down (`assign`/`ack`/`redirect`/`kill`/`poll`/`status`) on
   the same append-only JSONL shape. `kill` is a stop *request*,
   never a process kill (`docs/COMMANDS.md`).

Install is one command (`./install.sh`: macOS/Linux, no sudo,
dependency checks, `flock` shim for macOS, `--dry-run`,
`--prefix DIR`, idempotent, never overwrites fleet state). Adapter
snippets for Claude Code / Codex / Hermes / Muse live in
`docs/ADAPTERS.md` + `examples/adapters/`. The human 3-second
comprehension test is **NOT YET RUN** — frame-0 triage is a design
target with machine-proxy tests, not a human result
(`docs/THREE-SECOND-TEST.md`).

## 2. Practical use

### 2.1 Seeding and checking in

The conductor seeds every lane at dispatch so no lane is invisible:

```sh
./checkin.sh hermes reflex-v8 working "guard sweep round 2"
./checkin.sh muse spaces-audit working "classifying 115 spaces"
```

Workers check in at start, at least every ~15 minutes while working,
and immediately on block/fail/done/needs-human:

```sh
./checkin.sh claude shaft-humans blocked "waiting on MPFB assets"
./checkin.sh codex hoops-arcade needs_human "playtest verdict needed"
./checkin.sh muse spaces-audit done "115 classified, report written"
```

Rules that keep the SSOT honest (also in `SKILL.md`):

- Never backdate, never check in for another agent, never append
  `working` without real progress since the last check-in.
- Correct mistakes by appending a newer line; never edit the JSONL.
- Note = one line, evidence or exact ask, ≤1024 chars (quotes and
  backslashes are JSON-escaped by `checkin.sh`).
- End of swarm: every lane terminal (`done`/`failed`/`needs_human`).
  Leftover `working` = unfinished business, named in the verdict.

### 2.2 Reading the fleet GIF (human-first default)

- **Frame 0 is the whole story**: held longest, steady (no
  pulse/flash inversion), so a static thumbnail still triages.
  Animation only reinforces.
- **Header band** (72 px): plain words, exact counts — headline
  ("6 NEED YOU" / "ALL DONE" / "NO DATA"), then blocked/working,
  then done/stale/errors plus a `HH:MMZ` freshness stamp. Green
  all clear · yellow blocked/stalled · red needs-human/failed.
  Empty/missing/malformed/unknown/future/stale input renders a red
  header + error row, never green. (Micro mode's header is the
  coded `!n Fn Bn Wn Dn Sn` strip; that dialect also remains the
  machine triage signature and stdout line.)
- **Named rows sort by urgency**, not activity:
  `needs_human → failed → blocked → stale working → working → done`.
  Each row: shape + status word (`NEEDS YOU`/`FAILED`/`BLOCKED`/
  `STALE`/`WORKING`) + `agent/lane` (truncated with `..` past the
  row width). Done is always one "DONE n LANES" row. A check-in
  that changes triage or row layout compacts (full re-render);
  same-triage updates append header+row partials.
- **Word + shape, not just color**: needs-human = double frame +
  `!` (waiting on *you*), blocked = pause bars (waiting on someone
  else), failed = X, stale = dotted frame + clock, working = play
  triangle, done = check. Legend footer repeats chip + word.
  Distinct in every theme (`dark|light|colorblind|high-contrast`,
  `docs/THEMES.md`); themes apply palette + header show/hide in
  human mode, grid layout/glyph keys are micro-only.
- **Row color**: green working (pulses), blue done summary, orange
  blocked, red needs-human (flashes), magenta failed, yellow stale
  (working silent >15 min). Full notes:
  `FLEET_VERBOSE=1 ./fleet-gif checkins.jsonl fleet.gif` prints the
  legend (`agent/lane status age=…s note`) on stdout.
- **Scale**: at most 18 named rows + one "+N MORE …" summary per
  folded band + one done row (≤24 rows) at any fleet size,
  exception-first quota (newest exception always named, then
  oldest waiting) — exceptions are grouped, never dropped. Counts
  exact, never abbreviated or clipped: canvas is 400 px and widens
  only as far as a header line needs. (Micro mode: 60-cell cap,
  same quota idea, tested to 6,000 lanes.)
- **Playback is history**: stacked partial frames composite in
  order, so watching the loop replays the fleet evolving; the last
  frame is current state. Compaction (`./update.sh`, or auto-compact
  past 128 frames / 256 KB) collapses to a 4-frame loop with
  pulse/flash restored.

Conductor triage: red → surface the exact ask now. `FAILED` →
inspect/reassign/close, append `failed` or a new owner. `STALE`
→ ping owner once. `BLOCKED` → unblock or escalate to
`needs_human`. Green/blue → do nothing. The GIF is the meeting.

### 2.3 The flowchart board

Describe the system once as JSON (`examples/flowchart.spec.json`):

```json
{"title": "MY PIPELINE",
 "stages": [{"stage": "SOURCE", "cells": [
   {"wire": "ing", "component": "Ingest", "metric": "2100 labels",
    "bar": "gate: dedup", "status": "done"}]}],
 "sessions": [{"wire": "main", "component": "Main chat",
               "metric": "always-on", "bar": "chief", "status": "working"}]}
```

`wire` is the cell's short address; `component`/`metric`/`bar` are
the three text lines (name, current number, gate/kill line);
`status` colors the cell by **health, not completion** — a finished
lane whose gate failed is magenta. Stages render top→bottom with
flow arrows; `sessions` renders last, so the main always-on chat and
semi-permanent side chats sit on the same board as the work.

```sh
python3 flowchart.py render spec.json board.gif        # base / compaction
python3 flowchart.py update spec.json board.gif "cur done 87"
python3 flowchart.py demo                              # synthetic example
python3 flowchart.py render spec.json board.gif --mobile --width 400   # phone-legible
python3 flowchart.py export spec.json board.png --mobile   # PNG + .alt.txt/.alt.json
python3 flowchart.py alt spec.json                     # triage-first alt text
python3 flowchart.py render spec.json board.gif --reduced-motion --alt
```

The shipped hero `assets/flowchart.gif` is the mobile render of
`examples/flowchart.spec.json` (400×1430, 45,928 B, synthetic): the
840-px desktop board scales to ~6 px text on a phone, so the hero
ships at phone width with 13–18 px text instead (no mobile text
under 13px; narrow ≤340px boards get taller 4-line cells). Alt text for it:
"EXAMPLE PIPELINE architecture flowchart (synthetic), mobile board:
triage header — 1 needs-human, 1 failed, 1 blocked, 5 working,
5 done, health alert; stages SOURCE, CURATE, PUBLISH, SESSIONS,
one cell per component with metric and gate." Full alt text:
`python3 flowchart.py alt examples/flowchart.spec.json`.

Each update stacks two partial frames (header rollup patch + changed
cell) and records latest status/metric per wire in
`board.gif.state.json`, so the next compaction renders current truth
even though the spec file still holds the original statuses.

`arch_fleet.py` is the sibling renderer for boards whose cells are
bound to live check-in lanes (`examples/arch-map.json`): status comes
from `checkins.jsonl` latest-per-lane unless the map pins a
`health_override` (gate failure) or the cell is doc-sourced. It
full-renders two frames (pulse/flash) on each update rather than
stacking — simpler, and the right trade when the board is regenerated
from live state anyway. `ARCH=1 ./checkin.sh …` renders it instead
of the fleet GIF.

### 2.4 Agent-to-agent wire

Below the chief, prose is replaced by measured micro-messages
(§6, `docs/PROTOCOL.md`, `docs/BENCHMARKS.md`):

```
oa done 87 oc            lane oa done, metric 87, next oc
of b paths               lane of blocked: paths
w3 d2 b1                 rollup: 3 working, 2 done, 1 blocked
? license                escalate: decision needed on license
oa G agr M 85 K 85 N oc  task: goal agreement, bar 85, kill 85, next oc
0d:oa=87%>oc             same check-in, v1 byte-minimal (12 B, disk form)
```

Hierarchy: worker(0) → project lead(1) → program lead(2) →
department lead(3) → chief(4) → human(5). A level forwards only a
rollup count plus escalations. Done must name next; a lane with no
next proposes a proactive-question lane (question + evidence +
metric, or it dies). Only `?`/`b`/`f` escalate, and only the chief
talks to the human, in words, with a named default.

### 2.5 Putting the GIF anywhere

Attach `fleet.gif` to chat/Slack/Discord, embed in a README or status
page (`![fleet](fleet.gif)`), or link it from agent briefs. Because
the JSONL is append-only and human-readable, any tool can audit
history and the GIF can always be regenerated. There is deliberately
**no daemon**: a watch loop is documented
(`while true; do ./update.sh; sleep 30; done`) but installing a
persistent service is the operator's explicit decision, not a default.

## 3. Fine mechanics — renderer (`main.rs`, zero crates)

Single-file Rust, std only. Two render dialects, one CLI:

```
fleet-gif [checkins.jsonl] [out.gif] [now_epoch]                 full render
fleet-gif append [checkins.jsonl] [fleet.gif] <agent> <lane> [now]  partial stack
FLEET_MICRO=1 fleet-gif …                                        old cryptic grid
```

Default is human-first (§3.0); `FLEET_MICRO=1` selects the micro
grid exactly as before (§3.2–3.3, §3.5 micro path). The rust/
crate mirrors this with `FLEET_GIF_MICRO=1`. A mode switch on an
existing GIF compacts (layout signatures are mode-distinct), so
frame 0 never mixes dialects.

`now_epoch` is injectable so stall behavior is deterministically
testable; default is system time.

### 3.0 Human-first layout (default)

Canvas 400 px wide (widens only so an exact-count header line
never clips), header band 72 px (headline scale 3, count lines
scale 2), rows 20 px on a 22 px pitch starting at y=80, legend
footer 48 px. Rows: urgency bands in order, at most 18 named
(exception-first weighted quota; newest exception always named,
then oldest waiting; display order inside a band is identity, so
a check-in does not move its own row), one "+N MORE <WORD>"
summary per folded band, done always one "DONE n LANES" row.
WORKING in the header is total working; STALE is its >15 min
subset, named on line 3 and as its own row word. Frame 0 held
120 cs, later frames 50 cs, only working pulse / needs-you flash
differ. Append (§3.5) stacks header band + changed row when
triage signature AND human layout signature are unchanged;
anything else compacts. Measured (2026-12-20, synthetic):
full render 30.5 KB (12 lanes) to 42.7 KB (73 lanes), same-triage
append +1,537–1,625 B — bounded by header+row geometry, not
fleet size. Proxy: `tests/test_human_legibility.py`.

### 3.1 Loading state: `load_cells` + `field`

- Reads the whole JSONL, extracts `agent/lane/status/note/ts` per
  line with `field()`: find `"key"`, then `:`, then parse a quoted
  string (backslash escapes the next char) or a bare integer.
  This is **field extraction, not a JSON parser** — the documented
  price of zero dependencies. Consequences: `checkin.sh`
  JSON-escapes notes, so machine-written rows are safe;
  a hand-written line whose note contains the literal text `"ts":`
  before the real key would misparse. Machine-written lines (the
  normal path) are always in canonical key order and safe.
- Latest line per `agent/lane` wins (`HashMap` insert); display
  order is **urgency-band order** (needs-human first, done last),
  stable within a band, so problems surface at the top and
  completions never bury them. There is no delete: retiring a lane
  means archiving the JSONL and starting a new one (compaction from
  a pruned file also works). Fail-visible: empty/missing/malformed/
  unknown-status/future/stale (>1 h newest) input renders red +
  error cell; green requires ≥1 valid recent row.
- Empty agent+lane lines are skipped; unparseable `ts` becomes 0
  (which renders as maximally stalled — fail-visible, not silent).

### 3.2 Status, stall, header: `status_of`, `header_pixels`

`status_of(checkin, now) -> (palette_index, letter)`:

| status | age | color | letter |
|---|---|---|---|
| working | ≤900 s | green (2) | W |
| working | >900 s | yellow (7) | S |
| working | >3600 s | magenta (6) | S |
| done | any | blue (3) | D |
| blocked | any | orange (4) | B |
| needs_human / needs_human | any | red (5) | N |
| failed | any | magenta (6) | F |
| anything else | any | grey (9) | S |

Boundaries are strict `>`: exactly 900 s is still green, 901 s is
yellow (verified in tests). `done`/`failed` never stall.
Header: red if any needs-human/failed, else yellow if any blocked
or working-stale >900 s, else green; one white tick per cell.

### 3.3 Micro cell drawing: `cell_pixels`, `glyph`, `draw_glyph` (FLEET_MICRO=1)

Default geometry (theme-configurable, `theme.py`): grid layout
`cols=6, cell_w=40, cell_h=28, gap=3, header_h=12`, so 12 lanes
render 170×94. Display is hard-capped at `DISPLAY_CAP=60` cells
however many lanes exist: past 24 lanes done collapses to one
summary cell; past the cap each band keeps individual cells plus
one exact-count summary (`D42`-style letter+count, compact K form
above 999), so append bytes stay bounded (<900 B test-asserted at
150 and 1,000 lanes) instead of growing with fleet size.
Each cell is a palette-index buffer: border (dark, or white when
flashing), status fill, shape marks (double frame + `!` for
needs-human, pause bars for blocked, X for failed, dotted frame
for stale), a 3×5 bitmap glyph for the status letter at scale 2,
the cell number (or summary count), freshness ticks, and the
note-length bar `min(note.len()/4, cell_w-6)`. `note.len()` is
**bytes**, so non-ASCII notes bar longer — cosmetic only.
Glyphs are hand-drawn 5-row bitmasks; unknown chars draw blank.
Frame parity drives animation in full render: working cells pulse
green→light-green on odd frames; needs-human cells flash
white-fill/red-glyph. Append mode always passes `frame=0` (steady
state); pulse/flash return at compaction.

### 3.4 GIF encoding: `BitWriter`, `lzw`, `sub_blocks`, `write_frame`

The encoder is hand-written GIF89a, no image crate:

- Header `GIF89a`, logical screen size, packed field `0xF3`
  (global color table present, 8-bit color resolution, 16-entry
  table), background 0, aspect 0, then the fixed 16-color palette
  (index 0 near-black background, 1 white, 2–9 status colors,
  10 border, 11 cyan spare, 12–15 black padding).
- `NETSCAPE2.0` application extension with loop count 0 (forever).
- Each frame: Graphic Control Extension `21 F9 04 <packed> <delay_cs
  LE> 00 00` where packed = `disposal<<2`; Image Descriptor `2C`
  + left/top/width/height as LE u16 + packed 0 (no local table);
  LZW minimum code size byte; LZW data in ≤255-byte sub-blocks
  terminated by `00`. Trailer `3B`.
- **Disposal method 1** ("do not dispose" / keep previous canvas)
  on every frame is the load-bearing choice: partial frames
  composite over whatever is already drawn instead of clearing.
- LZW (`lzw`): min code size 4 (16 colors), clear code 16, EOI 17,
  dictionary keyed `(prefix_code, next_pixel) -> code`, next code
  from 18, code size starts 5 bits and grows to 12. The subtlety
  is the **decoder-lag rule**: the decoder adds a dictionary entry
  one step behind the encoder, so code size must increase when
  `next-1 == 1<<size`, not when `next` reaches it — get this wrong
  and large frames corrupt at the 32/64/128-entry boundaries. At
  4096 entries the encoder emits a clear code and resets. Bits are
  packed LSB-first by `BitWriter` into bytes.
- Delays: full-render frames 50 cs (4 frames = 2 s loop);
  appended partials 30 cs each. A stack of N check-ins therefore
  takes `2 + 0.6N` seconds to loop — the honest cost of playback
  history, bounded by periodic compaction.

### 3.5 Append mode: partial stack (human rows / micro cells)

1. Load cells; find the changed lane's index. Unknown lane → return
   false → caller full-renders.
2. Read the existing GIF; validate only magic `GIF89a`, length ≥14,
   trailer `0x3B`, and read canvas width/height from bytes 6–9.
   It **assumes** the file was produced by this renderer (same
   palette/geometry). Feeding it a foreign GIF is undefined —
   documented, not defended.
3. Compute the cell's sub-rectangle
   `x0 = GAP + (idx%4)*(CW+GAP)`, `y0 = HEADER+GAP + (idx/4)*(CH+GAP)`.
   If it exceeds the canvas (new row), return false → full render
   grows the canvas (compaction fallback).
4. Pop the trailer, `write_frame` the header strip
   `(0,0,width,10)` recomputed from all cells, then the changed
   cell `(x0,y0,32,24)`, both disposal=1, delay 30 cs; push trailer;
   write the whole file back; print
   `append cell=N (agent/lane) at x,y frames=+2 bytes_added=B total=T`.

Human path (`human_append_mode`): same contract, row geometry —
layout signature + triage signature must both match the GIF's
comment blocks and the palette must match the theme, else
compact; stacks the recomputed 400×72 header band + the changed
400×20 row (its summary/done row when folded), disposal=1,
30 cs. Measured +1,537–1,625 B (2026-12-20, 12–73 lanes).

Micro path measured: **+357 B median (353–362 B) per same-band
check-in** (2026-12-19, synthetic 12-lane fleet, 30 appends;
triage-count header + cell after LZW); full render 5,457 B
(170×94). The 650 B append / 40 KB compaction kill lines bind
micro mode only; human mode is bounded by header+row geometry. Wall times
in `docs/BENCHMARKS.md` are dated 2026-12-17 (quiet host); the
2026-12-19 host was under heavy parallel load, so bytes were
re-measured and times were not. The file
is rewritten whole each append (read-modify-write), so append cost
grows with stack size in I/O even though bytes added are constant —
another reason to compact periodically. Only header + changed cell
refresh: an untouched working cell does **not** turn yellow in the
GIF as it ages until compaction or its own next check-in, though
the header (recomputed from all cells on every append) does turn
yellow. That asymmetry is the main freshness limit of append mode.

### 3.6 `checkin.sh` / `update.sh`

`checkin.sh` is POSIX sh (~150 lines): optional `--micro` decode
(via `micro.py`); status whitelist, agent/lane charset
`[A-Za-z0-9._/-]` ≤64 chars, no `..`, note ≤1024 chars (exit 2,
nothing appended); `flock` on `.fleet-gif.lock` (10 s timeout)
serializing the JSONL append + GIF read-modify-write so concurrent
agents can't lose frames. Lock timeout or missing `flock` **spools**
the row to `checkins.spool.jsonl` (exit 3, never dropped; macOS
gets a python3 `fcntl` shim from `install.sh`); the next successful
check-in drains the spool first, seqs in spool order. Spool append
and drain rename-aside serialize on a dedicated `checkins.spool.lock`
flock (a bare rename-drain loses rows opened before the rename —
docs/STRESS.md D1); orphaned `checkins.spool.draining.*` files from
a crashed drainer drain first. The append
itself is a `python3` heredoc: monotonic `seq` under the lock,
JSON-escaped note, `fsync` before the render. Build renderer if
missing/stale (`rustc` from PATH or `~/.cargo/bin`); optional
`MICRO=1` echo of the micro code; `ARCH=1` board instead of the fleet GIF.
Render failure leaves the row saved, debt in `.render-spool`,
exit 4. End-to-end wall time: 6.6 ms median / 8.6 ms p90 measured
2026-12-17, **before** the python-append design — a floor, not a
current claim (see `docs/BENCHMARKS.md`); GIF growth +357 B median
re-measured 2026-12-19. `update.sh` is build-if-needed + full
render (compaction). Auto-compact: renderer append >128 frames or
>256 KB, flowchart stack >64 or >1 MB (`FLEET_COMPACT_FRAMES` /
`FLEET_COMPACT_BYTES`) triggers a full render instead.

## 4. Fine mechanics — flowchart board (`flowchart.py`, ~1,000 lines)

Python + Pillow. Desktop layout (theme-configurable): cell 176×54,
gap 8, stage-label gutter 96, header 38. Canvas width from the
widest stage, height from stage count + sessions row + footer. The
40-cell board measured in BENCHMARKS is 840×686; the shipped
synthetic example is 840×314 desktop, 400×1430 mobile (the hero).
Mobile mode: one full-width cell per row, width 280–480 px (fails
loudly outside), fonts 13–18 px, full-word triage header that wraps
instead of abbreviating, full status word per cell; mode is
remembered in the state sidecar so updates stay mobile. Static
export writes PNG + `.alt.txt` + `.alt.json` (alt also in the PNG
`Description` chunk; sidecars rewritten on every update).
Reduced-motion renders exactly one steady frame forever; updates
re-render instead of stacking, and the alt text rides in a GIF
comment. Details: `docs/ACCESSIBILITY.md`.

- `rows_of` appends `sessions` as a final `SESSIONS` row — main/side
  chats are ordinary cells, addressable by wire like any component.
- `layout` maps wire → (x,y); duplicate wires silently overwrite in
  the map (spec authoring error, not defended).
- `draw_cell`: rounded rectangle in status color, component (13 pt
  bold, truncated 24 chars), metric (12 pt bold, 24), bar/gate
  (10 pt, 26), and `wire + status[:4]` right-aligned. Truncation is
  silent — keep spec text short.
- `draw_header`: title left, rollup counts right (`w6 d23 b6 f4 n1`
  style, first letters), header color red if any needs-human/failed,
  else orange if blocked, else green. Note: flowchart header yellow
  tier is orange-blocked only; there is no stall age here (specs
  carry no timestamps).
- `render_base` draws stage labels, right-arrows between cells in a
  stage, down-arrows in the gutter between stages, and a legend
  footer. `render` applies the state sidecar, quantizes to a
  128-color median-cut palette, saves a single-frame GIF
  (duration 600 ms, loop 0). That single frame is the compaction
  target: stack → render → 1 frame, current state.
- **Stacking** (`stack_update`): load sidecar state, record
  `{status, metric?}` for the wire, deep-copy spec + apply state,
  redraw header strip and the one cell off-screen, quantize both to
  the **base frame's palette** (so partials composite without color
  shift; new colors snap to nearest of 128), encode as partial
  frames, splice before the trailer byte (asserted `;`).
  - On desktop the header partial is the rollup patch, not the
    full strip — title does not update in a stack (known limit;
    compaction fixes). On mobile the header patch is full-width, so
    a status change repaints the whole triage header.
  - Partial frame bytes are hand-assembled (`_partial_frame`):
    GCE `21 F9 04 04` (disposal=1 packed as `1<<2`), delay 60 cs,
    image descriptor with left/top, LZW min code 8, sub-blocks.
  - `_lzw` here is a second, independent LZW implementation
    (min code 8, dictionary keyed by `bytes` prefixes — simpler and
    slower than the Rust tuple-key version; fine at 177×55 px).
    Same decoder-lag size-growth rule, clear-code reset at 4096.
  - Unknown wire → `SystemExit` listing known wires; bad status in
    `parse_wire` → `SystemExit` with the grammar. Wire grammar:
    `<wire> <working|done|blocked|fail|failed|?> [metric words…]`,
    `?`→needs_human.
- Measured: 40-cell 840×686 board base 76,156 B, stacked updates
  2,095–2,249 B (2026-12-17); shipped 13-cell example base 28,195 B
  desktop / ~40.7 KB mobile hero, updates +2,346/+2,368/+2,652 B
  (2026-12-19). Readable text cells cost ~7× the ~357 B grid
  append: micro grid for machine wire, human rows / flowchart for the human board.
  Writes are tmp+rename atomic under a lock file; serialize
  concurrent updates to the same board through the conductor
  anyway.

`arch_fleet.py` (~730 lines) shares the palette/layout language
but binds cells to check-in lanes: `latest_checkins`
(real JSON parser here), `resolved_cells` applies live status unless
`health_override`, two-frame full render with pulse (working cells
dim to 82% on frame 0) and flash (needs-human white on frame 1),
48-color quantization. `update "<wire> <status> [metric] [next]"`
appends a real check-in row then re-renders; `--dry-run` prints the
row only. Map/checkins paths overridable via `FLEET_ARCH_MAP` /
`FLEET_CHECKINS`; agent name via `FLEET_AGENT`.

## 5. Fine mechanics — micro wire (`micro.py`, `codec.py`)

### 5.1 v1 byte-minimal (`micro.py`, ~186 lines, stdlib)

Grammar: `<level><status>:<lane>[=<metric>][><next>][!<ask>]`,
rollup `<level>:<n>w<n>d<n>b<n>f<n>?`, escalation prefix `^<target>`.
Status chars `w d b f ? n q` (working/done/blocked/failed/
needs-human/next-planned/question). Lane codes are 2-char base36
from a pre-registered JSON registry (`micro-lanes.json`, capacity
36²=1296; copy `examples/micro-lanes.json`, register explicitly with
`micro.py register <lane>` — encode/decode never invent or reassign
codes, unknown lane/code fails closed). Example codes prefer initials
(`agreement`→`oa`
in the example registry; assignment is first-come and then stable).
Registry writes are locked + atomic (tmp+fsync+rename); still
pre-register lanes at dispatch so encode never fails closed
mid-run. A missing/corrupt/duplicate-code registry fails closed. `decode` is regex-based (`MSG`/`ROLL`); rollup vs
check-in disambiguation: a message matching the rollup pattern and
not the message pattern is a rollup. Emoji exists only in
`display()` output. Escalation encoding replaces the level digit
with `^<target>` (`^4?:oa!license` = decision to chief). Roundtrip,
rollup, registry-uniqueness, legacy-alias, and bad-input rejection
are unit-tested.

### 5.2 v2 token-minimal (`codec.py`, 104 lines, stdlib)

Measured lesson: **bytes ≠ tokens**. Under BPE, punctuation/digit
clusters fragment (`0d:oa=87%>oc` = 12 B but 9 cl100k tokens), common
English words are 1 token (`done`, `working`), spaces merge into the
next token, and emoji cost 2–4 tokens. So the agent wire is
space-separated short fields (`oa done 87 oc`, 5 tokens), status
words kept whole, level implicit from channel, and a dictionary
(`micro-dict.json`) abbreviates only ≥5-char frequent domain words
(`agreement`→`agr`) in goal/slug fields. Task grammar
`<lane> G <goal> M <bar> K <kill> N <next>` makes every lane brief
one executable line: outcome, numeric metric bar, numeric kill
threshold, next lane. A lane with no numeric M/K does not run.
Decode is positional; goal text containing standalone `M`/`K`/`N`
tokens would split fields early — keep goals terse. `codec.py`
imports `micro.py` for the registry and loads the dictionary at
import time (missing dict = import failure, by design: fail loud).

## 6. Benchmarks and kill criteria

Full tables: [docs/BENCHMARKS.md](docs/BENCHMARKS.md). Headlines
(real check-in corpora aggregate only, raw logs not shipped; byte
counts re-measured 2026-12-19, wall times dated 2026-12-17):

- **Tokens** (n=101, cl100k proxy): JSONL 40.6 tok/msg, English
  19.1, emoji+lane 7.1, v1 micro 4.0, v2 bare 2.1 lossy / **~5 realistic** (~8× vs
  JSONL). Proxy tokenizer — ratios are the claim, not absolutes.
- **Bytes** (n=139 rerun, exact): JSONL 133.2 B, English 71.0,
  v1 5.0, v2 8.6, emoji 18.9. (Token column in that rerun is a
  chars/4 estimate because tiktoken was absent — labelled as such;
  do not quote it as token truth.)
- **GIF overhead**: human append +1,537–1,625 B vs 30.5–42.7 KB
  full rewrite (12–73 lanes, 2026-12-20); micro append +357 B
  median vs 5,457 B full rewrite (12 lanes, 2026-12-19);
  flowchart update ~2.1–2.7 KB vs base; binary 581,512 B stripped
  (2026-12-20). Idle drain is zero: no daemon/network.
  Check-in wall time 6.6 ms median is the dated 2026-12-17 floor
  (pre-python-append); re-measure on a quiet host.
- **Equivalence caveat**: the token ratios compare different
  payloads (JSONL carries agent/note/ts/seq; v2 realistic carries
  lane/status/metric/next). ~5 tok is the cost *if* that is the
  message agents need — not compression of the same check-in.
  `bench_tokens.py` pins this down reproducibly: seeded corpus,
  corpus + bench hashes (metric/next/registry/forms), pinned
  registry isolated from ambient `FLEET_LANES`.
- **Versus prose**: a prose status message costs ~71 B / ~19 tokens
  *and leaves no queryable state*; the JSONL line costs more bytes
  once (audit truth) while the wire message agents actually exchange
  costs ~5 tokens realistic, and the human reads a ~357 B GIF delta
  instead of a paragraph.

Kill criteria — if any trips in real use, park the tool and say so:
append >450 B at ≤24 lanes (scale bound <900 B) or >50 ms median on
a quiet host; flowchart update >5% of base bytes; <80% of lanes
checking in at start+terminal over one week; done lanes stop naming
next; leads forward prose instead of rollups; conductor still needs
chat archaeology to triage.

## 7. Known defects and limits (consolidated)

1. Minimal JSON extraction in `main.rs` (see §3.1); mitigated by
   `checkin.sh` validation, not eliminated for hand-written JSONL.
2. Append mode trusts the existing GIF's provenance (§3.5); foreign
   or hand-edited GIFs are undefined behavior. Compaction recovers.
3. Untouched cells' stall colors lag in append mode; header is
   always current (§3.5). Stack playback lengthens with check-ins.
4. No lane deletion/rename; archive-and-restart is the lifecycle.
5. Grid display caps at 60 cells: past that, bands summarize with
   exact counts — individual exception identity beyond the cap is
   in the JSONL/stdout legend, not the picture. Summary counts use
   compact K form above 999.
6. Flowchart: desktop header title doesn't restack; palette snap
   to the base frame's colors; text truncates with ellipsis
   (pixel-fitted, never overlapping); duplicate wires are a spec
   error. Mobile boards are tall (13 cells ≈ 1,372 px) — the alt
   text attention section is the short version.
7. `codec.py` task decode splits on standalone M/K/N; dictionary
   drift needs corpus-frequency discipline (≥20) or words stay whole.
8. Fonts: flowchart/arch renderers look for DejaVu in common paths
   and fall back to Pillow's default bitmap font — layout is tuned
   for DejaVu; fallback renders but may clip.
9. Windows: shell scripts assume POSIX sh; `flock` may be absent;
   Rust binary itself is portable. Untested on Windows — labelled.
10. Adoption is the real risk: a tracker nobody feeds lies by
    omission. The kill criterion (§6) exists for exactly this.
11. Commands: self-asserted identity on a trusted single host; a
    target that never polls is never stopped (silence → stale is
    the escalation). No auth/signatures; notes are inert data.
12. Human 3-second comprehension: NOT YET RUN. Proxy tests assert
    preconditions only (`docs/THREE-SECOND-TEST.md`).

## 8. File-by-file map

| file | lines* | role |
|---|---|---|
| `main.rs` | — | renderer: human-first rows (default) + micro grid (opt-in), urgency sort, caps, shapes, GIF+LZW, append, full render |
| `checkin.sh` | ~150 | validate, lock/spool, append JSONL (seq, fsync), build-if-needed, append frames |
| `update.sh` | ~12 | compaction |
| `command.py` / `command.sh` | ~400 / 6 | cooperative command verbs: assign/ack/redirect/kill/poll/status |
| `install.sh` | ~266 | one-command install: checks, flock shim, seed registry, smoke test |
| `flowchart.py` | ~1,018 | spec→board, stacking, mobile, alt export, reduced motion, demo |
| `arch_fleet.py` | ~727 | lane-bound pipeline board, live status, wire update, mobile/alt |
| `micro.py` | ~186 | v1 grammar, registry, rollup, display |
| `codec.py` | ~104 | v2 wire, task grammar, dictionary |
| `theme.py` | ~109 | theme presets + layout, shared by GIF/board (grid keys micro-only) |
| `bench_tokens.py` | ~289 | reproducible bytes/tokens benchmark (seeded corpus, bench hash) |
| `tests/` | 11 files | hermetic: human legibility, grid/micro, codec, flowchart, theme, panel, gate, command, mobile/a11y, scale/3-sec proxy, install, stress, study kit |
| `examples/` | 6 + adapters/ | synthetic check-ins, flowchart spec, arch map, lane registry, theme; adapter snippets |
| `assets/` | demo.gif + flowchart.gif | synthetic heroes: human-first demo (400×398); mobile flowchart board |
| `SKILL.md` | — | agent skill: when to check in, commands, never fake freshness, triage |

*Line counts as of 2026-12-19 (v0.2 working tree); they drift —
`wc -l` is the authority.
