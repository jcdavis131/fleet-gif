# Post draft — v0.5.0 revision 2026-12-20 (human-first; needs re-approval before posting); repo https://github.com/jcdavis131/fleet-gif

## Title options

1. Your agent fleet in one GIF, in plain words: frame 0 never lies
2. Silence renders as a stall: fleet-gif
3. No server, no daemon: commanding + tracking a swarm with partial GIF frames

## Draft

Agent fleets fail by invisibility. Lanes stall, blocks sit silent,
and "needs a human" asks get buried in chat. Dashboards fix that by
adding a server, auth, and another format to feed.

So we built fleet-gif: the whole fleet as one animated GIF, in plain words.

![Synthetic fleet demo, 36 lanes, human-first: header reads 2 NEED YOU, 1 FAILED, 2 BLOCKED, 6 WORKING, 25 DONE; one named row per exception and working lane, 25 done collapsed to one DONE 25 LANES row](../assets/demo.gif)

- Triage first, in plain words: frame 0 is the whole story — header
  says "2 NEED YOU" with exact counts + freshness stamp, named rows
  urgency-sorted, exceptions first. Blocked ≠ needs-human by word +
  shape, not just color: double frame + `!` means waiting on you,
  pause bars mean waiting on someone else, X is failed, dotted
  frame is stale. No codebook.
- One named row per exception/working/stale lane (status word +
  agent/lane). Green working, blue done summary, orange blocked,
  red needs-human (flashes), magenta failed. At most 18 named rows
  at any fleet size: bands keep named exception rows plus
  exact-count summaries — grouped, never dropped. (The old cryptic
  micro grid is opt-in only, `FLEET_MICRO=1`, for agent surfaces.)
- Stall detection is free — a working lane silent >15 min reads
  STALE; a fleet silent >60 min turns the header red. No heartbeat
  daemon. Silence is signal.
- State is one append-only JSONL file. The GIF is just a view.
- A same-triage check-in appends two partial GIF frames (header
  band + changed row, disposal=keep) before the trailer:
  +1,537–1,625 bytes measured (12–73 lanes, bounded by geometry
  not fleet size; micro mode +357–554 B at 12–6,000 lanes), no
  full redraw, and frame 0's triage is still exact because it did
  not change. A triage-changing check-in (header counts or color
  move) compacts instead: full re-render of the cap-bounded file
  (30.5–42.7 KB human-first measured), growth ~0, frame 0 current. That rewrite is the
  honest price of a first frame that never lies. The loop replays
  the fleet evolving.
- Commands go the other way on the same shape: `assign` / `ack` /
  `redirect` / `kill` / `poll` over append-only JSONL with expiry
  and idempotency. `kill` is a cooperative stop request, never a
  process kill — a target that never polls renders stale, and that
  silence is the escalation.
- An architecture flowchart board stacks the same way: describe your
  system as JSON (stages, cells, even your main/side chats as a
  sessions row), then update cells from ~5-token wire messages.
  Mobile mode renders it phone-legible (≤480 px, large text), with
  static PNG + alt-text sidecars and a reduced-motion single frame.

![EXAMPLE PIPELINE architecture flowchart (synthetic), mobile board: triage header — 1 needs-human, 1 failed, 1 blocked, 5 working, 5 done, health alert; stages SOURCE, CURATE, PUBLISH, SESSIONS, one cell per component with metric and gate](../assets/flowchart.gif)

- Agents talk micro below the chief: `oa done 87 oc` instead of a
  paragraph. Measured on 101 real check-ins: ~5 tok/msg realistic
  (lane+status+metric+next) vs 40.6 for JSON and 19.1 for English
  (~8×/~4×) — different payloads, not compression of the same
  message; the note/agent/ts live in the JSONL. The benchmark is
  reproducible: seeded corpus, pinned hashes, `bench_tokens.py`.
  Done must name next; only decisions, blockers, and failures
  escalate to the human, in words.
- One-command install (`./install.sh`, no sudo), adapter snippets
  for Claude Code, Codex, Hermes, and Muse.

Zero dependencies for the renderer (single-file Rust, own
GIF89a + LZW encoder, 582 KB stripped — 581,512 B measured 2026-12-20). No daemon, no network, idle
cost exactly zero. Honest limits and kill criteria are in the repo:
if <80% of lanes check in, the tracker lies by omission and we park
it. And the human 3-second comprehension test is NOT YET RUN — the
protocol is pre-registered in the repo, the claim is not made until
people pass it. A tracker nobody feeds is dark flow.

https://github.com/jcdavis131/fleet-gif

## Short version (social)

Your whole agent fleet in one GIF, in plain words. "2 NEED YOU"
header, urgency-sorted named rows, silence renders as a stall.
Same-triage check-ins append ~1.5 KB partial GIF frames (triage
changes compact instead, growth ~0, frame 0 stays current; micro
grid opt-in for agents); agents coordinate in ~5-token wire
messages and cooperative command verbs instead of prose. Mobile +
alt-text boards, no server, no daemon, zero idle drain. Human
3-second test: not yet run, protocol in repo.
https://github.com/jcdavis131/fleet-gif

## Claims audit (every number above, sourced)

- Human append +1,537–1,625 B (12–73 lanes, 2026-12-20) and
  compaction rewrites 30.5–42.7 KB: README "Measured overhead"
  table. Micro append +357 B median / +357–554 B across
  12–6,000-lane mixes: docs/BENCHMARKS.md §1 (micro mode only —
  never quote micro bytes as the human default). Never claim every check-in appends —
  triage-changing check-ins compact. No wall-time claim in this
  draft: the
  6.6 ms figure is dated 2026-12-17 and predates the python-append
  design (BENCHMARKS §1) — do not quote it as current.
- ~5 realistic vs 40.6 vs 19.1 tok: §2, n=101, cl100k proxy, with
  the equivalence caveat (different fields per form). Bare 2.1 is
  lossy, not headline. Reproducible seeded bench: §2.1.
- 582 KB stripped: 581,512 B, `rustc -O main.rs` + `strip`,
  measured 2026-12-20.
- 18-named-row cap / plain-word frame 0: `tests/test_human_legibility.py`;
  micro 60-cell cap / 6,000 lanes: `tests/test_scale_3sec.py`
  (synthetic fleets, machine proxy — not a human study).
- 15/60 min stall, colors, shapes, partial frames: docs/HOW-IT-WORKS.md.
- Command verbs: docs/COMMANDS.md (cooperative, single host,
  self-asserted identity — say so if asked).
- Mobile/alt/reduced-motion: docs/ACCESSIBILITY.md.
- 3-second test NOT YET RUN: docs/THREE-SECOND-TEST.md. Never
  present the proxy tests as human comprehension evidence.
- Demo GIFs in repo are synthetic examples, labelled — say so if
  asked; do not present them as a real fleet capture.
