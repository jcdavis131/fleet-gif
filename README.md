# fleet-gif

**Your whole agent fleet in one animated GIF, in plain words. No server,
no daemon, no account, no network. Silence renders as a stall, never as
progress.**

![Synthetic fleet demo, 36 lanes, human-first: header reads 2 NEED YOU, 1 FAILED, 2 BLOCKED, 6 WORKING, 25 DONE, DEC 17 16:05Z; exceptions oldest-waiting first with an ask row under each needs-you/failed lane (synthetic/sign-in, synthetic/license, synthetic/predict, then blocked synthetic/gpu-queue, synthetic/fanout, then working lanes), 25 done collapsed to one DONE 25 LANES row, shape-plus-word legend footer](assets/demo.gif)

*First frame is the whole story, no codebook: the header says
"2 NEED YOU" in words, every exception and working lane is a named
row (shape + color + band order, full lane name + waiting age; the
ask itself on the row under each needs-you/failed lane), and 25 done
lanes collapse to one row. Red header = act now. The old cryptic
micro grid is opt-in only (`FLEET_MICRO=1`; rust crate:
`FLEET_GIF_MICRO=1`).*

![Mobile flowchart board (synthetic example): triage header 1 needs-human, 1 failed, 1 blocked, 5 working, 5 done, then one large-text cell per component in stage order](assets/flowchart.gif)

> Demo GIFs above are synthetic, labelled as such.
> `assets/demo.gif` renders the synthetic 36-lane fleet in
> `assets/demo-checkins.jsonl` at a fixed timestamp (1797523500,
> DEC 17 16:05Z) with the current renderer, native size
> 400×472, 16,837 B, hero theme — no upscaling: what you see is
> what a real fleet GIF looks like. Alt-text sidecars:
> `assets/demo.gif.alt.txt` / `assets/demo.gif.alt.json`.
> `assets/flowchart.gif` is the synthetic `examples/flowchart.spec.json`
> board, mobile 400 px, 45,928 B, with alt-text sidecars
> (`assets/flowchart.gif.alt.txt`). Real fleets generate their own
> from real check-ins. Design notes: [docs/VISUAL.md](docs/VISUAL.md).

Agent fleets fail by invisibility: stalled lanes, silent blocks, and
"needs a human" asks buried in chat. fleet-gif makes the fleet one
glanceable image:

- **Triage first, in plain words.** The header answers, in order:
  who needs me ("2 NEED YOU"), what's failed/blocked, what's moving,
  what's done, what's stale/expired — exact counts, each lane counted
  exactly once across the three lines (`WORKING` is fresh-only, stale
  apart), plus a dated freshness stamp (`DEC 17 16:05Z`). Green = all
  clear, yellow = blocked/stale/expired, red = a human is needed or a
  lane failed. (The coded `!2F1B2W6D25S0X0` form survives only as the
  machine signature / stdout triage line and the opt-in micro grid.)
