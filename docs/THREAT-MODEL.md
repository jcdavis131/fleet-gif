# Threat model

**Trusted single-host tool.** fleet-gif assumes every writer to the
repo directory is trusted. It is a triage view (plus the optional
command lane below), not a security boundary, audit log, or paging
system.

> **⚠ SPOOF WARNING (check-ins AND commands):** identity is
> self-asserted — any local writer can forge any agent, issue
> `assign`/`redirect`/`kill` as anyone, or `ack` as the target and
> silently consume a real command. No auth, no signatures on the
> local lanes. Trusted host only; a row is never proof of who wrote
> it. (The one exception is multi-host sync below: HMAC-signed
> segments prove "a holder of the shared key signed this", never
> which host or person.)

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
  drop an escalation. Spool appends and the check-in drainer's
  rename-aside are mutually exclusive under a dedicated spool
  flock (`*.spool.lock`, checkin.sh + Rust core parity), so a row
  cannot land in a renamed/removed inode (docs/STRESS.md D1,
  fixed v0.3; strict stress burst asserts no loss). Next
  successful check-in drains the check-in spool. Honest gap:
  flowchart/arch spools have no drainer yet — rows wait in the
  spool file for manual replay, they are not auto-applied.
  `command.py` has no spool at all (below): lock timeout appends
  nothing and the caller retries, so no drain race exists there.
- Quotes/backslashes/newlines in notes: JSON-encoded by
  `checkin.sh` (python `json.dumps`), never shell-interpolated.
  `--micro` fields are passed without word-splitting/globbing.
- Atomic GIF/state writes (tmp + rename + fsync where applicable).
  Webhook dedupe state uses an `O_EXCL` random temp (a pre-seeded
  symlink at a predictable temp name cannot redirect the write) and
  the send cycle holds a state flock, so concurrent webhook runs
  cannot double-post or lose a state advance (POSIX; unlocked where
  `fcntl` is absent, e.g. Windows).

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

### Multi-host sync (`sync.py`, docs/SYNC.md)

- Segments are per-host, hash-chained, and HMAC-signed with a shared
  key: tamper/forgery evidence against non-holders, plus fork/replay
  detection on verify/merge. It is **not** public-key identity —
  every key holder can sign as any host, so a leaked key forges the
  whole fleet history going forward (rotate by re-keying every host;
  old segments still verify only under the old key).
- Transport is yours (git/rsync/shared folder; no network code):
  whoever can write the sync folder can delete or withhold segments
  (availability) and replay old ones (detected as fork/stale, not
  prevented). Clock skew across hosts is bounded by the verify skew
  window, not eliminated.
- Key files are secrets: `keygen` writes 0600 and refuses overwrite,
  load warns on group/world-readable keys, and the gitignore covers
  the conventional key names — but a key committed under a novel
  name is still a leak. The demo key in `examples/sync/` is all-zero
  and forges freely; never use it for a real fleet.

### Integrations (Action / badge / webhook, docs/INTEGRATIONS.md)

- The GitHub Action canonicalizes its paths inside the workspace,
  refuses symlinked components and `.git` targets, and requires
  checkins/output/badge to be distinct, so commit-back (opt-in,
  branch refs only, never force) stages only the GIF/badge. The
  caller token is the boundary: `contents: write` for commit-back
  means a compromised workflow step can push — scope it to that job.
  Lane notes print to the job log; on public repos they are public.
- The webhook URL is a bearer secret (env only, host-allowlisted,
  never logged, redirects not followed). Notes leave the host in the
  payload: truncation/mention-neutralization limit volume and pings,
  not sensitivity. Keep secrets/PII out of notes if it is enabled.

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
- **Multi-host (local lanes).** `flock` is local-filesystem only;
  NFS/shared drives and clock skew across hosts are undefined for
  the local check-in/command lanes. Cross-host fleets use `sync.py`
  segments (above) merged into one view, or one conductor host.
  Sync does not make the local lanes multi-writer-safe.
- **Confidentiality.** Notes, lane names, and metrics are plaintext
  in JSONL and partly visible in GIFs. Keep secrets/PII out.
- **Availability/paging.** No daemon means no alert delivery; a
  stale GIF only turns red when re-rendered. Pair with a real
  dead-man switch (e.g. Healthchecks) if silence must page.
- **Platform.** Linux and macOS are CI-tested (macOS via the
  installer's `flock` shim — the shim is ours, so its semantics are
  part of the trusted surface there). Windows is partial and
  CI-tested only for what is claimed: grid renderer + Rust core
  render/test. Native Windows has no `flock` program (Rust check-in
  spools instead of appending), no `stty` (live watch/`--keys`
  unavailable, `--once` works), and no `fcntl` (shell/Python layer
  and `sync.py` do not run; webhook state locking is absent). Full
  product on Windows = WSL. See docs/INSTALL.md.

## Prior art

Healthchecks.io (dead-man), OpenTelemetry/Langfuse (traces),
tmux/status bars (terminal UI), CI badges (hosted image) — all
adjacent. fleet-gif is the serverless file-shaped triage image;
it tracks state up and, optionally, carries cooperative commands
down (assign/redirect/kill) on the same trusted-host terms — it is
not a dispatcher, scheduler, or security boundary.
