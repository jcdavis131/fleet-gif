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
one tiny animated image; updates are partial GIF frames.**

```
agent ──checkin.sh──▶ checkins.jsonl ──append mode──▶ fleet.gif ──▶ human glance
                         (SSOT)          (2 partial frames)   header red? act
                                                              yellow S? ping
                                                              green/blue? leave it
architecture spec.json ──flowchart.py──▶ board.gif ──▶ human board
wire msg "cur done 87" ──stack_update──▶  +2 partial frames (~2 KB)
```

Three layers, independently adoptable:

1. **Grid GIF** (`main.rs` + `checkin.sh`): one cell per lane,
   glanceable triage, stall detection from check-in age.
2. **Flowchart board** (`flowchart.py`, `arch_fleet.py`): readable
   architecture cells (component / metric / gate) with the same
   partial-frame stacking, plus a sessions row (main chat always-on,
   side chats, voice) so conversations are fleet cells too.
3. **Micro wire** (`micro.py`, `codec.py`): how agents talk to each
   other about the fleet without burning tokens — rollups and
   escalations instead of prose, done-must-name-next instead of idle.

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
- Note = one line, evidence or exact ask, no double quotes.
- End of swarm: every lane terminal (`done`/`failed`/`needs_human`).
  Leftover `working` = unfinished business, named in the verdict.

### 2.2 Reading the grid

- **Header bar**: green all clear · yellow blocked/stalled · red
  needs-human/failed. Ticks in the header count cells.
- **Cell color**: green working (pulses in compacted render), blue
  done, orange blocked, red needs-human (flashes white), magenta
  failed, yellow `S` working-silent >15 min, magenta `S` >60 min,
  grey `S` unknown status (a data bug made visible).
- **Letter** = status initial (W/D/B/N/F/S), **number** = lane index
  in first-appearance order, **white bar** = note length (bytes/4,
  capped). Full notes: `./fleet-gif checkins.jsonl fleet.gif` prints
  the legend (`agent/lane status age=…s note`) on stdout.
- **Playback is history**: stacked partial frames composite in
  order, so watching the loop replays the fleet evolving; the last
  frame is current state. Compaction (`./update.sh`) collapses to
  a 4-frame, 2-second loop with pulse/flash restored.

