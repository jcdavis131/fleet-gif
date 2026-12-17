# fleet-gif

**Your whole agent fleet in one tiny animated GIF. No server, no daemon,
no account, no network. Silence renders as a stall, never as progress.**

![fleet grid demo](assets/demo.gif)

![architecture flowchart demo](assets/flowchart.gif)

> Demo GIFs above are synthetic examples (`examples/`), labelled as such.
> Real fleets generate their own from real check-ins.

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
  completions never bury problems. A check-in that moves a lane between
  bands compacts (full re-sort); same-band updates stay micro-append.
- **Blocked ≠ needs-human, by shape not just color.** Needs-human =
  double frame + `!` (waiting on *you*); blocked = pause bars + hatch
  (waiting on someone else); failed = X; stale = dotted frame + `S`.
  Glyphs are distinct per status in every theme.
- **First frame counts.** Frame 0 (held longest) is the whole story —
  header counts + urgency-sorted cells, steady, no pulse/flash inversion —
  so a static thumbnail or animation-off view still triages. Animation
  only reinforces.
- **Scale.** Past 24 lanes, done collapses to one `D<n>` summary cell;
  needs/failed/blocked/stale are never collapsed. Past 60 display cells,
  excess fresh working collapses too.
- **Stall detection is free.** A `working` lane silent >15 min turns
  yellow `S`, >60 min magenta `S`. No heartbeat daemon — the age of
  the last check-in *is* the signal.
- **Append-only JSONL is the single source of truth.** The GIF is a
  view, always regenerable. Latest line per agent+lane wins; correct
  mistakes by appending, never by editing history.
- **Updates are micro-frames.** Each check-in appends only two small
  GIF sub-rectangles (header strip + changed cell, disposal=keep)
  before the trailer: **~360 bytes, no full redraw** (triage header
  counts cost ~150 B over the old tick strip; measured below). The GIF
  plays back as the fleet evolving. A periodic compaction re-render
  collapses the stack back to a clean 4-frame loop.
- **Architecture flowchart board.** Describe any system as JSON
  (stages → cells, plus a sessions row for main/side chats), get a
  readable flowchart base frame, then stack ~2 KB partial-frame
  updates onto its cells from ~5-token wire messages (`cur done 87`).
