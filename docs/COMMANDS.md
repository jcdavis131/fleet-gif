# Command verbs: assign / ack / redirect / kill

Optional control lane beside check-ins. Check-ins (`checkins.jsonl` →
GIF) report state up; commands (`commands.jsonl`) carry intent down.
Same shape: append-only JSONL, monotonic `seq` under `flock`, one
fsynced append per row, history never edited. Stdlib Python, no daemon,
no network, **no shell execution anywhere** — a note is inert data,
however shell-like it looks.

> **⚠ SPOOF WARNING — identity is self-asserted, there is NO auth.**
> Any local writer can forge `--from` anyone: issue `assign`/
> `redirect`/`kill` as the conductor, or `ack` as the target and
> silently consume a real command. Ack-by-target stops accidents and
> cross-lane mistakes, **not adversaries**. Trusted single host only:
> never expose `commands.jsonl` to untrusted writers, never treat a
> row as proof of who sent it, no secrets in notes, and never wire a
> consumer that executes note text. See docs/THREAT-MODEL.md.

```sh
./command.sh assign   --from chief --agent worker-1 --lane ingest \
                      --note "read index shard 3" --ttl 3600 --id job-42
./command.sh poll     --agent worker-1            # pending, seq order
./command.sh ack      --seq 1 --from worker-1 --note "starting"
./checkin.sh worker-1 ingest working "cmd 1: reading index"
./command.sh redirect --from chief --agent worker-1 --lane ingest \
                      --to-lane curate --note "ingest done, switch"
./command.sh kill     --from chief --agent worker-1 --lane curate \
                      --note "superseded by run 7"
./command.sh status   --seq 1                     # pending|acked|expired|unknown
```

`--file PATH` selects the log (default `commands.jsonl` beside
`command.py`, i.e. next to `checkins.jsonl`). `--now EPOCH` overrides
the clock for tests/replay.

## Verbs

| verb | fields | meaning |
|---|---|---|
| `assign` | `--from --agent --lane --note` | start/own this lane; note = the task |
| `redirect` | same + optional `--to-lane` | change direction on a lane you own |
| `kill` | `--from --agent --lane [--note]` | **cooperative stop request** (below) |
| `ack` | `--seq --from` (= target agent) | consume one command |
| `poll` | `--agent [--lane] [--after SEQ]` | read pending commands |
| `status` | `--seq` | pending / acked / expired / unknown |

**kill never kills a process.** It appends a stop *request*. The target
sees it on its next poll, stops at a safe point, acks, and checks in
(`done` with note `stopped per cmd <seq>`, or `failed` only if it
actually failed). A target that never polls is never stopped — its
silence still renders stale in the GIF, which is the escalation.

## Row schema (v1, exact keys, strict on read)

```json
{"v":1,"seq":1,"id":"job-42","kind":"assign","from":"chief",
 "agent":"worker-1","lane":"ingest","to_lane":null,"note":"read index",
 "ref":null,"ts":1797523000,"expires_at":1797526600}
```

Ack rows: `kind:"ack"`, `ref` = acked seq, `expires_at:null`,
`agent`/`lane` copied from the command. Names
(`from`/`agent`/`lane`/`to_lane`): `[A-Za-z0-9._/-]`, ≤64, no `..`
(same rule as `checkin.sh`). Note ≤1024 chars, no control chars,
required for assign/redirect. `id` is the idempotency key
(`[A-Za-z0-9._-]`, ≤128; generated if omitted — supply one if you
might retry).

## Semantics

- **Poll is read-only, at-least-once.** Pending = addressed to you,
  unacked, unexpired, `seq > --after`, in seq order. Polling consumes
  nothing; re-poll returns the same rows until acked or expired.
  Consumers must handle re-delivery: dedupe on `seq`/`id`, apply in
  seq order (a later `kill`/`redirect` supersedes an earlier `assign`
  for the same lane by order, not by deleting it).
