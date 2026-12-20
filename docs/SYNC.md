# Multi-host sync (v0.3 lane, `sync.py`)

fleet-gif v0.2 is a trusted single-host tool: identity is self-asserted
and multi-host is out of scope (docs/THREAT-MODEL.md). This lane adds
the smallest safe step beyond one host **without changing that file's
claims**: per-host signed append-only segments that any holder of a
shared secret can verify and merge deterministically, feeding the same
3-second triage view. It is tamper/forgery evidence and fork/replay
detection — **not** public-key identity, not encryption, not a
dispatcher. Read "Honest limits" before trusting a merged row.

```
host-a ──sign──▶ segments/host-a.jsonl ─┐
host-b ──sign──▶ segments/host-b.jsonl ─┼─ transport (your job:
host-c ──sign──▶ segments/host-c.jsonl ─┘  git / rsync / Syncthing /
                                           shared folder)
        verify (chain + HMAC, fail-closed)
        merge  (union, order ts,host,host_seq; seq renumbered) ──▶ merged.jsonl ──▶ GIF
```

Each host writes **only its own segment file**, so transport never has
two writers on one file and there is nothing to conflict-resolve at
the file level. `sync.py` does no network I/O and never executes
synced content; notes are inert data, exactly as in command.py.

## Quick start

```sh
# once: make the shared secret, copy it to every host out-of-band
# (password manager / secure copy — never through the sync folder)
python3 sync.py keygen --out ~/.fleet-sync.key        # 0600, no overwrite

# on each host: append signed check-ins to its own segment
python3 sync.py sign --dir segments --host host-a \
  --agent worker-1 --lane ingest --status working --note "shard 3" \
  --key-file ~/.fleet-sync.key

# anywhere: verify, then merge (strict: any bad segment = no output)
python3 sync.py verify --dir segments --key-file ~/.fleet-sync.key
python3 sync.py merge  --dir segments --out merged.jsonl \
  --key-file ~/.fleet-sync.key
```

`--key-file` may be replaced by `$FLEET_GIF_SYNC_KEY_HEX` (64 hex
chars); a key file is preferred. A group/world-readable key file
warns on stderr but proceeds — `keygen` always writes `0600`, and the
secret itself is never printed (only its 16-hex fingerprint).

Synthetic demo (all-zero **public** demo key — anyone can forge with
it, never use it for a real fleet):

```sh
python3 sync.py verify --dir examples/sync/segments \
  --key-file examples/sync/DEMO-KEY-DO-NOT-USE.hex --now 1735689600
python3 sync.py merge --dir examples/sync/segments --out /tmp/merged.jsonl \
  --key-file examples/sync/DEMO-KEY-DO-NOT-USE.hex --now 1735689600
# /tmp/merged.jsonl == examples/sync/merged.jsonl (byte-identical)
```

## Record format (v1)

One JSON object per line in `<host>.jsonl`; host is
`[a-z0-9][a-z0-9-]{0,62}` (lowercase, so the filename is safe on
case-insensitive filesystems and cannot traverse paths):

```json
{"v":1,"alg":"hmac-sha256","host":"host-a","seq":2,"ts":1735688700,
 "agent":"worker-1","lane":"ingest","status":"done",
 "note":"synthetic example 2100 labels","prev_hash":"7546…",
 "hash":"3ac3…","sig":"…"}
```

- `seq` starts at 1 and is contiguous per host. Gaps, duplicates and
  replayed rows are corrupt, full stop.
- `prev_hash` chains each row to its predecessor (genesis = 64
  zeros). Editing, deleting or reordering history breaks the chain.
- `hash` = SHA-256 over a domain-separated canonical JSON encoding
  of every field except `hash`/`sig`.
- `sig` = HMAC-SHA256(shared secret, domain-separated `hash`),
  compared in constant time.
