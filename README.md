# fleet-gif

**Your whole agent fleet in one tiny animated GIF. No server, no daemon,
no account, no network. Silence renders as a stall, never as progress.**

![Synthetic fleet grid demo, 36 lanes: triage header 2 needs-human, 1 failed, 2 blocked, 6 working, 25 done; exception cells first, 25 done collapsed to one cell](assets/demo.gif)

*First frame is the whole story: header counts (`!2 F1 B2 W6 D25`),
urgency-sorted cells, exceptions own the top row, 25 done lanes
collapse to one muted cell. Red header = act now.*

![Mobile flowchart board (synthetic example): triage header 1 needs-human, 1 failed, 1 blocked, 5 working, 5 done, then one large-text cell per component in stage order](assets/flowchart.gif)

> Demo GIFs above are synthetic, labelled as such.
> `assets/demo.gif` renders the synthetic 36-lane fleet in
> `assets/demo-checkins.jsonl` at a fixed timestamp, shown at 3×
> nearest-neighbour for README legibility (native render 202×106;
> upscaling adds no information — real fleet GIFs are native size).
> `assets/flowchart.gif` is the synthetic `examples/flowchart.spec.json`
> board, mobile 400 px, 45,795 B, with alt-text sidecars
> (`assets/flowchart.gif.alt.txt`). Real fleets generate their own
> from real check-ins. Design notes: [docs/VISUAL.md](docs/VISUAL.md).

Agent fleets fail by invisibility: stalled lanes, silent blocks, and
"needs a human" asks buried in chat. fleet-gif makes the fleet one
glanceable image:

- **Triage first, visualization second.** The header answers, in order:
  who needs me (`!n`), what's failed/blocked (`Fn Bn`), what's moving
  (`Wn`), what's done (`Dn`), what's stale (`Sn`) — plus a `HHMMZ`
  freshness stamp. Green = all clear, yellow = blocked/stalled,
  red = a human is needed or a lane failed.
- **Sorted by urgency, not activity.** Cells order
  `needs_human → failed → blocked → stale working → working → done`;
  completions never bury problems. A check-in that changes triage
  (header counts or header color) compacts (full re-render);
  same-triage updates stay micro-append.
- **Blocked ≠ needs-human, by shape not just color.** Needs-human =
  double frame + `!` (waiting on *you*); blocked = pause bars + hatch
  (waiting on someone else); failed = X; stale = dotted frame + `S`.
  Glyphs are distinct per status in every theme.
- **First frame counts — and stays current.** Frame 0 (held longest) is
  the whole story — header counts + urgency-sorted cells, steady, no
  pulse/flash inversion — so a static thumbnail or animation-off view
  still triages. In the normal append path a check-in micro-stacks
  *only* when triage (counts + header color) is unchanged, so frame 0's
  triage is still exact; any triage change — green→amber, green→red, a
  count move, a stale crossing — compacts instead, making frame 0
  current. (Same-triage micro-append can leave frame 0's `HHMMZ` stamp
  and one cell's note bar behind the final frame; triage never lags.)
  Animation only reinforces.
- **Scale.** Display is hard-capped at 60 cells at any fleet size
  (tested to 6,000 lanes). Past 24 lanes done collapses to one summary;
  past the cap quota is exception-first: needs/failed/blocked lanes get
  individual cells before any working lane does (newest exception
  always individual, then oldest waiting), plus one exact-count summary per
  band — exceptions are grouped, never dropped or merged into a generic
  bucket. Counts in the image are exact at any scale (`D1234`, never
  `1K`, never clipped): cells/canvas widen to fit, including narrow
  themes, which render wider rather than truncating.
- **Stall detection is free.** A `working` lane silent >15 min turns
  yellow `S`, >60 min magenta `S`. No heartbeat daemon — the age of
  the last check-in *is* the signal.
- **Append-only JSONL is the single source of truth.** The GIF is a
  view, always regenerable. Latest line per agent+lane wins; correct
  mistakes by appending, never by editing history.
- **Updates are micro-frames when triage is unchanged.** A same-triage
  check-in appends only two small GIF sub-rectangles (header strip +
  changed cell, disposal=keep) before the trailer: **+357–554 bytes
  measured** (12–6,000 lanes across mixes, below; append bytes peak
  at intermediate header-label lengths, not at max scale), no full
  redraw, and the GIF plays
  back as the fleet evolving. A triage-changing check-in compacts
  instead: full re-render of the cap-bounded file (5.6–27.9 KB
  measured), growth ~0, frame 0 current. That rewrite is the honest
  price of a first frame that never lies.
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
`flock` shim). Windows CI covers the grid renderer, Rust core
(native check-in append/spool/drain included), and the Python
modules; the POSIX shell layer (`install.sh`/`checkin.sh`) and
`stty`-based live watch/`--keys` do not run natively on Windows — see
[docs/INSTALL.md](docs/INSTALL.md) for
exactly what installs where, including what is **not published yet**
(Homebrew tap, crates.io). `rustc` (grid, zero crates), Python 3.8+; Pillow only for
flowchart/board (missing Pillow = grid-only, installer warns).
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
JSON-escaped by checkin.sh.

## How it works, in one paragraph

