# Agent adapters — one tool, every agent

All adapters write to the same append-only JSONL single source of
truth via the same one-line check-in. No forks, no per-agent
formats, no daemon. Install first (`./install.sh`, see README);
on macOS (no system `flock`) use `bin/fleet-checkin` in place of
`checkin.sh` below — same arguments, it puts the flock shim on PATH.

```sh
/path/to/fleet-gif/checkin.sh <agent> <lane> <status> "<note>"
# status: working | done | blocked | needs_human | failed
```

Identity convention: `agent` is a short lowercase name for the
agent/harness (`hermes`, `muse`, `claude`, `codex`, …); `lane` is a
short kebab-case task name, unique per concurrent task, stable for
the whole task. One cell per `agent`+`lane`; latest check-in wins.
Never invent a new lane per update.

## Per-harness snippets (examples/adapters/)

| harness | file | mechanism |
|---|---|---|
| Claude Code | [examples/adapters/claude-code.md](../examples/adapters/claude-code.md) + [claude-settings.json](../examples/adapters/claude-settings.json) | `CLAUDE.md` snippet + optional `SessionStart` seed hook (no `Stop` hook — Stop fires per response, not per task, so auto-`done` would lie) + poll/ack consumer |
| Codex | [examples/adapters/codex.md](../examples/adapters/codex.md) | `AGENTS.md` snippet + headless wrapper + poll/ack consumer |
| Hermes | [examples/adapters/hermes.md](../examples/adapters/hermes.md) | brief footer + headless wrapper (no Hermes config keys assumed) + poll/ack consumer |
| Muse | [examples/adapters/muse.md](../examples/adapters/muse.md) | `SKILL.md` drop-in + subagent spawn footer + conductor duties + poll/ack consumer |
| any CLI | [examples/adapters/wrap.sh](../examples/adapters/wrap.sh) | `wrap.sh <agent> <lane> -- <cmd>`: `working` → run → `done`/`failed` by exit code, code propagated |

The wrapper guarantees start/terminal check-ins for headless runs;
it never invents `blocked`/`needs_human` — only the agent knows
that, which is what the instruction snippets are for. Check-in
failure in `wrap.sh` (and the Claude `SessionStart` hook) is
**visible, never swallowed**: `wrap.sh` warns on stderr, still runs
the command, preserves a non-zero command code, and exits 3 when
the command succeeded but its check-in failed — automation must not
read a blind board as green.

## Command consumer (poll/ack, all harnesses)

> **SPOOF WARNING:** command identity is self-asserted (no auth) —
> any local writer can forge `assign`/`redirect`/`kill` or ack as
> the target. Trusted single host only; **never execute note text**.
> Full model: docs/COMMANDS.md + docs/THREAT-MODEL.md.

Every adapter file above carries the same paste-ready consumer
loop for its agent name: `command.sh poll --agent <agent> --lane
<lane>` at start, with each ~15 min `working` re-check, and before
the final report; dedupe on `seq`/`id`, apply in seq order (poll is
read-only/at-least-once); `ack --seq <seq> --from <agent>` on
accepting assign/redirect, and for `kill` only after stopping at a
safe point, then check in `done`. Poll/ack failure is surfaced
(`blocked` check-in with the error), never silently skipped.

## Brief snippets (paste-ready, harness-neutral)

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