- `ts` is epoch seconds, non-decreasing within a segment, and
  verification rejects rows dated more than `--max-future-skew`
  (default 300 s) ahead of the verifier's clock, so a fast or lying
  clock cannot win conflicts from the future. Keep hosts on NTP.
- Strict schema: exact key set, duplicate JSON keys rejected,
  `status` ∈ working/done/blocked/failed/needs_human (`needs-human`
  accepted at sign time, stored canonical), agent/lane
  `[A-Za-z0-9._-]` ≤64 with no `..`, note ≤512 chars with no C0/C1
  control or bidi-control characters (Trojan-Source class: a note
  must not reorder how a terminal renders the text around it),
  line ≤4096 bytes, segment ≤32 MiB / 200k rows,
  `seq` ≤ 2^53−1. A torn last line (partial copy) fails loud;
  re-copy the segment.
- Signing verifies the existing chain under an exclusive file lock
  before appending (5 s lock timeout, exit 3) and fsyncs. It never
  appends onto tampered history, and refuses a `ts` before the last
  row — a clock that stepped backwards blocks signing until it
  catches up, rather than silently breaking monotonicity.

Why HMAC and not Ed25519: the Python standard library has no
Ed25519, and this lane is stdlib-only like the rest of the Python
tooling. See "Upgrade path".

## Merge semantics

- **Union of verified segments only.** Every `.jsonl` direct child of
  each `--dir` must be a valid `<host>.jsonl` regular file (symlinked
  segments and invalid filenames are rejected, never silently
  skipped; non-`.jsonl` files are ignored; no recursion). Multiple
  `--dir`s may hold copies of the same segment: identical or
  prefix copies dedupe (a stale copy is a subset), so merging is
  **idempotent** — same inputs, byte-identical output, any dir order.
- **Deterministic order** `(ts, host, host_seq)`. Output rows carry
  `agent, lane, status, note, ts` (the existing check-in shape) plus
  `host, seq, host_seq, hash` provenance. **`seq` in the merged file
  is renumbered 1..N in merge order; the signed per-host seq is
  `host_seq`.** This is load-bearing, not cosmetic: every consumer
  (grid, badge, Rust core, watch) treats `seq` as the latest-wins
  authority, so emitting per-host seqs would let a busy host's older
  `done` at seq 100 bury a quiet host's newer `needs_human` at seq 1
  in every view (K1 regression-tested across all four consumers in
  `tests/test_sync.py`). Output is written atomically
  (tmp + rename + fsync), refuses to write through a symlink, and
  refuses to live inside an input directory, where the next merge
  would re-read it as a segment.
- **Conflicts: latest wins.** For triage, the latest row per
  `agent+lane` in merge order — max `(ts, host, host_seq)` — is the
  current state, same rule as single-host check-ins. When several
  hosts report the same `agent+lane`, the merge report lists the
  conflict and the winner under `conflicts_latest_wins`; nothing is
  deleted, the full union stays in `merged.jsonl`. `ts` is
  host-asserted (signed, not truthful): within the skew cap, a fast
  clock wins ties. Prefer one host per agent+lane; treat cross-host
  conflicts as a fleet wiring bug the report surfaces, not a feature.
- **Caps are checked before reading.** A segment over 32 MiB is
  rejected from its stat size, never slurped whole and then
  measured; reads are bounded against growth between stat and
  read, and collecting over 600k rows total fails closed (even
  under `--skip-invalid`) rather than loading unbounded segments.
- **Forks quarantine the host.** If two copies of one host's segment
  diverge at any `seq`, neither branch is trusted — merge never picks
  a winner between two signed histories.
- **Strict by default.** Any rejected segment or fork: merge writes
  nothing and exits 4. Finding no segments at all is also an error
  (wrong `--dir` must not merge into an empty, green-looking fleet);
  `verify` on an empty directory reports `ok: false`. The merged
  file is a derived view — it carries each row's `hash` for
  provenance but is not itself verifiable evidence; keep the
  segments. A partial fleet must never render as the whole
  fleet. `--skip-invalid` explicitly quarantines rejected
  segments/hosts, merges the rest, reports them under `rejected`,
  and exits **5** (partial) so automation cannot mistake it for a
  clean merge.
