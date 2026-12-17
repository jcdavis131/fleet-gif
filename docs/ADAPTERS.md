# Agent adapters — one tool, every agent

All adapters write to the same append-only JSONL single source of
truth via the same one-line check-in. No forks, no per-agent
formats, no daemon.

```sh
/path/to/fleet-gif/checkin.sh <agent> <lane> <status> "<note>"
# status: working | done | blocked | needs_human | failed
```

Identity convention: `agent` is a short lowercase name for the
agent/harness (`hermes`, `muse`, `claude`, `codex`, …); `lane` is a
short kebab-case task name, unique per concurrent task, stable for
the whole task. One cell per `agent`+`lane`; latest check-in wins.
Never invent a new lane per update.

## Brief snippets (paste-ready)

Generic worker footer:

```text
Fleet check-in (required): run at start, on block, and at end —
/path/to/fleet-gif/checkin.sh <agent> <lane> working|blocked|done|failed "<one-line note>"
Use needs_human only when a human decision is the blocker.
Re-check working at least every ~15 min. Never fake freshness.
```

Subagent spawn message:

```text
Fleet check-in: first action run
/path/to/fleet-gif/checkin.sh <agent> <lane> working "<task in 5 words>"
and before your final report run the same with done|blocked|failed|needs_human.
```

`CLAUDE.md` / `AGENTS.md` snippet:

```markdown
## Fleet check-in
At session start, when blocked, and when done, run:
`/path/to/fleet-gif/checkin.sh <agent> <lane> working|blocked|done|failed|needs_human "<note>"`
<lane> = short kebab-case task name, stable for the whole task.
```

Conductor brief line:

```text
Triage by fleet.gif header first; red=act, yellow-S=ping,
magenta-S=reassign, orange=unblock, green/blue=leave alone.
Seed every lane at dispatch; end of swarm every lane terminal.
```

## Rules (all agents)

- Start → `working`. Block → `blocked` (or `needs_human` if only a
  human can unblock). End → `done`/`failed`. Long tasks re-check
  `working` ≥ every ~15 min or the cell reads stalled.
- Note = one line, receipts over vibes: metric, file, or blocker.
  No double quotes/backslashes (rejected by `checkin.sh`).
- Silence is honest: stale cells turn yellow/magenta by age. Never
  check in `working` to look fresh — that fakes the SSOT.
- One JSONL, no forks: never a private copy, never edit past lines.
  Corrections are new check-ins; latest wins.
- Done must name next (micro wire) or the lane proposes a question
  lane. See `docs/PROTOCOL.md`.

## Conductor triage playbook

1. Header red → `needs_human`/`failed` lanes first; those are the
   only interruptions. Surface the exact ask from the JSONL note.
2. Magenta `S` (working, silent >60 min) → inspect/reassign/close;
   append `failed` or new-owner check-in. Never refresh another
   agent's timestamp.
3. Yellow `S` (>15 min) → ping owner once.
4. Orange `blocked` → unblock, re-scope, or escalate the owner to
   `needs_human` with the exact ask.
5. All green/blue → say nothing. Routine success stays silent;
   the GIF is the report.
