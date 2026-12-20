# Stress — 100 / 1,000 / 6,000 lanes + concurrent check-in burst

Seeded synthetic fleets, exact-count verification on frame 0 pixels,
exception-first quota checks, and parallel `checkin.sh` bursts.
Companion to `tests/test_scale_3sec.py` (display cap / exact counts /
quota at hand-built mixes) and `docs/BENCHMARKS.md` (overhead + kill
lines). Synthetic fleets are labelled synthetic; no real fleet data
is used or touched — all state lives in a scratch dir under the repo
root and is removed afterwards.

## Run it

```sh
python3 bench_stress.py                 # 100/1,000/6,000 + 48-job burst (default lock timeout)
python3 bench_stress.py --json          # machine-readable
python3 bench_stress.py --burst-timeout 1   # force spooling (D1 regression surface)
python3 bench_stress.py --skip-burst    # render/append/history only
python3 tests/test_stress.py            # strict assertions; ~16-32 s incl. rustc build
```

`FLEET_GIF_BIN` skips the `rustc -O main.rs` build, as in the scale
test. Pillow is required for frame-0 OCR (bench labels OCR `None`
without it; the test asserts it is present). Bench exit 1 = hard
violation (counts/quota/OCR/seq/lost row/append >650 B/GIF >40 KB);
findings D2/D3 print but do not fail the bench.

`tests/run_all.sh` runs `test_stress.py` strict (wired in v0.3
after the D1 fix, together with `test_sync.py` and
`test_integrations.py`): a lost spooled row fails the suite, no
known-defect downgrade.

## Method

- **Fleets**: `bench_stress.gen_fleet(n)`, `random.Random(20261220+n)`,
  fixed render epoch 1797523038, 37 agents, mix by expected share
  needs_human 4% / failed 4% / blocked 10% / stale-working 12% /
  fresh-working 40% / done 30%. Corpus sha256 per size is printed
  (100: `be94f16c…`, 1,000: `e0dced3a…`, 6,000: `36a5a02a…`) so a
  rerun can prove it benched the same fleet. Exact counts always
  come from ground truth over the generated rows, never the mix.
- **Render time / memory**: renderer child only, via a rusage
  wrapper (wall + user/sys CPU + `ru_maxrss`, rough). Median + max
  of repeats. Wall is host-dependent; CPU is the stabler number.
- **First-frame exact counts**: header glyphs OCR'd from frame 0
  pixels (5x5 templates from `main.rs`) and compared to the expected
  label (`!needs Ffailed Bblocked Wworking Ddone Sstale`, F/S only
  when present, W includes stale). Stdout `triage=` and the legend
  representation sum are checked against ground truth too — but the
  OCR is the claim a thumbnail/human actually sees.
- **Quota**: representation per band sums to truth; urgency order;
  no working/stale individual cell while any exception band is
  folded; no fresh-working individual while stale is folded; done
  summary-only past 24 lanes; newest exception of each band always
  individual, oldest waiting too when the band folds; ≥10 individual
  cells per exception band with ≥40 lanes.
- **Append**: same-triage re-check-in of a folded done lane (must
  micro-stack, +2 frames, frame 0 still exact), then a new
  needs_human lane (must compact, 4 frames, frame 0 counts current).
- **Burst**: real `checkin.sh` + `main.rs` + built binary copied to
  scratch, seeded with 1,000 lanes at wall-clock now, N parallel
  jobs (⅓ new needs_human, ⅓ new working, ⅓ flips of existing lanes
  to needs/failed/blocked, unique note per job), then one drain
  check-in. Verifies every job row landed exactly once, `seq`
  contiguous + monotonic in file order, no needs_human lost, final
  frame-0 OCR = expected counts.

## Results (2026-12-20, this host: shared, under parallel load)

Byte counts and counts are exact/deterministic. Times are ranges
across the runs that day on a loaded shared host — re-measure on a
quiet host before quoting them (same caveat as BENCHMARKS.md).

| lanes | truth `!F B W D S` | render wall med | render CPU med | GIF | canvas/display | same-triage append | compaction GIF | peak RSS |
|---|---|---|---|---|---|---|---|---|
| 100 | !5 F6 B14 W42 D33 S11 | 17–71 ms | 17–18 ms | 28,680 B | 338x224 / 60 | +480 B | 28,950 B | 11.5 MB |
| 1,000 | !35 F46 B94 W524 D301 S132 | 29–76 ms | 22–25 ms | 27,753 B | 338x224 / 60 | **+533 B** | 27,769 B | 11.5 MB |
| 6,000 | !255 F241 B579 W3045 D1880 S686 | 77–113 ms | 46–47 ms | 26,948 B | 338x224 / 60 | +399 B | 26,912 B | 11.5 MB |

