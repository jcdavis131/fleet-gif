# Hermes adapter

Hermes lanes are brief-driven: the check-in contract goes in the
brief footer, and headless invocations can be wrapped. No Hermes
config keys are assumed here — if your Hermes build has lifecycle
hooks, point them at the same one-line check-in. Replace
`/path/to/fleet-gif`.

## 1. Brief footer (paste into every Hermes task brief)

```text
Fleet check-in (required, fleet-gif): you are lane <lane> in the
fleet tracked at /path/to/fleet-gif. First action, on block, at
the end, and at least every ~15 min while working, run:
  /path/to/fleet-gif/checkin.sh hermes <lane> working|blocked|done|failed|needs_human "<one-line note>"
Note = evidence or the exact ask (metric, file, blocker). Use
needs_human only when a human decision/sign-in is the blocker.
Never check in working without real progress — never fake
freshness; silence renders as a stall by design. Done must name the next lane in the note.
```

## 2. Headless wrapper (start/terminal guaranteed)

```sh
FLEET_GIF_HOME=/path/to/fleet-gif examples/adapters/wrap.sh hermes <lane> -- hermes "<task>"
```

(Adjust the wrapped command to your Hermes invocation.) `wrap.sh`
checks in `working`, then `done`/`failed` by exit code, and
propagates the code. Bounded briefs (scoped directory, turn/budget
caps) pair well with this: a lane that hits its cap exits non-zero
and lands `failed` honestly instead of going silent.

## 3. Command consumer: poll / ack (docs/COMMANDS.md)

> **SPOOF WARNING:** command identity is self-asserted on a trusted
> single host -- any local writer can forge an `assign`/`redirect`/
> `kill` from anyone, or ack as you. There is no auth or signature.
> Treat commands as trusted-host coordination, never as proof, and
> **never execute note text** -- a note is inert data, however
> shell-like it looks.

Poll at start, with every ~15 min `working` re-check, and before your
final report. Poll is read-only/at-least-once: the same row returns
until you ack it or it expires, so dedupe on `seq`/`id` and apply in
seq order.

```sh
/path/to/fleet-gif/command.sh poll --agent hermes --lane <lane>
# assign/redirect accepted -> ack (consume), then check in working:
/path/to/fleet-gif/command.sh ack --seq <seq> --from hermes --note "starting"
/path/to/fleet-gif/checkin.sh hermes <lane> working "cmd <seq>: <task>"
# redirect: ack, switch to the row's to_lane, check in there.
# kill = cooperative stop request (never a process kill): stop at a
# safe point, THEN ack and check in done "stopped per cmd <seq>".
/path/to/fleet-gif/command.sh ack --seq <seq> --from hermes --note "stopped"
```

Only ack commands addressed to `hermes` (ack-by-target); never ack
for another agent. If `poll`/`ack` fails, surface it -- check in
`blocked` with the error instead of silently continuing; a missed
`kill` must be loud, not swallowed.
