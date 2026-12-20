# Threat model

**Trusted single-host tool.** fleet-gif assumes every writer to the
repo directory is trusted. It is a triage view (plus the optional
command lane below), not a security boundary, audit log, or paging
system.

> **⚠ SPOOF WARNING (check-ins AND commands):** identity is
> self-asserted — any local writer can forge any agent, issue
> `assign`/`redirect`/`kill` as anyone, or `ack` as the target and
> silently consume a real command. No auth, no signatures. Trusted
> host only; a row is never proof of who wrote it.

## In scope (fail-visible, not fail-green)

- Empty/missing/corrupt/torn JSONL, unknown status, future or stale
  (>1h newest) rows: red header + error cell. Green requires at
  least one valid recent row.
- Replay/out-of-order rows: monotonic `seq` (assigned under lock)
  is authority; older seq never resurrects a lane. Legacy rows
  without seq fall back to timestamp.
- Identity collisions: agent+lane matched as a tuple
  (length-prefixed key), duplicate flowchart wires / arch lanes
  rejected, lane codes pre-registered read-only — encode/decode
  never invents or reassigns a code; unknown lane/code fails closed.
- Lock contention: check-in/flowchart/arch updates spool to
  `*.spool.jsonl` on lock timeout (exit nonzero), never silently
  drop an escalation. Next successful check-in drains its spool.
- Quotes/backslashes/newlines in notes: JSON-encoded by
  `checkin.sh` (python `json.dumps`), never shell-interpolated.
  `--micro` fields are passed without word-splitting/globbing.
- Atomic GIF/state writes (tmp + rename + fsync where applicable).

### Commands (`commands.jsonl`, docs/COMMANDS.md)

- Corrupt command state fails closed (exit 4, nothing appended):
  malformed/duplicate-key JSON, blank lines, unknown kind/keys,
  non-integer `v`, bad names, future `ts`, ack not from its target,
  same `seq`/`id` with different content, symlinked log. A missed
  `kill` is worse than a loud stop.
- Replay honesty: same `--id`+payload while pending returns the
  original (safe retry); replay **after ack/expiry errors
  explicitly** — it is never silently "delivered" again. New
  delivery requires a new `--id`. Duplicate ack is idempotent.
- `seq`/`ref` capped at 2^53−1; at the cap appends fail loud
  (archive/rotate), so a forged huge seq cannot overflow the next
  append or lose precision in JS consumers.
- `--require-known` (strict issue): newest target check-in must be
  fresh (≤1 h), read under the commands lock at the append decision
  — stale/unknown targets are refused, not silently issued to.
- Notes are inert data: `command.py`/`command.sh` never run a shell
  or external process, however shell-like a note looks. `kill` is a
  cooperative stop request the target polls for and acks; it never
  signals or touches a process. A target that never polls is never
  stopped — expiry + stale GIF are the escalation.
- No command spool: an append that could not happen (lock timeout
  exit 3, validation exit 2) was not issued; the caller retries.

## Out of scope

- **Self-asserted identity / SPOOFING.** Any local writer can forge
  any agent/lane/status, replay with a higher seq, edit history,
  issue commands as the conductor, or ack as a command's target.
  Ack-by-target and `--require-known` guard accidents, typos, and
  stale targets — not adversaries. No signatures, auth, or tamper
  evidence. Do not use as proof; do not expose the JSONL files to
  untrusted writers; never wire a consumer that executes note text
  (that would turn a forged note into code execution).
- **Shared directory = code execution.** Running `./checkin.sh`,
  `./fleet-gif`, or `python3 micro.py` from a directory others can
  write means running their code. Separate write access to data
  files from execute access to scripts; review before running.
- **Multi-host.** `flock` is local-filesystem only; NFS/shared
  drives and clock skew across hosts are undefined. Run one
  conductor host, or put check-ins behind your own queue.
- **Confidentiality.** Notes, lane names, and metrics are plaintext
  in JSONL and partly visible in GIFs. Keep secrets/PII out.
- **Availability/paging.** No daemon means no alert delivery; a
  stale GIF only turns red when re-rendered. Pair with a real
  dead-man switch (e.g. Healthchecks) if silence must page.
- **Platform.** Linux tested; macOS/Windows untested (`flock`,
  fonts, shell). Claims are labelled as such.

## Prior art

Healthchecks.io (dead-man), OpenTelemetry/Langfuse (traces),
tmux/status bars (terminal UI), CI badges (hosted image) — all
adjacent. fleet-gif is the serverless file-shaped triage image;
it tracks state up and, optionally, carries cooperative commands
down (assign/redirect/kill) on the same trusted-host terms — it is
not a dispatcher, scheduler, or security boundary.