- Frame-0 OCR matched ground truth at every size, after the
  micro-append, and after the triage-changing compaction. Display
  is 60 cells and canvas 338x224 at all three sizes; GIF size
  *shrinks* slightly with scale (longer header label drops to
  scale-1 glyphs). Well under the 40 KB kill line.
- **Quota holds at 1,000 and 6,000**: individual cells are exactly
  needs 24 / failed 16 / blocked 14 (weighted exception-first),
  working/stale/done are summary-only with exact counts
  (1,000: needs-more x11, failed-more x30, blocked-more x80,
  stale-more x132, working-more x392, done x301). At 100 lanes all
  25 exceptions are individual, so working cells may be individual
  too (22 + summary x9) — exceptions are never the ones folded.
- **History**: 1,000 lanes x10 rows (10,000 rows, 1.17 MB JSONL)
  renders in ~42–49 ms CPU, GIF 20,975 B, latest-seq counts exact
  (`!10B0W990D0` OCR). Cost grows with history depth because every
  render/append rescans the whole JSONL (see D3).
- **Distinct agents**: 6,000 lanes / 6,000 agents renders in
  ~65–68 ms CPU vs ~46–47 ms at 37 agents (summary agent-group
  counting is linear-search per folded lane). Counts still exact.
- **Folded exception re-check-in** (1,000 lanes): a folded
  needs_human lane checking in again becomes the newest exception,
  cell identities move, append compacts instead of micro-stacking.
  Frame 0 stays exact. Correct, but it means exception re-check-ins
  at scale pay a full ~28 KB rewrite, not +~500 B.
- **Check-in CPU at 6,000 lanes** (sequential `checkin.sh`, median
  of 3): same-triage 96–112 ms CPU, new-lane (compaction) 137 ms
  CPU. See D3.

### Burst results (1,000-lane seed)

| mode | jobs | result |
|---|---|---|
| lock timeout 60 s (lock-respecting) | 24 | 24/24 rc 0, wall ~3.6–7.3 s, rows 1025/1025, seq contiguous+monotonic, final OCR exact |
| default timeout (10 s) | 48 | varies with host load: 48/48 rc 0 in 9.2 s on a quieter run; under heavier load 31/48 spooled (rc 3) and **2 rows lost** after drain, incl. a needs_human flip |
| timeout 1 s (spool-forcing) | 48/round | rc mostly 3 (spooled); **lost 0–18 of 48 per round** across observed rounds (0, 0, 0, 3, 6, 7, 12, 18), needs_human losses in most losing rounds; seq always contiguous+monotonic; no duplicates; spool file always gone after drain |

Serialized check-in throughput under burst contention is roughly
150–300 ms wall per check-in at 1,000 lanes on this host, so a
48-way burst queues past the default 10 s lock timeout whenever the
host is busy — spooling is not an edge case at this scale, it is
the expected path under load. Which makes D1 load-bearing.

## Defects found

### D1 — Spool race loses check-ins, including needs_human (FIXED v0.3)

`checkin.sh` promises lock failure "spools … never dropped" and
THREAT-MODEL.md promises it will "never silently drop an
escalation". Under a parallel burst, spooled rows are lost.

Mechanism, from `checkin.sh`: a lock-timing-out check-in appends to
`checkins.spool.jsonl` with `O_APPEND` and **no lock**. A successful
check-in, holding the main flock, reads the spool, appends its rows
to `checkins.jsonl` with seqs, then `os.remove`s the spool file.
Two windows lose rows:

1. Spool writer appends after the drainer read the spool but before
   it removes the file → row removed unread.
2. Spool writer `os.open`s the spool, drainer removes it, writer
   writes to the unlinked inode → row gone, writer still exits 3
   believing it spooled safely.

Lost rows never receive a `seq`, so seq contiguity/monotonicity
still hold — seq checks alone cannot detect this loss; only
job-level presence checks (unique notes) catch it. The final GIF
then under-counts needs_human with no error cell: frame 0 lies by
omission, which is the failure this tool exists to prevent.

Repro (intermittent per round, hence 3 rounds in the test):

```sh
python3 tests/test_stress.py            # strict: fails when a round loses rows
python3 bench_stress.py --burst-timeout 1   # single round; observed lost 18/48, 6 needs_human
```

Observed losses: 2/48 at the default 10 s timeout under load
(needs_human flip lost); 3–18/48 in losing timeout-1 rounds.
Lock-respecting bursts (timeout 60) never lost a row.