- **Pinned heads detect rollback.** A hash chain alone cannot see
  tail truncation: an old copy of a segment is a valid prefix.
  Record `host → (head_seq, head_hash)` from a merge/verify report
  somewhere the segment writer cannot rewrite, then pass
  `--expect-head host-a:42:<hash64>` (repeatable) to verify/merge.
  The segment must contain that exact row; longer descendants pass,
  shorter or divergent ones are rejected.

Exit codes: `0` ok · `2` validation/usage · `3` lock timeout ·
`4` corrupt/forged/forked state (nothing written) · `5` partial
merge under `--skip-invalid`.

## Honest limits

| Claim | Reality |
|---|---|
| "Signed, so host-a wrote it" | **No.** HMAC with a shared secret proves *some key holder* signed. Every holder can forge any host, any agent, any status, and fork any segment. Deriving per-host keys from the shared secret would not change this (every holder can derive every key), so v1 does not pretend to. |
| Tamper evidence | Against **non-holders**: edits, forgeries, transplants between hosts, replays, gaps and reordering are all rejected. A key holder rewriting history is undetectable except via pinned heads / fork comparison. |
| Rollback / truncation | Invisible to the chain alone (valid prefix). Mitigated only by `--expect-head` anchors kept out-of-band. |
| Freshness / liveness | A host that stops signing looks exactly like a host whose segment stopped being transported. Silence still renders stale in triage; pair with a real dead-man switch if silence must page. |
| Confidentiality | None. Segments and merged output are plaintext; HMAC is not encryption. Keep secrets/PII out of notes. |
| Availability | Strict merge lets one corrupt segment block the whole view (fail-visible by design); `--skip-invalid` trades completeness for availability and says so in the report + exit 5. |
| Key compromise / rotation | Compromise = rotate everywhere. Rotation is **not** transparent in v1: old segments verify only under the old key. Rotate by keygen to a new file, start a **new host id** (e.g. `host-a-2027`) under the new key, keep the old key read-only to verify history, and merge both eras. Re-signing old history under a new key would destroy its tamper evidence — don't. |
| Clock trust | `ts` ordering across hosts is only as good as host clocks (NTP + 300 s future cap). Per-host `seq` is the authority within a host. |
| Transport | Not provided. Copy whole segment files; a torn copy fails verification loud and is fixed by re-copying. Whoever can write the sync folder can delete segments (availability) but cannot forge rows without the key. |
| Platform | Linux tested (fcntl locks); macOS expected, Windows untested — same labelling as the rest of the repo. |

## Upgrade path (v2: real per-host identity)

The `alg` field exists for this. A v2 record keeps the same chain,
`seq`, merge and conflict rules, and changes only the signature:

1. `alg: "ed25519"`; each host generates its own keypair and signs
   with its private key. Verifiers hold a **pinned registry**
   `host → public key`, fingerprints exchanged out-of-band (the
   registry itself needs the same care as the v1 secret).
2. That buys attribution (only host-a's key signs as host-a),
   compromise containment (revoke one host in the registry), and
   transparent per-host rotation (registry update, history still
   verifies). It does **not** buy rollback protection — pinned
   heads / head gossip between hosts are still required — nor
   confidentiality.
3. Blocker is purely the stdlib gap: options are an optional
   dependency (e.g. `cryptography`) behind the same CLI, or a
   vendored pure-Python Ed25519 verifier (audit burden, slow).
   Mixed v1/v2 fleets merge by verifying each segment under its
   `alg`; a host must not mix algs inside one segment.

Until then: treat a merged row as "a key holder asserted this",
keep the key holder set small and trusted, pin heads, and let the
GIF do what it is for — 3-second triage, exceptions first.
