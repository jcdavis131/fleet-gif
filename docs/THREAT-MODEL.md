# Threat model

**Trusted single-host tool.** fleet-gif assumes every writer to the
repo directory is trusted. It is a triage view, not a security
boundary, audit log, or paging system.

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

## Out of scope

- **Self-asserted identity.** Any local writer can forge any
  agent/lane/status, replay with a higher seq, or edit history.
  No signatures, auth, or tamper evidence. Do not use as proof.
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
it tracks, it does not command/dispatch agents.