Fix (implemented v0.3, the dedicated-flock direction): spool
append and the drainer's rename-aside are mutually exclusive under
`checkins.spool.lock` in both `checkin.sh` (python `fcntl.flock`)
and the Rust core (`flock(2)`, same lock file, so the two writers
exclude each other too). Writers hold it only after failing the
main lock; the drainer holds main then spool briefly — no
lock-ordering cycle. Orphaned `checkins.spool.draining.*` files
from a crashed drainer drain first on the next check-in. A bare
rename-drain of the single spool file would **not** have been
sufficient: window 2 above (open before rename, write after
remove) still loses rows, which is why the lock, not just the
rename, is the fix. Audit of the same pattern: Rust `spool_row`
had the identical window (rename-drain, unlocked append) — fixed
the same way, with a concurrent spool/drain acceptance test.
`command.py` has no spool (lock timeout appends nothing, caller
retries), so no drain race exists there. Flowchart/arch spool
appends now take their own `*.spool.lock`; those spools still
have no drainer (manual replay — honest gap, docs/THREAT-MODEL.md).
Regression: `tests/test_stress.py` strict, 3 spool-forcing rounds
of 48 jobs, zero lost rows required.

### D2 — Same-triage append exceeds the old documented +357–498 B range (docs corrected v0.3)

Seeded 1,000-lane fleet: **+533 B** (deterministic; bench prints it
as a finding). Probes at other mixes measured +527 B (round-number
1,000) and +554 B (6,000 lanes, label `!460F407B589W2741D1803`).
The 650 B kill line (BENCHMARKS.md §4) is not breached, and the
scale test's <900 B assertion passes — but README/BENCHMARKS/POST
"+357–498 B" / "+421–498 B at 150–6,000 lanes" is false as a range.

Mechanism: append repaints the full-width header strip; a
mid-length header label still fits at scale-2 glyphs
(`len*12+38 <= 338`), and scale-2 glyphs LZW-compress worse than
the scale-1 label a 6,000-lane all-bands fleet gets (+399–421 B).
Append bytes peak at intermediate label lengths, not at max scale.

Fix (docs, v0.3): README/BENCHMARKS/POST now quote the honest
measured range **+357–554 B** (12–6,000 lanes across mixes,
+533 B seeded at 1,000), still under the 650 B kill line.
Repainting the header strip at scale 1 in append mode remains an
open optimization, not a correctness item.

### D3 — Check-in CPU at 6,000 lanes trips the 100 ms kill line on this host

BENCHMARKS.md §4 kill line: "check-in CPU exceeds 100 ms median at
≤6,000 lanes on a quiet host". Measured here at 6,000 lanes
(median of 3, CPU = user+sys of the whole `checkin.sh` tree):
same-triage 96–112 ms, new-lane compaction 137 ms. The renderer
alone is ~46–47 ms CPU at 6,000 lanes; the rest is `sh` + the
Python append (full JSONL scan for max seq) + renderer rescan.
Every check-in is O(history): deep history or many distinct agents
push it higher (history/distinct-agent numbers above).

This host is shared and was under parallel load; CPU time is
load-independent to first order but not cycle-identical to a quiet
host. Per BENCHMARKS.md's own caveat this needs a quiet-host
re-measure before the kill line is declared tripped — but the
margin is gone either way: at 6,000 lanes there is no headroom
left under 100 ms, and new-lane/compaction check-ins are over it
in every run here.

### K3 — Poison spool row wedges checkin.sh drain, drops escalation (FIXED)

A spool containing a bare `123` line (or any non-object JSON)
crashed `checkin.sh`'s drain (`r.pop` on an int): the spool was
restored, the live check-in behind it — `needs_human` included —
was never appended, and every retry hit the same poison row.
An empty agent (with a non-empty lane) also slipped through the
concatenated charset check. Fix: spool rows validate exactly like
Rust ingest (`parse_line` — object, non-empty agent/lane/status,
string note, integer `ts`/`seq` in range, no duplicate keys, line
cap); a poison row drains as a visible `error/spool` failed row
and draining continues, in both `checkin.sh` and the Rust core
(which also no longer drops a whole spool behind one invalid
UTF-8 byte). Empty agent/lane are rejected up front (exit 2).
Regression: poison-spool case in `tests/test_stress.py` (strict)
plus `spool_invalid_utf8_poisons_only_its_row` in the Rust
acceptance suite.

## Not covered

Multi-host/NFS locking (documented undefined in THREAT-MODEL.md),
macOS `flock` shim under burst, flowchart-board stress, themes at
scale (covered by `test_scale_3sec.py`), command-verb concurrency
(`command.py` has its own seq/lock and no spool; untested here), and the human
3-second claim (still NOT YET RUN, docs/THREE-SECOND-TEST.md).
