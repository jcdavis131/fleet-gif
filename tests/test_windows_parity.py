#!/usr/bin/env python3
"""Windows parity (v0.4): every Python module imports and locks on
native Windows, not just POSIX.

Hermetic + cross-platform by design: this file runs in the Windows
CI job AND on Linux/macOS, so a regression in either locking path
(fcntl flock / msvcrt byte-range shim) fails somewhere. Covers:
module imports (the old top-level `import fcntl` failure), lock
contention across processes via each module's flock shim, command
issue/ack, sync sign/verify (lseek+read, dir-fsync best-effort),
flowchart mobile render + stacked update, webhook state lock.
Rust check-in append/spool/drain parity is in
rust/tests/acceptance.rs (cli_* tests, no longer cfg(unix)).
"""
import json, os, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "integrations"))

import arch_fleet  # noqa: F401  (import itself is the Windows test)
import codec  # noqa: F401
import command
import flowchart as fc
import micro  # noqa: F401
import sync as S
import webhook

for mod in (arch_fleet, command, fc, micro, S, webhook):
    assert hasattr(mod.fcntl, "flock"), mod.__name__
    assert mod.fcntl.LOCK_EX and mod.fcntl.LOCK_NB and mod.fcntl.LOCK_UN


def lock_contention(td):
    """A child process holding the lock must make a nonblocking
    attempt in this process raise BlockingIOError, on both the
    fcntl and msvcrt paths; after the child exits it succeeds."""
    lock_path = os.path.join(td, "probe.lock")
    child = subprocess.Popen(
        [sys.executable, "-c",
         "import os, sys, time; sys.path.insert(0, %r);"
         "import command;"
         "fd = os.open(%r, os.O_RDWR | os.O_CREAT, 0o644);"
         "command.fcntl.flock(fd, command.fcntl.LOCK_EX);"
         "print('locked', flush=True); time.sleep(30)"
         % (ROOT, lock_path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "locked"
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            try:
                command.fcntl.flock(
                    fd, command.fcntl.LOCK_EX | command.fcntl.LOCK_NB)
                raise AssertionError("second lock succeeded while held")
            except BlockingIOError:
                pass  # contention signal both paths must raise
        finally:
            os.close(fd)
    finally:
        child.terminate()
        child.wait(timeout=10)
    # Released: blocking lock + explicit unlock both work.
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        command.fcntl.flock(fd, command.fcntl.LOCK_EX)
        command.fcntl.flock(fd, command.fcntl.LOCK_UN)
    finally:
        os.close(fd)


def command_roundtrip(td):
    path = os.path.join(td, "commands.jsonl")
    row = command.issue(path, "assign", "chief", "worker-1", "ingest",
                        note="shard 3", idem="win-1")
    assert row["seq"] == 1
    pending = command.poll(path, "worker-1")
    assert [r["seq"] for r in pending] == [1], pending
    ack = command.ack(path, 1, "worker-1", idem="win-ack-1")
    assert ack["seq"] == 2
    assert command.poll(path, "worker-1") == []


def sync_roundtrip(td):
    key = bytes.fromhex("11" * 32)
    seg_dir = os.path.join(td, "segments")
    r1 = S.sign(seg_dir, "host-a", key, "worker-1", "ingest",
                "working", "shard 3", ts=1_800_000_000)
    r2 = S.sign(seg_dir, "host-a", key, "worker-1", "ingest",
                "done", "2100 labels", ts=1_800_000_060)
    rows = S.verify_segment(os.path.join(seg_dir, "host-a.jsonl"),
                            key, now=1_800_000_060)
    assert rows == [r1, r2]


def flowchart_roundtrip(td):
    spec = json.load(open(os.path.join(
        ROOT, "examples", "flowchart.spec.json")))
    out = os.path.join(td, "board.gif")
    (w, _h), counts, _ = fc.render(spec, out, mobile=True, width=360)
    assert w == 360 and counts["needs_human"] == 1
    fc.stack_update(spec, out, "cur", "done", "87")
    from PIL import Image
    im = Image.open(out)
    assert im.n_frames == 3 and im.size[0] == 360


def webhook_lock(td):
    state = os.path.join(td, "state.json")
    with webhook._state_lock(state):
        pass
    assert os.path.exists(state + ".lock")


def main():
    with tempfile.TemporaryDirectory() as td:
        lock_contention(td)
        command_roundtrip(td)
        sync_roundtrip(td)
        flowchart_roundtrip(td)
        webhook_lock(td)
    print("test_windows_parity PASS imports+lock contention+command/"
          "sync/flowchart/webhook roundtrips (platform=%s)" % sys.platform)


if __name__ == "__main__":
    main()