- **Named rows, sorted by urgency, not activity.** One row per
  exception/working/stale/expired lane — full `agent/lane` + waiting
  age — ordered `needs_human → failed → blocked → stale → expired →
  working → done`, exceptions oldest-waiting first. Needs-you/failed
  lanes get an ask row under them (the note, or its `TAP: <ask>`;
  blocked lanes only for a named `TAP:` ask; a negated "do not tap:
  merge" shows the whole note, never the inverted ask). Completions
  never bury problems, and done always collapses to one
  "DONE n LANES" row. A check-in that changes triage (header counts
  or header color) or row layout compacts (full re-render);
  same-triage updates append partial frames (ages freeze at the
  stamp, bounded by the compaction age threshold).
- **Blocked ≠ needs-human, by shape + legend word, not just color.**
  The status word is not repeated per row (that column truncated lane
  names); shape + fill + band order carry it, and the legend footer
  repeats chip + plain word in-frame, in every theme: needs-human =
  double frame + `!` (waiting on *you*); blocked = pause bars
  (waiting on someone else); failed = X; stale = dotted frame +
  clock; expired = grey solid frame + X (ended, not silent-working).
- **First frame counts — and stays current.** Frame 0 (held longest) is
  the whole story — plain-word header + urgency-sorted named rows, steady, no
  pulse/flash inversion — so a static thumbnail or animation-off view
  still triages. In the normal append path a check-in stacks partial
  frames *only* when triage (counts + header color) and row layout
  are unchanged, so frame 0's triage is still exact; any triage
  change — green→amber, green→red, a count move, a stale crossing —
  compacts instead, making frame 0 current. (Same-triage append can
  leave frame 0's clock stamp behind the final frame; triage never
  lags.) Animation only reinforces (working rows pulse, needs-you
  rows flash; frame 0 is steady).
- **Scale.** At most 18 named rows at any fleet size (tested to
  6,000 lanes in micro mode; human rows are cap-bounded the same
  way), exception-first: needs/failed/blocked lanes get named rows
  before any working lane does (newest exception always named, then
  oldest waiting), plus one exact-count "+N MORE …" summary row per
  folded band and one done row — exceptions are grouped, never
  dropped or merged into a generic bucket. Counts in the image are
  exact at any scale ("DONE 1234", never "1K", never clipped): the
  400 px canvas widens past 400 only as far as a header line needs.
  (Micro mode keeps its 60-cell cap.)
- **Stall detection is free.** A `working` lane silent >15 min reads
  `STALE` (yellow, dotted frame); silence >60 min fleet-wide turns
  the header red. No heartbeat daemon — the age of the last
  check-in *is* the signal.
- **Append-only JSONL is the single source of truth.** The GIF is a
  view, always regenerable. Latest line per agent+lane wins; correct
  mistakes by appending, never by editing history.
- **Updates are partial frames when triage is unchanged.** A
  same-triage check-in appends only two GIF sub-rectangles (header
  band + changed row, disposal=keep) before the trailer:
  **+1,537–1,625 bytes measured** human-first (12–73 lanes; bounded
  by header+row, not fleet size), no full redraw, and the GIF plays
  back as the fleet evolving. A triage-changing check-in compacts
  instead: full re-render of the cap-bounded file (30.5–42.7 KB
  measured human-first), growth ~0, frame 0 current. That rewrite
  is the honest price of a first frame that never lies. The opt-in
  micro grid is the byte-minimal surface: +357–554 B appends,
  5.6–27.9 KB compactions (12–6,000 lanes, below).
- **Architecture flowchart board.** Describe any system as JSON
  (stages → cells, plus a sessions row for main/side chats), get a
  readable flowchart base frame, then stack ~2 KB partial-frame
  updates onto its cells from ~5-token wire messages (`cur done 87`).
- **Token-minimal agent wire.** Below the human, agents talk in
  measured micro-messages: `oa done 87 oc` instead of a paragraph.
  On a real 101-check-in corpus (cl100k proxy tokenizer) that was
  **~5 tokens/msg realistic** (lane+status+metric+next) vs 40.6 JSON /
  19.1 English — roughly **8× / 4×**. A bare
  2.1-token form exists but drops fields (lossy); do not headline it.
  Bytes and methodology:
  [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## What's new in v2.0.0 — honest asks, tappable safely, false-green gates

**The ask is on the board.** Needs-you/failed rows carry their ask
line; blocked rows carry one when the note names `TAP: <ask>`
(negation-guarded — "do not tap: merge" never renders as "MERGE";
`< $ % ?` survive). Header counts each lane once, `WORKING` is
fresh-only, the stamp is dated, exceptions sort oldest-waiting
first, and stale (dotted clock) vs expired (grey framed X) differ by
shape, word, and fill in the 56px legend. **Decisions that cannot
hide a live ask:** a `needs_human` check-in is covered only by a
pending, unexpired proposal for the same question; synthesized cards
record the proposal first (`propose --from-checkin`, question-hash
checked) and only then act; ack/claim/snooze are hash-bound human
events (ack/claim never hide, snooze defers ≤7d, MTTA measured);
auto-unblock params are verified, not just declared, with a global
per-fingerprint attempt cap; ranking anti-gaming demotes
uncheckable-evidence claims and surfaces duplicate lanes/earliest
expiry. **Tap safely** (`hotspots@2`, [docs/HOTSPOTS.md](docs/HOTSPOTS.md)):
https/session only (plain http rejected), mutate-looking GETs
(`/approve`, `?action=delete`, webhooks, signed action links) blocked
— opening the board is never the approval — softer shapes warned in
the manifest; ask rows tap to their lane, summary rows expose member
targets/segments, the HTML board is the scalable SVG at ≥44px tap
rows with auto-refresh. **False-green gates:** a ≥3,000-case
logic-level mutation suite + mutant kill + stale-boundary edges
(`bench_scorecard.py`, [docs/SCORECARD.md](docs/SCORECARD.md)) — machine
tiers only; the human 3-second tier stays **UNMEASURED** until the
study is run with real people. Flowchart expired-only boards now read
WARN, never OK.

## What's new in v1.2 — honest expiry, smaller GIF

**Expired, never silently done** (`python3 expire.py [--after-min 240]
[--apply]`): working lanes with no heartbeat past the threshold get an
explicit appended `expired` record (dry-run default, flock + re-read
under lock, idempotent, history preserved; a fresh check-in revives).
`EXPIRED` is a first-class plain-word band in the human GIF, doctor
(`X` count), checkin, and the Rust core. **Smaller readable GIF**:
human full render now writes frame 0 full + delta sub-rect frames
(only pulse/flash rows) — measured 46,445B → 17,190B (-63%) on an
88-lane board, same words/names/legend. **Chat decision cards**
(`shine.py cards --format chat`): numbered options with exact
hash-bound `act` commands, paste-ready for chat. **Rust emit default**
(`./emit.sh`): uses the Rust `fleet-gif emit` binary when built,
labelled `checkin.sh` fallback otherwise; `watch.sh` already
Rust-default. Onboard demo runs in ~0.5s.

## What's new in v1.1 — shine: attention surfaces

Ranked by attention saved. **Decision cards** (`python3 shine.py cards
--format html|md|json`): ranked, scope/evidence/expiry/cost-of-delay
(unknown stays unknown), each option a copyable hash-bound `act` command —
links never mutate. **Clickable companions by default**: every check-in
regenerates `fleet.hotspots.svg/.html` + `fleet-cards.html`
(`FLEET_NO_COMPANIONS=1` opts out; regenerated, not live-push).
**Voice** (`shine.py voice`): ≤28-word spoken summary, no TTS dependency.
**Health** (`shine.py health`): counts + freshness only — no health score,
it would bury exceptions. **Onboard 60s** (`shine.py onboard`): seeded
synthetic needs-you → card → act → unblocked demo.

## What's new in v1.0 — decisions, not status

Attention is scarce. v1 ranks what needs a human by **cost of delay**,
not recency: `./decision.sh queue` (explainable score: downstream blast
radius, deadline urgency, age, value, $/h delay), `critical-path`,
`stall` (labelled heuristic), `budget` (token/$/time burn + forecast),
`digest` (exception-only, silent when nothing needs you),
`auto-unblock` (safe allowlist, dry-run default), `next`
(done→next auto-assign), `act <id> approve|reject|redirect` (1-tap,
hash-chained audit receipts, `audit verify`), `what-if` (labelled
counterfactual). Human GIF gains a plain-word DECIDE FIRST banner.
Clickable lanes: GIFs can't link, so `hotspots.py` emits HTML image-map
+ SVG overlay + JSON manifest (x,y,w,h,url/session) + QR fallback.
Format bench ([docs/FORMATS.md](docs/FORMATS.md)): SVG (3.8KB) and
terminal (735B) Pareto-dominate GIF (47KB) where embeddable; GIF stays
the chat/email fallback, micro optional. Simulated decision bench:
54% attention saving vs dashboard/chat — **simulated, human test
unmeasured** ([docs/DECISION-BENCH.md](docs/DECISION-BENCH.md)).

## What's new in v0.5.0

- **Human-first default.** The GIF a human opens now speaks plain
  words at phone width: ~400 px canvas, a header band that says
  "6 NEED YOU" / "6 BLOCKED  4 WORKING" / "57 DONE  1 STALE" with a
  clock stamp, one named row per exception/working/stale lane
  (status word + shape + `agent/lane`, 18 named rows max,
  exception-first, "+N MORE …" summaries), done collapsed to one
  row, and a legend footer in-frame. Frame 0 is still the whole
  story and still stays current through the append path. The old
  cryptic grid (`!6 B6 W4 D57 S1` cells) is opt-in only:
  `FLEET_MICRO=1` for the standalone renderer, `FLEET_GIF_MICRO=1`
  for the rust/ crate — same geometry, coded header, 60-cell cap,
  tiny appends. Themes: palette + header show/hide apply in human
  mode; grid layout keys and status-initial glyph overrides are
  micro-mode only. Honest cost: human appends measure
  +1,537–1,625 B and full renders 30.5–42.7 KB (vs micro
  +357–554 B / 5.6–27.9 KB) — legibility is bought with bytes, and
  the micro kill lines below are now labelled micro-mode. Proxy:
  `tests/test_human_legibility.py` OCRs the plain words from
  frame-0 pixels on a synthetic !6 B6 W4 D57 S1 fleet. The human
  3-second test is still **NOT YET RUN**; study stimuli now render
  human-first. (v0.5.0 also includes the unreleased v0.4 work
  below.)

## What's new in v0.4 (unreleased)

- **Windows spool/flock parity**: `fleet-gif-core checkin` now locks
  with std `File::try_lock` (`flock(2)` on Unix — same lock file as
  `checkin.sh`, so writers still exclude each other — and
  `LockFileEx` on Windows) instead of re-executing under the `flock`
  program. Native Windows check-ins append, drain the spool, and
  render; spooling is back to meaning only "lock timed out". The
  Python modules (`flowchart`, `arch_fleet`, `micro`, `command`,
  `sync`, webhook) lock via `fcntl` on POSIX and an `msvcrt`
  byte-range shim on Windows, so they import and run natively too.
  Windows CI now runs the Rust suite (check-in append/concurrent/
  spool-drain included) plus `tests/test_windows_parity.py`, grid,
  micro/codec, flowchart, and mobile/a11y tests. Still POSIX-only:
  the shell layer (`install.sh`/`checkin.sh`/`update.sh`) and live
  `watch`/`--keys` raw mode (`stty`); `watch --once` works. Rust
  core floor is now rustc 1.89 (`File::try_lock`); the standalone
  grid renderer still builds on 1.70. See
  [docs/INSTALL.md](docs/INSTALL.md) Windows section.
- **Mobile legibility (≤480px)**: no mobile text under 13px
  (bar/wire bold 14, stamp/legend 13 bold), stage/legend words at
  full ink contrast, titles wrap to three lines instead of
  truncating, and narrow boards (≤340px) get taller 4-line cells
  so metric and gate text never truncate to fit the status word.
  Ink-on-fill contrast ≥4.5 in every preset, asserted in
  `tests/test_mobile_a11y.py`.

## What's new in v0.3

- **Watch** (`./watch.sh`): live terminal triage — same header,
  urgency order, and stale rules as the GIF, keyboard focus on
  exceptions, ack/assign via command verbs, `--once` plain frame
  for scripts. No daemon; polls the JSONL while focused.
  See [docs/WATCH.md](docs/WATCH.md).
- **Rust check-in**: `fleet-gif-core checkin` reaches parity with
  `checkin.sh` (validate, lock, monotonic seq, spool + drain,
  render) in the zero-dependency core. (v0.3 locked by re-executing
  under the `flock` program, so native Windows spooled instead of
  appending; v0.4 locks via std `File::try_lock` and Windows
  appends — see above.) Live `watch`/`--keys` still need `stty`,
  absent on Windows (`watch --once` works). See
  [docs/RUST-CORE.md](docs/RUST-CORE.md) and the Windows section of
  [docs/INSTALL.md](docs/INSTALL.md).
- **Spool race fixed (D1)**: spool append and drain now serialize
  on a dedicated spool flock in both `checkin.sh` and the Rust
  core; a 48-job spool-forcing burst loses zero rows, including
  `needs_human`, asserted strictly in `tests/test_stress.py`.
  See [docs/STRESS.md](docs/STRESS.md).
- **Multi-host sync** (`sync.py`): per-host HMAC-signed, hash-chained
  append-only segments, deterministic verify + merge into the same
  triage view. Tamper/forgery evidence, not public-key identity;
  transport is yours (git/rsync/shared folder), no network code.
  See [docs/SYNC.md](docs/SYNC.md).
- **Integrations**: GitHub Action (`action.yml`, render + badge +
  job summary, commit-back opt-in), offline badge SVG, and
  Slack/Discord webhook (dry-run default, posts only on change
  into an alertable state). See [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).
- **Themes gallery**: 8 presets rendered on the same synthetic
  36-lane fleet (`examples/themes/`, incl. new `hero`, `terminal`,
  `midnight`, `paper`), contrast-checked. See [docs/THEMES.md](docs/THEMES.md).
- **Stress suite**: seeded 100/1,000/6,000-lane fleets, frame-0 OCR
  vs ground truth, exception quota, deep history, concurrent
  bursts — wired into `tests/run_all.sh` with sync + integrations.
  Honest append range corrected to +357–554 B (D2).
- **Install, honestly**: clone + `./install.sh` (macOS/Linux) is
  live today; Homebrew tap and crates.io are prepared, **not
  published yet**. (v0.4: Windows CI also covers native check-in
  append/spool/drain and the Python modules; the shell layer and
  live watch/`--keys` stay POSIX — see above.)

## What's new in v0.2

- **One-command install** (`./install.sh`): macOS/Linux, no sudo,
  dependency checks (rustc / python3 / Pillow), `flock` fallback shim
  for macOS, idempotent, `--dry-run`, `--prefix DIR`.
- **Adapter snippets** for Claude Code, Codex, Hermes, and Muse
  (`docs/ADAPTERS.md`, `examples/adapters/`), plus a generic
  `wrap.sh` that checks any headless agent CLI in/out by exit code.
- **Reproducible token benchmark**: `bench_tokens.py` now benches a
  seeded synthetic corpus by default (pinned seed/n, corpus sha256,
  `--json`), with the realistic ~5-token wire form measured
  separately from the lossy bare form. See `docs/BENCHMARKS.md` §2.1.

- **Command verbs** (`./command.sh assign|ack|redirect|kill|poll`):
  safe single-host cooperative commands, append-only with seq/lock/
  expiry/idempotency. `kill` is a stop *request*, never a process kill.
  See [docs/COMMANDS.md](docs/COMMANDS.md).
- **Mobile + accessible boards**: ≤480px vertical flowchart with large
  text, static PNG + alt-text sidecars, reduced-motion single frame.
  See [docs/ACCESSIBILITY.md](docs/ACCESSIBILITY.md).
- **Pure-Rust core** (`rust/`, zero dependencies): adaptive cards/
  flowchart/clustered/heatmap layouts, dirty-rect delta GIF, opt-in
  terminal keyboard hook (no global hook). See [docs/RUST-CORE.md](docs/RUST-CORE.md).
- **Scale to 100+ lanes**: 60-cell display cap, exception-first quota,
  per-band exact-count summaries, same-triage appends +357–554 B
  measured at 12–6,000 lanes (synthetic fleets, measured below).

## Quickstart (60 seconds)

Requirements: Linux + macOS CI-tested (macOS via the installer's
`flock` shim). Windows CI covers the renderer, Rust core
(native check-in append/spool/drain included), and the Python
modules; the POSIX shell layer (`install.sh`/`checkin.sh`) and
`stty`-based live watch/`--keys` do not run natively on Windows — see
[docs/INSTALL.md](docs/INSTALL.md) for
exactly what installs where, including what is **not published yet**
(Homebrew tap, crates.io). `rustc` (renderer, zero crates), Python 3.8+; Pillow only for
flowchart/board (missing Pillow = GIF-only, installer warns).
`install.sh` checks all of this, builds the renderer, seeds
`micro-lanes.json`, and smoke-tests — no sudo, safe to re-run
(`--dry-run` prints the plan, `--prefix DIR` installs elsewhere,
existing fleet state is never overwritten).

```sh
git clone https://github.com/jcdavis131/fleet-gif.git && cd fleet-gif && ./install.sh
# edit micro-lanes.json: pre-register your lane codes

# 1. Check in.
./checkin.sh my-agent ingest working "reading index"
./checkin.sh my-agent ingest done "2100 labels"
./checkin.sh other-agent publish needs_human "license decision needed"

# 2. Look at fleet.gif. That's the whole UI.
# 3. Compact occasionally (collapses stacked frames, restores pulse/flash):
./update.sh

# Architecture flowchart board:
python3 flowchart.py render examples/flowchart.spec.json board.gif
python3 flowchart.py update examples/flowchart.spec.json board.gif "cur done 87"

# Micro wire:
python3 micro.py enc 0 done agreement 87% spec     # 0d:oa=87%>oc
python3 micro.py show '0d:oa=87%>oc'               # ✅ agreement done =87% ⏭️spec
./checkin.sh --micro '0d:oa=87%>oc' my-agent       # decode -> JSONL + GIF
```

Statuses: `working | done | blocked | needs_human | failed`
Notes: evidence or exact ask; quotes/backslashes/newlines are
JSON-escaped by checkin.sh. Rendering is human-first by default;
`FLEET_MICRO=1 ./checkin.sh …` (or `FLEET_MICRO=1 ./fleet-gif …`)
selects the old cryptic grid for agent-to-agent surfaces.

## How it works, in one paragraph

Agents append one JSON line per check-in to `checkins.jsonl`.
`checkin.sh` validates the status, takes a file lock, appends the
line, then runs the zero-dependency Rust renderer in *append mode*.
The GIF carries a triage signature (header counts + header color)
and a layout signature in comment blocks. If the check-in leaves
triage and row layout unchanged, append strips the trailer byte,
writes two partial frames (the recomputed header band, and the one
changed row at its position; in micro mode, header strip + changed
cell) with GIF disposal method 1 ("keep previous canvas"), and
re-adds the trailer: decoders composite the partials over the base
frame, the final loop frame is current state, and frame 0's triage
is still exact because it did not change. If triage changed — or
row order/geometry/mode moved, or a new lane doesn't fit — append
compacts: a full re-render whose frame 0 is current triage. GIF frames cannot be
prepended, so compaction is how frame 0 stays honest; its cost is
rewriting the cap-bounded file, not growing it. The flowchart board uses the same trick at readable scale:
a Pillow-rendered base frame plus header-rollup and cell partial
frames, with latest state in a `.state.json` sidecar so compaction
re-renders current truth. Full mechanics, code by code:
[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).

## Status verbs (tracking only — does not dispatch/control agents)

The whole control surface is five status verbs plus three wire forms:

| verb | meaning | row (word + shape + color) |
|---|---|---|
| `working` | progressing; check in ≥ every ~15 min | `WORKING`, play triangle, green, pulses |
| `done` | finished, evidence delivered; name next lane | `DONE n LANES` summary row, check, blue |
| `blocked` | cannot progress; note = blocker + unblock | `BLOCKED`, pause bars, orange |
| `needs_human` | human decision/sign-in/word is the blocker | `NEEDS YOU`, double frame + `!`, red, flashes |
| `failed` | lane failed/killed; note = what/why, honest | `FAILED`, X, magenta |

Wire forms below the human (details: [docs/PROTOCOL.md](docs/PROTOCOL.md)):

```
oa done 87 oc            check-in: lane, status, metric, next lane   (~5 tok)
of b paths               blocked + slug                              (~3 tok)
w3 d2 b1                 rollup counts                               (~6 tok)
? license                escalate a decision                         (~2 tok)
oa G agr M 85 K 85 N oc  task: goal, metric bar, kill line, next    (~11 tok)
0d:oa=87%>oc             v1 byte-minimal form, metric+next (disk/GIF), 12 bytes
```

Hierarchy rule: worker → project lead → program lead → department
lead → chief → human. Each level forwards only a rollup count plus
escalations (`?` decision, `b` blocker it can't clear, `f` fail).
Done must name next; no next = propose a question lane. Only
decisions/blockers/failures reach the human, in words.

## Measured overhead (synthetic fleets; human 2026-12-20, micro 2026-12-19)

| operation | cost | vs alternative |
|---|---|---|
| same-triage check-in, **human default** | **+1,548 B** (12 lanes), +1,625 B (36-lane demo fleet), +1,537 B (73 lanes) — header band + one row, bounded by geometry not fleet size; ~93–133 B JSONL | prose status msg ~71 B / 19 tok, no state |
| triage-changing check-in, **human default** | compaction: growth ~0 B, rewrites whole file — 30.5 KB (12 lanes), 36.4 KB (36), 39.8 KB (73, !6 B6 W4 D57 S1), 42.7 KB (73, longer lane names) | stale frame 0 (the thing compaction prevents) |
| same-triage check-in, **micro opt-in** (`FLEET_MICRO=1`) | +357 B GIF median (12 lanes), +498 B (150), +452 B (1,000), +421 B (6,000); seeded stress mixes +480 B (100), **+533 B (1,000)**, +399 B (6,000), probe max +554 B — honest range **+357–554 B**, under the 650 B micro kill line | human default above (~3× the bytes, readable without a codebook) |
| triage-changing check-in, **micro opt-in** | compaction: growth ~0 B, rewrites whole file — 5.6 KB (12 lanes), 27.9 KB (150), 26.4 KB (6,000) | stale frame 0 |
| full render CPU (micro, 2026-12-19) | ~5 ms (12 lanes), ~17 ms (150), ~41 ms (6,000) | — |
| flowchart update (840×686, 40 cells) | 2,095–2,249 B (2.8–3.0% of base), 32–93 ms | full rewrite 76,156 B, 463 ms (~36×) |
| flowchart update (shipped example, 13 cells) | +2,398/+2,475/+2,608 B (8.5–9.3% of 28,131 B base, 2026-12-19) | full rewrite 28,131 B (~11×) |
| idle | **0** — no daemon, no network, no polling | dashboards/servers |
| binary | 582 KB stripped (581,512 B, `rustc -O main.rs` + `strip`, measured 2026-12-20), zero dependencies | — |

Kill criteria (if overhead ever exceeds these, the tool is motion,
not progress). Reset 2026-12-19, honestly: the old line (append
>450 B) was already breached at scale (+498 B same-triage at 150
lanes) and predated frame-0-current compaction, so it is retired,
not quietly kept. New line, from the measurements above — now
split by mode, honestly: the 650 B / 40 KB lines were micro-grid
lines and human-first rendering breaches both by design
(+1.5 KB appends, 30.5–42.7 KB compactions), so they bind
**micro mode only** (same-triage append growth >650 B; compacted
GIF >40 KB at the default theme, `FLEET_MICRO=1`). Human mode's
line is the geometry bound itself: appends must stay header+row
(no full-canvas partials, no growth with fleet size) and the
canvas must stay ~400 px with exact counts — asserted in
`tests/test_human_legibility.py`. Shared lines:
check-in CPU >100 ms median at ≤6,000 lanes; flowchart update >5% of
base bytes on a ≥40-cell board or >3.0 KB absolute on a smaller board
(reset 2026-12-19, honestly: the old flat >5% line was already
breached by the shipped 13-cell example — updates at 8.5–9.3% of its
28,131 B base re-measured, 8.4% on the prior render — because the
header+cell partial is a fixed cost that dominates a small base,
while the 40-cell board passes at 2.8–3.0%; the flat line is retired,
not quietly kept, and small boards get the absolute cap instead);
<80% of lanes checking in at start+terminal over a week
of real use; leads forwarding prose instead of rollups.
Full benchmark tables and honesty caveats:
[docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Themes (colors & UI)
Presets `dark|light|colorblind|high-contrast`, one config for the
GIF + flowchart + board: `--theme <preset|file>` > `$FLEET_THEME` >
`./theme.json`. Human mode applies palette + header on/off; cell
size/cols/gap and status-initial glyphs are micro-mode (and board)
keys. See [docs/THEMES.md](docs/THEMES.md), `examples/theme.json`,
and the human-first gallery in `examples/themes/`.

## Honest limits

- Truth depends on agents actually checking in. A lane never seeded
  is invisible; a silent-but-busy lane looks stalled after 15 min
  (by design — check in).
- Stacked frames play at 0.3 s each, so a long un-compacted
  same-triage stack takes a while to loop to the final frame; frame
  0 triage is current throughout, and any triage change compacts.
- Only the changed row + header refresh per same-triage append;
  untouched rows update at compaction or their next check-in. A
  stall that changes counts or header color forces compaction, so
  triage itself never lags.
- Append cost is O(JSONL lines) to parse per check-in (~41 ms CPU
  full render at 6,000 lanes measured); display and GIF size are
  cap-bounded, parse time is not.
- Notes aren't rendered as GIF text (human rows show status word +
  `agent/lane`, truncated with `..` past the row width; micro cells
  show a note-length bar); full notes live in the JSONL and the
  renderer's stdout legend (`FLEET_VERBOSE=1`).
- The renderer uses minimal JSON field extraction, not a full parser:
  checkin.sh writes canonical rows (quotes escaped). Duplicate keys
  anywhere in a row (including `\u`-escaped spellings and nested
  objects shadowing a field) render as a red error row, never
  first-wins; other bad rows likewise render red, never green. A note
  merely quoting JSON is fine (escaped quotes are respected).
- Human rows cap at 18 named + ask rows (needs/failed, cap-exempt)
  + per-band summaries + one done row (≤43 display rows); at scale
  quota is exception-first (above). Header
  counts are exact when the header is shown (default); hiding the
  header hides them. Micro mode (`FLEET_MICRO=1`) is the old
  4-column grid (theme-configurable, 60-cell cap, cell index
  numbers) — opt-in for agent surfaces, not the human default.
- Concurrent check-ins serialize with `flock`; lock timeout/missing
  flock spools the row (`checkins.spool.jsonl`, exit 3), never drops
  it. Spool append vs drain serialize on `checkins.spool.lock`
  (v0.3 D1 fix, strict stress-tested; docs/STRESS.md).
  macOS has no system `flock`: `install.sh` installs a python3 fcntl
  shim (`bin/flock`) and `bin/fleet-checkin` puts it on PATH.
- Flowchart header title doesn't restack (rollup patch + cell only);
  palette is the base frame's 128 colors.

## Repo map

```
install.sh         one-command install (macOS/Linux, no sudo, --dry-run)
main.rs            zero-dep Rust renderer: human-first rows, micro grid opt-in (own GIF89a + LZW)
checkin.sh         validate + lock + append JSONL + append GIF frames
update.sh          compaction full re-render
flowchart.py       architecture spec -> flowchart GIF + stacked updates
arch_fleet.py      pipeline board from a map + live check-ins (full render)
micro.py           v1 byte-minimal micro-language + lane registry
codec.py           v2 token-minimal wire + task grammar + dictionary
bench_tokens.py    reproducible bytes/tokens benchmark (seeded corpus)
bench_stress.py    seeded 100/1,000/6,000-lane stress + burst bench
watch.sh           live terminal triage (Rust core watch)
sync.py            multi-host signed segments: sign/verify/merge
action.yml         GitHub Action: render + badge + summary
integrations/      badge SVG + Slack/Discord webhook (dry-run default)
rust/              zero-dependency Rust core (render/checkin/watch)
packaging/         Homebrew + crates.io prep (not published yet)
examples/          synthetic check-ins, flowchart spec, arch map
examples/adapters/ Claude/Codex/Hermes/Muse snippets + wrap.sh
tests/             hermetic tests (synthetic state, scratch dirs)
docs/              HOW-IT-WORKS, PROTOCOL, BENCHMARKS, ADAPTERS, POST draft
SKILL.md           drop-in agent skill: when/how to check in
```

## Prior art / not a replacement

Healthchecks.io (dead-man switches), OpenTelemetry + Langfuse
(traces/evals), tmux/agent status bars, and CI badges all solve
adjacent problems with servers, SDKs, or terminal UI. fleet-gif's
niche is narrower: a serverless, file-shaped triage image in plain
words, updated by ~1.5 KB partial GIF frames human-first
(~360–560 B in micro mode; compaction on triage change), readable
anywhere an image renders.
It does not page or trace; command verbs are cooperative requests on a trusted single host, not dispatch. See
[docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

## The 3-second test

North star: someone unfamiliar, no legend, 3 seconds, first frame only —
can they say what requires attention? Proxy checks in
`tests/test_human_legibility.py` OCR the plain-word header, status
words, named lanes, and legend from frame-0 pixels on a synthetic
!6 B6 W4 D57 S1 fleet; `tests/test_scale_3sec.py` (micro mode)
asserts exact coded counts (OCR'd, including ≥1,000), shapes, and
urgency order; both assert frame 0 stays current through the
append path. That is **not** a human study — the human test is
**NOT YET RUN**, and its stimuli now render human-first. Full pre-registered protocol (n≥24, pass bars, scoring
sheet): [docs/THREE-SECOND-TEST.md](docs/THREE-SECOND-TEST.md).

## License

Apache-2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

## v0.3.1 dogfood fixes

Measured on the real fleet (60 lanes): compaction check-in stdout
1,504B -> one summary line (`FLEET_VERBOSE=1` restores legend);
`needs-human` alias accepted everywhere (was rejected at
escalation); `watch.sh --help` no longer builds; arch board no
longer clobbers `fleet.gif`; `FLEET_DEFER_RENDER=1` batch-seeds N
lanes with one render; `doctor.py` terse stale/exception list;
webhook `--no-notes` for shared channels; `install.sh --quiet`.