- **Token-minimal agent wire.** Below the human, agents talk in
  measured micro-messages: `oa done 87 oc` instead of a paragraph.
  On a real 101-check-in corpus (cl100k proxy tokenizer) that was
  **~5 tokens/msg realistic** (lane+status+metric+next) vs 40.6 JSON /
  19.1 English on a 101-check-in corpus — roughly **8× / 4×**. A bare
  2.1-token form exists but drops fields (lossy); do not headline it.
  Bytes and methodology:
  [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Quickstart (60 seconds)

Requirements: Linux tested (2026-12-17); macOS/Windows **untested**.
`rustc` (grid, zero crates), Python 3 + Pillow (flowchart/board),
util-linux `flock` for check-in locking (without it rows spool, exit 3).

```sh
git clone https://github.com/jcdavis131/fleet-gif.git && cd fleet-gif
cp examples/micro-lanes.json micro-lanes.json  # pre-register your lanes; edit codes

# 1. Check in. First call builds the renderer (~seconds, once).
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
line, then runs the zero-dependency Rust renderer in *append mode*:
it reads the existing GIF, strips the trailer byte, writes two
partial frames (the recomputed header, and the one changed cell at
its grid position) with GIF disposal method 1 ("keep previous
canvas"), and re-adds the trailer. Decoders composite the partials
over the base frame, so the final loop frame is always current
state and earlier frames are history. If a new lane doesn't fit the
canvas, append falls back to a full render (compaction) that grows
the grid. The flowchart board uses the same trick at readable scale:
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
0d:oa=87%>oc             v1 byte-minimal form (disk/GIF), 12 bytes
```

Hierarchy rule: worker → project lead → program lead → department
lead → chief → human. Each level forwards only a rollup count plus
escalations (`?` decision, `b` blocker it can't clear, `f` fail).
Done must name next; no next = propose a question lane. Only
decisions/blockers/failures reach the human, in words.

## Measured overhead (2026-12-17, this repo's code)

| operation | cost | vs alternative |
|---|---|---|
| check-in end-to-end (`checkin.sh`) | +~360 B GIF, ~93–133 B JSONL | prose status msg ~71 B / 19 tok, no state |
| grid append frame pair | ~356–380 B (triage header + cell) | full rewrite ~7.6 KB (12 lanes) |
| flowchart update (840×686, 40 cells) | 2,095–2,249 B, 32–93 ms | full rewrite 76,156 B, 463 ms (~36×) |
| idle | **0** — no daemon, no network, no polling | dashboards/servers |
| binary | 393 KB stripped, zero dependencies | — |

Kill criteria (if overhead ever exceeds these, the tool is motion,
not progress): append >450 B or >50 ms median; flowchart update
>5% of base bytes; <80% of lanes checking in at start+terminal over
a week of real use; leads forwarding prose instead of rollups.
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
- Stacked frames play at 0.3 s each, so a long un-compacted stack
  takes a while to loop to current state. Compact periodically.
- Only the changed cell + header refresh per append; untouched
  cells' stall colors update at compaction or their next check-in.
- Notes aren't rendered as GIF text (grid cells show a note-length
  bar); full notes live in the JSONL and the renderer's stdout legend.
- Grid renderer uses minimal JSON field extraction, not a full parser:
  checkin.sh writes canonical rows (quotes escaped); hand-written JSONL
  with reordered/duplicate keys can confuse the extractor — bad rows
  render red, never green.
- 4-column grid by default (theme-configurable); done/working collapse
  at scale (above), exceptions always individual.
  Cell numbers are drawn for up to 999 lanes.
- Concurrent check-ins serialize with `flock`; lock timeout/missing
  flock spools the row (`checkins.spool.jsonl`, exit 3), never drops it.
- Flowchart header title doesn't restack (rollup patch + cell only);
  palette is the base frame's 128 colors.

## Repo map

```
main.rs            zero-dep Rust grid renderer (own GIF89a + LZW encoder)
checkin.sh         validate + lock + append JSONL + append GIF frames
update.sh          compaction full re-render
flowchart.py       architecture spec -> flowchart GIF + stacked updates
arch_fleet.py      pipeline board from a map + live check-ins (full render)
micro.py           v1 byte-minimal micro-language + lane registry
codec.py           v2 token-minimal wire + task grammar + dictionary
bench_tokens.py    bytes/tokens benchmark (proxy tokenizer, labelled)
examples/          synthetic check-ins, flowchart spec, arch map
tests/             hermetic tests (synthetic state, scratch dirs)
docs/              HOW-IT-WORKS, PROTOCOL, BENCHMARKS, ADAPTERS, POST draft
SKILL.md           drop-in agent skill: when/how to check in
```

## Prior art / not a replacement

Healthchecks.io (dead-man switches), OpenTelemetry + Langfuse
(traces/evals), tmux/agent status bars, and CI badges all solve
adjacent problems with servers, SDKs, or terminal UI. fleet-gif's
niche is narrower: a serverless, file-shaped triage image updated by
~360-byte partial GIF frames, readable anywhere an image renders.
It does not page, trace, dispatch, or command agents. See
[docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

## The 3-second test

North star: someone unfamiliar, no legend, 3 seconds, first frame only —
can they say what requires attention? Proxy checks in `tests/test_grid.py`
assert frame 0 carries the red header, counts, and the top exception cell;
that is **not** a human study. To run the real test: show `assets/demo.gif`
paused on frame 0 (or a thumbnail) to a fresh viewer for 3 s and ask
"who needs you, what's blocked, what's still moving?" Pass = all three
counts right. Report failures as bugs.

## License

Apache-2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