- **Ack is the consume, and only the target may ack.** `--from` must
  equal the command's `agent` (and `--lane`, if given, its lane).
  Acking an unknown seq, an ack, or an expired command fails.
  **Duplicate ack is idempotent:** re-acking returns the original ack
  row and appends nothing.
- **Expiry.** `--ttl` seconds, 1..604800, default 3600.
  `now >= expires_at` ⇒ not polled, `status` = `expired`, ack refused.
  An unacked command expiring is fail-visible (`status`), never
  silently extended. Acks themselves never expire.
- **Idempotency / replay.** Re-issuing with the same `--id` and same
  payload **while still pending** returns the original row, appends
  nothing (safe retry after a crash). Same `--id`, different payload
  ⇒ conflict error, nothing appended. **Replay after ack or expiry is
  an explicit error** (exit 4, nothing appended): the dead row will
  not be redelivered by `poll`, so returning it as success would lie
  — re-issue under a **new `--id`** for a new delivery. A
  byte-identical replayed line in the file dedupes on read (first
  wins); the same `seq` or `id` with *different* content is corrupt
  state.
- **Fail closed.** Malformed JSON, **duplicate JSON keys** (never
  last-wins), blank lines, unknown kind/keys, non-integer `v`
  (`true`/`1.0`/`"1"` are not v1), bad names, future `ts` (>300 s
  skew), an ack row not from its target, or a symlinked log ⇒ every
  verb refuses (exit 4) rather than acting on partial state — a
  missed `kill` is worse than a loud stop. `seq`/`ref` are capped at
  2^53−1 (exact in every consumer, incl. JS); at the cap appends fail
  loud (`seq space exhausted`, exit 4) — archive/rotate to a fresh
  log. Fix corruption by inspecting the file; never edit history to
  make it parse. Lock timeout (10 s) ⇒ exit 3, nothing appended.
  Validation errors ⇒ exit 2. Unlike check-ins there is no spool: a
  command that could not be appended was not issued; retry with the
  same `--id` (while it is still pending — see replay above).
- **Target validation.** Names are always format-checked. By default
  an assign may precede the target's first check-in (that is how a
  lane starts); a typo'd target simply never acks and expires,
  visible via `status`. `--require-known [--checkins PATH]` is strict
  mode: the newest `agent`+`lane` check-in in `checkins.jsonl`
  (default: sibling of the commands file) must be **fresh** — within
  1 h of now, not future-dated beyond skew — else refused as
  unknown/stale. The check is read **under the commands lock at the
  append decision**, not from a pre-lock snapshot, so a check-in
  landing while the issuer waits counts. Recommended for
  `redirect`/`kill` against running lanes. (Residual race: the
  target can still exit right after; expiry + `status` surface it.)

## Check-in integration (conceptual; renderer unchanged)

```
assign → poll → ack → checkin working → … → checkin done (name next)
redirect → ack → checkin <to-lane> working
kill → ack → stop at safe point → checkin done "stopped per cmd <seq>"
no ack before expiry → status expired; lane silence renders stale
```

Commands are not rendered in the GIF and `checkin.sh` is untouched.
The GIF remains the triage view; `status` is the command receipt.
Paste-ready poll/ack consumer snippets per harness:
`examples/adapters/{claude-code,codex,hermes,muse}.md` (indexed in
docs/ADAPTERS.md).

## Threat model (extends docs/THREAT-MODEL.md)

Trusted single host, **self-asserted identity**: any local writer can
claim any `--from`, including acking as the target, or append forged
rows with a higher seq. Ack-by-target stops accidents and cross-lane
mistakes, not adversaries. No signatures/auth/tamper evidence; do not
use as proof, do not put secrets in notes, do not expose the file to
untrusted writers, and never wire a consumer that executes note text.
`flock` is local-filesystem only — multi-host/NFS is undefined; run
one conductor host or put commands behind your own queue.
