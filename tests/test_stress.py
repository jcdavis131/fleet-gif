#!/usr/bin/env python3
"""Stress test: 100 / 1,000 / 6,000-lane synthetic fleets + burst.

Runs in MICRO mode (FLEET_MICRO=1): bench_stress OCRs the coded header
and asserts the micro kill lines (append <=650B, GIF <=40KB). Human
default renders are larger by design (400px plain-word rows; measured
in tests/test_human_legibility.py) -- those bounds do not apply there.
Burst/spool/seq assertions are mode-independent and run as-is.

Covers what tests/test_scale_3sec.py does not: seeded realistic mixes
at 100/1,000/6,000 lanes with render time/CPU, GIF size, append bytes,
first-frame exact counts OCR'd from pixels vs ground truth,
exception-first quota (needs/failed never buried under working
cells), deep-history latest-wins, and concurrent check-in bursts
(parallel ./checkin.sh: seq integrity, exactly-once, no lost
needs_human) in both lock-respecting and spool-forcing modes.

SYNTHETIC fleets only (bench_stress.gen_fleet, pinned seed). Scratch
state lives in a temp dir under the repo root and is removed after.
Runtime target < ~2 min including the rustc build (skipped when
FLEET_GIF_BIN is set).

D1 (docs/STRESS.md) spool race is fixed in v0.3: spool append and
drain rename-aside serialize on checkins.spool.lock. This test
asserts the documented "never dropped" contract strictly -- no
known-defect downgrade; a lost row fails the suite.
"""
import json, os, shutil, subprocess, sys, tempfile, time
os.environ["FLEET_VERBOSE"]="1"
os.environ["FLEET_MICRO"]="1"  # micro kill lines / coded OCR (see docstring)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import bench_stress as bs