Conductor triage: red → surface the exact ask now. Magenta `S` →
inspect/reassign/close, append `failed` or a new owner. Yellow `S`
→ ping owner once. Orange → unblock or escalate to `needs_human`.
Green/blue → do nothing. The GIF is the meeting.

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
```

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
of the grid.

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

## 3. Fine mechanics — grid renderer (`main.rs`, 286 lines, zero crates)

Single-file Rust, std only. Two modes:

```
fleet-gif [checkins.jsonl] [out.gif] [now_epoch]                 full render
fleet-gif append [checkins.jsonl] [fleet.gif] <agent> <lane> [now]  micro-stack
```

`now_epoch` is injectable so stall behavior is deterministically
testable; default is system time.

### 3.1 Loading state: `load_cells` + `field`

- Reads the whole JSONL, extracts `agent/lane/status/note/ts` per
  line with `field()`: find `"key"`, then `:`, then parse a quoted
  string (backslash escapes the next char) or a bare integer.
  This is **field extraction, not a JSON parser** — the documented
  price of zero dependencies. Consequences: notes must not contain
  unescaped quotes (`checkin.sh` rejects quotes/backslashes);
  a hand-written line whose note contains the literal text `"ts":`
  before the real key would misparse. Machine-written lines (the
  normal path) are always in canonical key order and safe.
- Latest line per `agent/lane` wins (`HashMap` insert), but cell
  **order is first-appearance order** (a separate `order` vec), so
  cells never move when a lane updates — spatial memory works.
  There is no delete: retiring a lane means archiving the JSONL and
  starting a new one (compaction from a pruned file also works).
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

### 3.3 Cell drawing: `cell_pixels`, `glyph`, `draw_glyph`

Geometry constants: `COLS=4, CW=32, CH=24, GAP=2, HEADER=10`.
Canvas width is fixed `4*32+5*2=138`; height grows by rows:
`10 + rows*24 + (rows+1)*2` (12 lanes → 138×90; 13 → 138×116).
Each cell is a 32×24 palette-index buffer: 1 px border (dark, or
white when flashing), status fill, a 3×5 bitmap glyph for the status
letter at scale 2 (10×10 px at offset 3,3), the 1-based cell number
in scale-1 glyphs at (16,14), and the note-length bar
`min(note.len()/4, 26)` white pixels on row `CH-3`. `note.len()` is
**bytes**, so non-ASCII notes bar longer — cosmetic only.
Glyphs are hand-drawn 5-row bitmasks for W/D/B/N/F/S and digits;
unknown chars draw blank. Numbers fit to 999 (3 digits end at
x=30); a 1000th cell would draw into the border/next row — the
documented lane ceiling, far above the ~40-lane readability limit.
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

### 3.5 Append mode: `append_mode` (the micro-stack)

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

Measured (2026-12-17, synthetic 12-lane fleet, 20 appends):
**~356–380 B added per same-band check-in** (triage-count header + cell after
LZW), median process wall ~8 ms; full render 5,853 B / ~23 ms
median over 20 runs (process spawn dominates; CPU is ~ms). The file
is rewritten whole each append (read-modify-write), so append cost
grows with stack size in I/O even though bytes added are constant —
another reason to compact periodically. Only header + changed cell
refresh: an untouched working cell does **not** turn yellow in the
GIF as it ages until compaction or its own next check-in, though
the header (recomputed from all cells on every append) does turn
yellow. That asymmetry is the main freshness limit of append mode.

### 3.6 `checkin.sh` / `update.sh`

`checkin.sh` is POSIX sh: optional `--micro` decode (via `micro.py`,
note fields joined with `_` then restored to spaces — notes with
literal underscores survive, spaces in metric/ask don't, by design);
status whitelist and agent/lane charset `[A-Za-z0-9._/-]` and
note quote/backslash rejection (exit 2, nothing appended — verified);
`flock` on `.fleet-gif.lock` (10 s timeout, exit 3) serializing the
JSONL append + GIF read-modify-write so concurrent agents can't
lose frames (without `flock`, e.g. stock macOS, serialize through
the conductor); `printf` append with `date +%s`; build renderer if
missing/stale (`rustc` from PATH or `~/.cargo/bin`); optional
`MICRO=1` echo of the micro code; `ARCH=1` board instead of grid;
`exec` the append. End-to-end measured: **6.6 ms median, 8.6 ms p90**
over 30 check-ins on an 8-lane fleet, +~360 B GIF each.
`update.sh` is build-if-needed + full render (compaction).

## 4. Fine mechanics — flowchart board (`flowchart.py`, 240 lines)

Python + Pillow. Layout constants: cell 176×54, gap 8, stage-label
gutter 96, header 38. Canvas width from the widest stage, height
from stage count + sessions row + footer. The 40-cell example board
is 840×686; the shipped synthetic example is 840×314.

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
  - The header partial is only the **right 240 px rollup patch**,
    not the full strip — title and left header color do not update
    in a stack (known limit; compaction fixes). The patch does carry
    the new header color in its region.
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
- Measured (2026-12-17, 40-cell 840×686 board): base 76,156 B,
  render ~463 ms median; stacked updates **2,095 / 2,127 / 2,249 B**
  at 32–93 ms — ~36× fewer bytes than rewriting the base. Readable
  text cells cost ~10× the 200 B grid cell: grid for machine wire,
  flowchart for the human board. State sidecar writes are
  non-atomic and unlocked; concurrent updates to the same board can
  race (serialize through the conductor, same as check-ins without
  flock).

`arch_fleet.py` (177 lines) shares the palette/layout language
(cell 176×58) but binds cells to check-in lanes: `latest_checkins`
(real JSON parser here), `resolved_cells` applies live status unless
`health_override`, two-frame full render with pulse (working cells
dim to 82% on frame 0) and flash (needs-human white on frame 1),
48-color quantization. `update "<wire> <status> [metric] [next]"`
appends a real check-in row then re-renders; `--dry-run` prints the
row only. Map/checkins paths overridable via `FLEET_ARCH_MAP` /
`FLEET_CHECKINS`; agent name via `FLEET_AGENT`.

## 5. Fine mechanics — micro wire (`micro.py`, `codec.py`)

### 5.1 v1 byte-minimal (`micro.py`, 160 lines, stdlib)

Grammar: `<level><status>:<lane>[=<metric>][><next>][!<ask>]`,
rollup `<level>:<n>w<n>d<n>b<n>f<n>?`, escalation prefix `^<target>`.
Status chars `w d b f ? n q` (working/done/blocked/failed/
needs-human/next-planned/question). Lane codes are 2-char base36
from a pre-registered JSON registry (`micro-lanes.json`, capacity
36²=1296; copy `examples/micro-lanes.json`, register explicitly with
`micro.py register <lane>` — encode/decode never invent or reassign
codes, unknown lane/code fails closed). Example codes prefer initials
(`agreement`→`oa`
in the original registry because `ag` was taken; assignment is
first-come and then stable). Registry writes are non-atomic and
unlocked — pre-register lanes at dispatch to avoid concurrent
first-use races. `decode` is regex-based (`MSG`/`ROLL`); rollup vs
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

Full tables: [docs/BENCHMARKS.md](docs/BENCHMARKS.md). Headlines,
all 2026-12-17, real check-in corpora (aggregate only; raw logs are
not shipped):

- **Tokens** (n=101, cl100k proxy): JSONL 40.6 tok/msg, English
  19.1, emoji+lane 7.1, v1 micro 4.0, v2 bare 2.1 lossy / **~5 realistic** (~8× vs
  JSONL). Proxy tokenizer — ratios are the claim, not absolutes.
- **Bytes** (n=139 rerun, exact): JSONL 133.2 B, English 71.0,
  v1 5.0, v2 8.6, emoji 18.9. (Token column in that rerun is a
  chars/4 estimate because tiktoken was absent — labelled as such;
  do not quote it as token truth.)
- **GIF overhead**: check-in 6.6 ms median end-to-end, +200 B;
  grid append 203–209 B vs 5,853 B full rewrite; flowchart update
  ~2.1 KB vs 76 KB base. Idle drain is zero: no daemon/network.
- **Versus prose**: a prose status message costs ~71 B / ~19 tokens
  *and leaves no queryable state*; the JSONL line costs more bytes
  once (audit truth) while the wire message agents actually exchange
  costs ~5 tokens realistic, and the human reads a 200 B GIF delta instead of
  a paragraph. Overhead is below the prose baseline on every axis
  except raw disk bytes, where append-only history is the point.

Kill criteria — if any trips in real use, park the tool and say so:
append >300 B or >50 ms median; flowchart update >5% of base bytes;
<80% of lanes checking in at start+terminal over one week; done
lanes stop naming next; leads forward prose instead of rollups;
conductor still needs chat archaeology to triage.

## 7. Known defects and limits (consolidated)

1. Minimal JSON extraction in `main.rs` (see §3.1); mitigated by
   `checkin.sh` validation, not eliminated for hand-written JSONL.
2. Append mode trusts the existing GIF's provenance (§3.5); foreign
   or hand-edited GIFs are undefined behavior. Compaction recovers.
3. Untouched cells' stall colors lag in append mode; header is
   always current (§3.5). Stack playback lengthens with check-ins.
4. No lane deletion/rename; archive-and-restart is the lifecycle.
5. Grid ceiling ~40 readable lanes, 999 numbered; fixed 4 columns.
6. Flowchart: header title/left color don't restack; 128-color
   palette snap; silent text truncation; duplicate wires overwrite;
   sidecar/registry writes non-atomic and unlocked.
7. `codec.py` task decode splits on standalone M/K/N; dictionary
   drift needs corpus-frequency discipline (≥20) or words stay whole.
8. Fonts: flowchart/arch renderers look for DejaVu in common paths
   and fall back to Pillow's default bitmap font — layout is tuned
   for DejaVu; fallback renders but may clip.
9. Windows: shell scripts assume POSIX sh; `flock` may be absent;
   Rust binary itself is portable. Untested on Windows — labelled.
10. Adoption is the real risk: a tracker nobody feeds lies by
    omission. The kill criterion (§6) exists for exactly this.

## 8. File-by-file map

| file | lines | role |
|---|---|---|
| `main.rs` | 286 | grid renderer: load, status/stall, glyphs, GIF+LZW, append, full render |
| `checkin.sh` | ~40 | validate, lock, append JSONL, build-if-needed, append frames |
| `update.sh` | 7 | compaction |
| `flowchart.py` | 240 | spec→board, stacking, wire parse, demo |
| `arch_fleet.py` | 177 | lane-bound pipeline board, live status, wire update |
| `micro.py` | 160 | v1 grammar, registry, rollup, display |
| `codec.py` | 104 | v2 wire, task grammar, dictionary |
| `bench_tokens.py` | ~55 | bytes/tokens benchmark, labelled proxy/estimate |
| `tests/` | 4 files | hermetic: grid append/disposal/stall/alias, micro, codec, flowchart |
| `examples/` | 3 files | synthetic check-ins, flowchart spec, arch map |
| `SKILL.md` | — | agent skill: when to check in, never fake freshness, triage |