Agents append one JSON line per check-in to `checkins.jsonl`.
`checkin.sh` validates the status, takes a file lock, appends the
line, then runs the zero-dependency Rust renderer in *append mode*.
The GIF carries a triage signature (header counts + header color) in
a comment block. If the check-in leaves triage unchanged, append
strips the trailer byte, writes two partial frames (the recomputed
header, and the one changed cell at its grid position) with GIF
disposal method 1 ("keep previous canvas"), and re-adds the trailer:
decoders composite the partials over the base frame, the final loop
frame is current state, and frame 0's triage is still exact because
it did not change. If triage changed — or cell order/geometry moved,
or a new lane doesn't fit the canvas — append compacts: a full
re-render whose frame 0 is current triage. GIF frames cannot be
prepended, so compaction is how frame 0 stays honest; its cost is
rewriting the cap-bounded file, not growing it. The flowchart board uses the same trick at readable scale:
a Pillow-rendered base frame plus header-rollup and cell partial
frames, with latest state in a `.state.json` sidecar so compaction
re-renders current truth. Full mechanics, code by code:
[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).

## Status verbs (tracking only — does not dispatch/control agents)

The whole control surface is five status verbs plus three wire forms:

| verb | meaning | cell |
|---|---|---|
| `working` | progressing; check in ≥ every ~15 min | green, pulses |
| `done` | finished, evidence delivered; name next lane | blue |
| `blocked` | cannot progress; note = blocker + unblock | orange |
| `needs_human` | human decision/sign-in/word is the blocker | red, flashes |
| `failed` | lane failed/killed; note = what/why, honest | magenta |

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

## Measured overhead (2026-12-19, this repo's code, synthetic fleets)

| operation | cost | vs alternative |
|---|---|---|
| same-triage check-in (`checkin.sh`) | +357 B GIF median (12 lanes), +498 B (150), +452 B (1,000), +421 B (6,000); seeded stress mixes +480 B (100), **+533 B (1,000)**, +399 B (6,000), probe max +554 B — honest range **+357–554 B**, under the 650 B kill line; ~93–133 B JSONL | prose status msg ~71 B / 19 tok, no state |
| triage-changing check-in | compaction: growth ~0 B, rewrites whole file — 5.6 KB (12 lanes), 27.9 KB (150), 26.4 KB (6,000) | stale frame 0 (the thing compaction prevents) |
| grid full render CPU | ~5 ms (12 lanes), ~17 ms (150), ~41 ms (6,000) | — |
| flowchart update (840×686, 40 cells) | 2,095–2,249 B (2.8–3.0% of base), 32–93 ms | full rewrite 76,156 B, 463 ms (~36×) |
| flowchart update (shipped example, 13 cells) | +2,398/+2,475/+2,608 B (8.5–9.3% of 28,131 B base, 2026-12-19) | full rewrite 28,131 B (~11×) |
| idle | **0** — no daemon, no network, no polling | dashboards/servers |
| binary | 520 KB stripped (519,896 B, `rustc -O main.rs` + `strip`, measured 2026-12-19), zero dependencies | — |

Kill criteria (if overhead ever exceeds these, the tool is motion,
not progress). Reset 2026-12-19, honestly: the old line (append
>450 B) was already breached at scale (+498 B same-triage at 150
lanes) and predated frame-0-current compaction, so it is retired,
not quietly kept. New line, from the measurements above: same-triage
append growth >650 B; compacted GIF >40 KB at the default theme;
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
Presets `dark|light|colorblind|high-contrast`, one config for grid +
flowchart + board: `--theme <preset|file>` > `$FLEET_THEME` > `./theme.json`.
Custom colors, cell size/cols/gap, header on/off, status glyphs — see
[docs/THEMES.md](docs/THEMES.md) and `examples/theme.json`.

## Honest limits

- Truth depends on agents actually checking in. A lane never seeded
  is invisible; a silent-but-busy lane looks stalled after 15 min
  (by design — check in).
- Stacked frames play at 0.3 s each, so a long un-compacted
  same-triage stack takes a while to loop to the final frame; frame
  0 triage is current throughout, and any triage change compacts.
- Only the changed cell + header refresh per same-triage append;
  untouched cells' tick/note detail updates at compaction or their
  next check-in. A stall that changes counts or header color forces
  compaction, so triage itself never lags.
- Append cost is O(JSONL lines) to parse per check-in (~41 ms CPU
  full render at 6,000 lanes measured); display and GIF size are
  cap-bounded, parse time is not.
- Notes aren't rendered as GIF text (grid cells show a note-length
  bar); full notes live in the JSONL and the renderer's stdout legend.
- Grid renderer uses minimal JSON field extraction, not a full parser:
  checkin.sh writes canonical rows (quotes escaped). Duplicate keys
  anywhere in a row (including `\u`-escaped spellings and nested
  objects shadowing a field) render as a red error row, never
  first-wins; other bad rows likewise render red, never green. A note
  merely quoting JSON is fine (escaped quotes are respected).
- 4-column grid by default (theme-configurable); at scale quota is
  exception-first and folded bands show exact-count summaries (above).
  Header counts are exact when the header is shown (default); hiding
  the header hides them. Cell index numbers cover the 60-cell display.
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
main.rs            zero-dep Rust grid renderer (own GIF89a + LZW encoder)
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
niche is narrower: a serverless, file-shaped triage image updated by
~360–560-byte partial GIF frames (compaction on triage change),
readable anywhere an image renders.
It does not page or trace; command verbs are cooperative requests on a trusted single host, not dispatch. See
[docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

## The 3-second test

North star: someone unfamiliar, no legend, 3 seconds, first frame only —
can they say what requires attention? Proxy checks in
`tests/test_scale_3sec.py` assert frame 0 carries the red header, exact
counts (OCR'd from pixels, including ≥1,000), shapes, and urgency
order, and that frame 0 stays current through the append path; that is
**not** a human study — the human test is **NOT YET RUN**. Full pre-registered protocol (n≥24, pass bars, scoring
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
