#!/usr/bin/env python3
"""PTY end-to-end test for `fleet-gif-core watch`.

Spawns the real binary on a pseudo-terminal against a temp fleet
and a fake command.sh, and proves behaviourally:
  1. triage header + ACT line render, raw mode entered;
  2. j focuses the next exception (skipping fresh/done lanes);
  3. appending a check-in refreshes the view with no keypress
     (poll-mtime), and the sibling GIF is re-rendered;
  4. a -> confirm screen -> y acks via command.sh argv (no shell);
  5. c -> typed note -> Enter assigns via command.sh argv, with a
     shell-looking note passed as one inert argument;
  6. q quits cleanly, restore sequence emitted, tty mode restored.

Usage: pty_watch.py <fleet-gif-core binary> <workdir>
Prints PASS and exits 0 on success; raises (nonzero) on failure.
"""
import fcntl
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time

BIN = os.path.abspath(sys.argv[1])
WORK = os.path.abspath(sys.argv[2])
os.makedirs(WORK, exist_ok=True)
CHECKINS = os.path.join(WORK, "checkins.jsonl")
GIF = os.path.join(WORK, "fleet.gif")
COMMAND = os.path.join(WORK, "command.sh")
LOG = os.path.join(WORK, "command.log")
NOW = 1797523420

with open(CHECKINS, "w") as fh:
    fh.write('{"agent":"demo","lane":"publish","status":"needs_human",'
             '"note":"license decision","ts":%d,"seq":1}\n' % (NOW - 60))
    fh.write('{"agent":"demo","lane":"stalled","status":"working",'
             '"note":"silent lane","ts":%d,"seq":2}\n' % (NOW - 2000))
    fh.write('{"agent":"demo","lane":"curate","status":"working",'
             '"note":"training","ts":%d,"seq":3}\n' % (NOW - 30))

# Fake command.sh: records argv one-per-line, answers poll with one
# pending assign for demo/publish, ack/assign with a seq row.
with open(COMMAND, "w") as fh:
    fh.write("""#!/bin/sh
printf 'ARGV' >> "%s"
for a in "$@"; do printf '\\t%%s' "$a" >> "%s"; done
printf '\\n' >> "%s"
case "$1" in
  poll) echo '{"seq":7,"kind":"assign","from":"chief","agent":"demo","lane":"publish","note":"do it"}' ;;
  ack) echo '{"seq":8,"kind":"ack","ref":7}' ;;
  assign) echo '{"seq":9,"kind":"assign"}' ;;
esac
""" % (LOG, LOG, LOG))
os.chmod(COMMAND, 0o755)
if os.path.exists(LOG):
    os.remove(LOG)


def read_until(master, needle, timeout=10.0):
    buf = b""
    deadline = time.time() + timeout
    while needle not in buf:
        remaining = deadline - time.time()
        if remaining <= 0:
            raise AssertionError(f"timeout waiting for {needle!r}; got {buf!r}")
        ready, _, _ = select.select([master], [], [], remaining)
        if not ready:
            raise AssertionError(f"timeout waiting for {needle!r}; got {buf!r}")
        try:
            chunk = os.read(master, 65536)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    return buf


def drain(master, seconds=0.4):
    buf = b""
    deadline = time.time() + seconds
    while time.time() < deadline:
        ready, _, _ = select.select([master], [], [], 0.1)
        if ready:
            try:
                buf += os.read(master, 65536)
            except OSError:
                break
    return buf


def main():
    master, slave = pty.openpty()
    # 100x30 terminal so frames are not clamped to the fallback.
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    before = termios.tcgetattr(slave)[3]
    assert before & termios.ICANON and before & termios.ECHO

    proc = subprocess.Popen(
        [BIN, "watch", CHECKINS, "--out", GIF, "--command-sh", COMMAND,
         "--from", "chief", "--now", str(NOW), "--interval-ms", "100"],
        stdin=slave, stdout=slave, stderr=slave, close_fds=True,
    )
    os.close(slave)
    try:
        banner = read_until(master, b"ACT demo/publish needs_human")
        assert b"\x1b[?1049h" in banner, "alt screen entered"
        assert b"ALERT" in banner and b"NEEDS YOU 1" in banner, f"triage header: {banner!r}"
        during = termios.tcgetattr(master)[3]
        assert not (during & termios.ICANON), "raw mode: ICANON off"
        assert not (during & termios.ECHO), "raw mode: ECHO off"
        assert os.path.getsize(GIF) > 0, "watch rendered sibling GIF"

        # j focuses the next exception (stale), skipping fresh lanes.
        drain(master)
        os.write(master, b"j")
        moved = read_until(master, b"> S stale")
        assert b"demo/stalled" in moved, f"exception focus: {moved!r}"

        # File change refreshes with no keypress: new failure appears.
        drain(master)
        with open(CHECKINS, "a") as fh:
            fh.write('{"agent":"demo","lane":"predict","status":"failed",'
                     '"note":"dead end","ts":%d,"seq":4}\n' % (NOW - 10))
        refreshed = read_until(master, b"FAILED 1")
        assert b"demo/predict" in refreshed, f"poll refresh: {refreshed!r}"

        # g back to top exception, a polls + confirm, y acks.
        drain(master)
        os.write(master, b"g")
        drain(master)
        os.write(master, b"a")
        confirm = read_until(master, b"ack seq 7")
        assert b"self-asserted" in confirm, f"confirm warns identity: {confirm!r}"
        os.write(master, b"y")
        read_until(master, b"acked seq 7")

        # c assign prompt: shell-looking note is one inert argv.
        drain(master)
        os.write(master, b"c")
        read_until(master, b"assign demo/publish note>")
        os.write(master, b"retry $(touch pwn) now\r")
        read_until(master, b"assigned seq 9")
        assert not os.path.exists(os.path.join(WORK, "pwn")), "note never executed"
        assert not os.path.exists("pwn"), "note never executed (cwd)"

        with open(LOG) as fh:
            log = fh.read()
        assert "ARGV\tpoll\t--agent\tdemo\t--lane\tpublish" in log, log
        assert "ARGV\tack\t--seq\t7\t--from\tdemo" in log, log
        assert "retry $(touch pwn) now" in log, f"note as single argv: {log!r}"
        assert "\t--from\tchief\t--agent\tdemo\t--lane\tpublish\t--note\t" in log, log

        os.write(master, b"q")
        tail = read_until(master, b"watch:")
        assert b"\x1b[?25h" in tail, "cursor restored"
        assert b"\x1b[?1049l" in tail, "alt screen left"
        rc = proc.wait(timeout=10)
        assert rc == 0, f"clean exit on q, got {rc}"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    after = termios.tcgetattr(master)[3]
    assert after & termios.ICANON, "ICANON restored after exit"
    assert after & termios.ECHO, "ECHO restored after exit"
    os.close(master)
    print("PASS pty_watch: header, exception focus, poll refresh, "
          "ack/assign argv, q quit, tty restored")


if __name__ == "__main__":
    main()
