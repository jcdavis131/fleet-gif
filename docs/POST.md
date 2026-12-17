# Post draft — approved Dec 17, 2026; repo https://github.com/jcdavis131/fleet-gif

## Title options

1. Your agent fleet in one 200-byte GIF
2. Silence renders as a stall: fleet-gif
3. No server, no daemon: tracking a swarm with partial GIF frames

## Draft

Agent fleets fail by invisibility. Lanes stall, blocks sit silent,
and "needs a human" asks get buried in chat. Dashboards fix that by
adding a server, auth, and another format to feed.

So we built fleet-gif: the whole fleet as one tiny animated GIF.

- One cell per agent+lane. Green working, blue done, orange blocked,
  red needs-human (flashes), magenta failed.
- The header is triage: green all clear, yellow stalled, red act now.
- Stall detection is free — a working lane silent >15 min turns
  yellow, >60 min magenta. No heartbeat daemon. Silence is signal.
- State is one append-only JSONL file. The GIF is just a view.
- Each check-in appends two partial GIF frames (header + changed
  cell, disposal=keep) before the trailer: ~200 bytes, ~7 ms, no
  full redraw. The loop replays the fleet evolving.
- An architecture flowchart board stacks the same way: describe your
  system as JSON (stages, cells, even your main/side chats as a
  sessions row), then update cells from ~5-token wire messages.
- Agents talk micro below the chief: `oa done 87 oc` instead of a
  paragraph. Measured on 101 real check-ins: ~5 tok/msg realistic
  vs 40.6 for JSON and 19.1 for English (~8×/~4×). Done must name next; only
  decisions, blockers, and failures escalate to the human, in words.

Zero dependencies for the grid renderer (single-file Rust, own
GIF89a + LZW encoder, 393 KB stripped). No daemon, no network, idle
cost exactly zero. Honest limits and kill criteria are in the repo:
if <80% of lanes check in, the tracker lies by omission and we park
it. A tracker nobody feeds is dark flow.

https://github.com/jcdavis131/fleet-gif

## Short version (social)

Your whole agent fleet in one tiny GIF. One cell per lane, header =
triage, silence renders as a stall. Check-ins append ~200-byte
partial GIF frames; agents coordinate in ~5-token wire messages
instead of prose. No server, no daemon, zero idle drain. https://github.com/jcdavis131/fleet-gif

## Claims audit (every number above, sourced)

- ~200 B / ~7 ms check-in: docs/BENCHMARKS.md §1 (6.6 ms median,
  +200 B median, 30 runs, synthetic 8-lane fleet).
- ~5 realistic vs 40.6 vs 19.1 tok: §2, n=101, cl100k proxy. Bare 2.1 is lossy, not headline.
- 393 KB stripped: §1 (392,560 B).
- 15/60 min stall, colors, partial frames: docs/HOW-IT-WORKS.md.
- Demo GIFs in repo are synthetic examples, labelled — say so if
  asked; do not present them as a real fleet capture.