t_start = time.perf_counter()
metrics = []
workdir = tempfile.mkdtemp(prefix="fleet-stress-test-", dir=ROOT)
try:
    binp, build_s = bs.build_binary(workdir)
    metrics.append(f"build rustc -O main.rs: {build_s:.1f}s"
                   + (" (FLEET_GIF_BIN, skipped)" if build_s == 0 else ""))

    # --- seeded fleets 100 / 1,000 / 6,000 -------------------------------
    for n in (100, 1000, 6000):
        c = bs.render_case(binp, workdir, n, repeats=3)
        assert c["ocr_label"] is not None, "Pillow required for frame-0 OCR"
        assert not c["violations"], (n, c["violations"])
        assert c["display"] <= bs.DISPLAY_CAP, (n, c["display"])
        assert c["frames"] == 4, (n, c["frames"])
        assert c["append_same_triage"]["frames"] == 6, c["append_same_triage"]
        assert c["append_triage_change"]["frames"] == 4
        # Order-of-magnitude regression guard only; the 100 ms check-in
        # kill line is a quiet-host bench finding (docs/STRESS.md D3),
        # not a flaky wall/CPU assert on a shared host.
        assert c["render_cpu_ms_median"] < 1000, (n, c["render_cpu_ms_median"])
        assert c["maxrss_mb"] < 256, (n, c["maxrss_mb"])
        metrics.append(
            f"{n} lanes: render wall med {c['render_wall_ms_median']:.0f}ms "
            f"max {c['render_wall_ms_max']:.0f}ms cpu med "
            f"{c['render_cpu_ms_median']:.0f}ms gif {c['gif_bytes']}B "
            f"{c['width']}x{c['height']} display {c['display']} "
            f"append +{c['append_same_triage']['bytes_added']}B "
            f"compact {c['append_triage_change']['gif_bytes']}B "
            f"rss {c['maxrss_mb']:.1f}MB ocr {c['ocr_label']} "
            f"indiv {c['indiv_by_band']} summaries {c['summary_by_band']}")

    # --- folded exception re-check-in: identity move compacts ------------
    # A folded needs_human lane checking in again becomes the newest
    # exception, so cell identities move: append must compact (frame 0
    # stays exact) rather than micro-stack over moved cells.
    rows = bs.gen_fleet(1000)
    truth = bs.ground_truth(rows, bs.NOW)
    needs = sorted((r for r in truth["latest"].values()
                    if r["status"] == "needs_human"),
                   key=lambda r: (r["ts"], r["agent"], r["lane"]))
    assert len(needs) > 30, len(needs)  # seeded mix: exceptions fold
    folded = needs[len(needs) // 2]
    jl = os.path.join(workdir, "folded.jsonl")
    gif = os.path.join(workdir, "folded.gif")
    bs.write_jsonl(jl, rows)
    r = bs.run_timed([binp, jl, gif, str(bs.NOW)])
    assert r["rc"] == 0, r["stderr"]
    with open(jl, "a") as fh:
        fh.write(bs.json.dumps({**folded, "ts": bs.NOW + 30,
                                "seq": 1001}) + "\n")
    r = bs.run_timed([binp, "append", jl, gif, folded["agent"],
                      folded["lane"], str(bs.NOW + 30)])
    assert r["rc"] == 0, r["stderr"]
    label = bs.header_label(truth["counts"])
    ocr = bs.ocr_header(gif, label)
    assert r["stdout"].startswith("cells="), r["stdout"][:200]
    assert ocr == label, (ocr, label)
    metrics.append(f"folded needs_human re-check-in ({folded['agent']}/"
                   f"{folded['lane']}): identity move -> compaction, "
                   f"frame-0 OCR still {ocr}")

    # --- deep history: latest seq wins at 1,000 lanes x10 ----------------
    h = bs.history_case(binp, workdir, lanes=1000, depth=10)
    assert not h["violations"], h["violations"]
    assert h["display"] <= bs.DISPLAY_CAP
    metrics.append(f"history 1000x10 rows={h['rows']} "
                   f"cpu {h['cpu_ms']:.0f}ms gif {h['gif_bytes']}B "
                   f"ocr {h['ocr_label']}")

    # --- K3: poison spool rows must not wedge the drain ------------------
    # A bare `123` spool row used to crash checkin.sh's drain
    # (r.pop on an int), restore the spool, and drop the live
    # check-in behind it -- escalation included -- on every retry.
    # Poison rows now drain as visible error/spool failed rows
    # (Rust ingest parity); valid spooled rows and the live
    # needs_human behind them land, seqs contiguous.
    pd = os.path.join(workdir, "poison-spool"); os.makedirs(pd)
    shutil.copy(os.path.join(ROOT, "checkin.sh"), pd)
    shutil.copy(os.path.join(ROOT, "main.rs"), pd)
    shutil.copy(binp, os.path.join(pd, "fleet-gif"))
    os.utime(os.path.join(pd, "main.rs"), (0, 0))  # binary is newer: no rebuild
    now = int(time.time())
    with open(os.path.join(pd, "checkins.spool.jsonl"), "w") as fh:
        fh.write("123\n")                                   # bare number
        fh.write('{"agent":"","lane":"x","status":"done",'
                 f'"note":"","ts":{now}}}\n')              # empty agent
        fh.write('{"agent":"a","lane":"y","status":"blocked",'
                 f'"note":"spooled block","ts":{now},"spooled":true}}\n')
        fh.write('{"agent":"a","agent":"b","lane":"z",'
                 f'"status":"done","ts":{now}}}\n')        # duplicate key
        fh.write('{"agent":"a","lane":"w","status":"done",'
                 '"ts":true}\n')                            # bool ts
    r = subprocess.run(["./checkin.sh", "chief", "publish",
                        "needs_human", "license decision"],
                       cwd=pd, capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)
    rows = [json.loads(l) for l in
            open(os.path.join(pd, "checkins.jsonl")).read().splitlines()]
    assert [x["seq"] for x in rows] == list(range(1, 7)), rows
    assert [(x["agent"], x["lane"], x["status"]) for x in rows] == [
        ("error", "spool", "failed"), ("error", "spool", "failed"),
        ("a", "y", "blocked"), ("error", "spool", "failed"),
        ("error", "spool", "failed"),
        ("chief", "publish", "needs_human")], rows
    assert not os.path.exists(os.path.join(pd, "checkins.spool.jsonl"))
    # Empty agent/lane rejected up front, nothing appended.
    for args in (["", "lane", "working", "x"],
                 ["agent", "", "working", "x"]):
        r = subprocess.run(["./checkin.sh", *args], cwd=pd,
                           capture_output=True, text=True)
        assert r.returncode == 2 and "empty" in r.stderr, \
            (args, r.returncode, r.stderr)
    assert len(open(os.path.join(pd, "checkins.jsonl"))
               .read().splitlines()) == 6
    metrics.append("poison spool (123/empty-agent/dup-key/bool-ts): "
                   "4 error/spool rows, spooled blocked + live "
                   "needs_human landed seq 1-6; empty agent/lane rc=2")

    # --- concurrent burst, lock-respecting (generous timeout) ------------
    b = bs.burst_case(binp, workdir, jobs_n=24, seed_lanes=1000,
                      lock_timeout=60, tag="burst-locked")
    assert not b["violations"], b["violations"]
    assert b["rc_counts"] == {0: 24}, b["rc_counts"]
    assert not b["lost"] and not b["lost_needs_human"]
    metrics.append(f"burst locked 24 jobs/1000 lanes: wall {b['wall_s']:.1f}s "
                   f"rc {b['rc_counts']} rows {b['rows']}/"
                   f"{b['expected_rows']} seq contiguous+monotonic "
                   f"final OCR {b['final_ocr']}")

    # --- concurrent burst, spool-forcing (short lock timeout) ------------
    # Documented contract: lock failure spools, never drops, next
    # successful check-in drains. Asserted strictly (D1 fixed).
    # Three rounds: the race is timing-dependent, one round can pass
    # by luck while the defect is present (observed lost 0-12 of 48).
    spool_violations, spool_lost, spool_lost_needs = [], 0, 0
    for rnd in range(3):
        b = bs.burst_case(binp, workdir, jobs_n=48, seed_lanes=1000,
                          lock_timeout=1, tag=f"burst-spool-{rnd}")
        assert b["seq_contiguous"] and b["seq_monotonic"], b
        spool_violations += [f"round {rnd}: {v}" for v in b["violations"]]
        spool_lost += len(b["lost"])
        spool_lost_needs += len(b["lost_needs_human"])
        metrics.append(f"burst spool round {rnd} 48 jobs/1000 lanes "
                       f"timeout=1s: wall {b['wall_s']:.1f}s "
                       f"rc {b['rc_counts']} rows {b['rows']}/"
                       f"{b['expected_rows']} lost {len(b['lost'])} "
                       f"(needs_human {len(b['lost_needs_human'])}) "
                       f"dup {len(b['duplicated'])} "
                       f"spool_left {b['spool_left']}")
    if spool_violations:
        raise AssertionError(
            "D1 regression (docs/STRESS.md): spool burst lost "
            f"{spool_lost} rows ({spool_lost_needs} needs_human) in "
            f"3 rounds despite never-dropped contract: "
            f"{spool_violations}")

    elapsed = time.perf_counter() - t_start
    assert elapsed < 120, f"stress test took {elapsed:.0f}s (> ~2min budget)"
    print(f"test_stress PASS ({elapsed:.0f}s, strict)")
    for m in metrics:
        print(" ", m)
finally:
    shutil.rmtree(workdir, ignore_errors=True)
