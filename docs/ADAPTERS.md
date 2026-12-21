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

## Asks: TAP, propose, url, ack (v2.0.0, all harnesses)

Every adapter below teaches the same four moves; only the agent name
changes:

- **TAP ask in the note.** `needs_human`/`failed` notes render as the
  ask row under the lane; `blocked` gets an ask row only for a named
  TAP ask. Write the exact human action:
  `checkin.sh <agent> <lane> needs_human "TAP: approve budget < $5?"`.
  Never write a TAP for an action you do not want taken.
- **Propose the decision, same question.**
  `decision.sh propose --id <stable-id> --agent <agent> --lane <lane>
  --question "<same question>" --scope "<exact scope>"
  --option "yes|Yes|<consequence>" --evidence "ci:<run>"
  --expires-in 86400`. Only a pending, unexpired, same-question
  proposal covers a `needs_human` lane; expired/decided/different
  proposals never hide a live ask — re-propose. Checkable evidence
  or the item is demoted (still visible).
- **Tap target `url`/`session`.** Rows may carry
  `"url":"https://…/session/…"` or `"session":"<id>"` (repeat on
  every check-in; latest row wins). `checkin.sh` has no `--url`
  flag — append the JSONL row yourself if you want the link.
  HTTPS/session only; mutate-looking links (`/approve`,
  `?action=delete`, webhooks, signed action links) are blocked.
  Link the session page, never the action: opening the board must
  never be the approval.
- **Ack is the human's.** `decision.sh ack|claim|snooze <id>` are
  human handling events (ack/claim never hide, snooze defers ≤7d).
  An agent never acks/claims/snoozes its own proposal. Command ack
  (`command.sh ack --seq <n> --from <agent>`) is the separate
  consume-a-command move in the poll/ack loop below.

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
Use needs_human only when a human decision is the blocker, with the
exact ask: needs_human "TAP: <action>?" and a matching
decision.sh propose (same question, scope, options, evidence, expiry).
Re-check working at least every ~15 min. Never fake freshness.
Never ack/snooze your own proposal; ack is the human's.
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
- Needs-human = TAP ask in the note + a same-question proposal
  (`decision.sh propose`); a stale/expired proposal does not cover
  the lane. Tap targets are https session pages only, repeated on
  every check-in row; never an approve/action link.
- Never ack/claim/snooze your own decision proposal.

## Conductor triage playbook

1. Header red → `needs_human`/`failed` lanes first; those are the
   only interruptions. Surface the exact TAP ask + proposal card,
   not just the lane name. Ack/claim/snooze only as the human (or on
   the human's explicit word, naming the actor).
2. Magenta `S` (working, silent >60 min) → inspect/reassign/close;
   append `failed` or new-owner check-in. Never refresh another
   agent's timestamp.
3. Yellow `S` (>15 min) → ping owner once.
4. Orange `blocked` → unblock, re-scope, or escalate the owner to
   `needs_human` with the exact ask.
5. All green/blue → say nothing. Routine success stays silent;
   the GIF is the report.
