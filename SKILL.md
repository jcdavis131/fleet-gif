---
name: fleet-gif
description: Fleet check-in via tiny GIF single-source-of-truth. Use when dispatched as agent/subagent/conductor in a swarm, starting/finishing/blocking a lane, or triaging fleet stalls/failures/needs-human.
---

# fleet-gif

Tool: this repo. Append-only `checkins.jsonl` is the single source
of truth; `fleet.gif` is the glanceable view. Spec:
`docs/HOW-IT-WORKS.md`, protocol: `docs/PROTOCOL.md`.

## When to check in (mandatory in swarm work)

- Lane start, then at least every ~15 min while working.
- Immediately on: blocked, failed, done, needs human decision.
- Conductor: seed every lane at dispatch so no lane is invisible.

## Exact command

```sh
./checkin.sh <agent> <lane> <status> "<note>"
# status: working | done | blocked | needs_human | failed
# e.g. ./checkin.sh my-agent ingest working "reading index"
#      ./checkin.sh my-agent publish needs_human "license decision needed"
```

Note: one line, evidence or exact ask, no double quotes/backslashes.

## Never fake freshness

- Never backdate, never check in for another agent, never append
  `working` without real progress since last check-in.
- Silence renders as stall (>15 min yellow, >60 min magenta) by
  design. A silent-but-busy lane must check in; a dead lane is
  marked `failed` by the conductor after inspection, not refreshed.
- Correct mistakes by appending a newer line; never edit the JSONL.

## Conductor triage

Header red → needs_human/failed first. Yellow S → ping owner once.
Magenta S → inspect/reassign/close. Orange → unblock or escalate to
needs_human. Green/blue → leave alone; the GIF replaces status
meetings. End of swarm: every lane terminal
(done/failed/needs_human).
