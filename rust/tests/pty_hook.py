#!/usr/bin/env python3
"""PTY end-to-end test for the --keys terminal hook.

Spawns the real binary on a pseudo-terminal and proves, behaviourally:
  1. `stty -g` capture works (stdin inherited) — raw mode is entered
     *and* the saved mode exists to restore;
  2. `j` moves the cursor and redraws;
  3. Ctrl-C (0x03, no SIGINT in raw mode) quits cleanly, exit 0;
  4. the restore sequence is emitted and the tty mode (ICANON/ECHO)
     is back to what it was before the session;
  5. the --state file round-trips the final cursor.

Usage: pty_hook.py <fleet-gif-core binary> <workdir>
Prints PASS and exits 0 on success; raises (nonzero) on any failure.
"""
import os
import pty
import select
import subprocess
import sys
import termios
import time

BIN = os.path.abspath(sys.argv[1])
WORK = os.path.abspath(sys.argv[2])
os.makedirs(WORK, exist_ok=True)
OUT_GIF = os.path.join(WORK, "pty.gif")
STATE = os.path.join(WORK, "pty.state")
if os.path.exists(STATE):
    os.remove(STATE)


def read_until(master, needle, timeout=10.0):
    """Read from the PTY master until `needle` (bytes) appears."""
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


def tty_flags(fd):
    attrs = termios.tcgetattr(fd)
    return attrs[3]  # lflag


def main():
    master, slave = pty.openpty()
    before = tty_flags(slave)
    assert before & termios.ICANON, "pty should start canonical"
    assert before & termios.ECHO, "pty should start with echo"

    proc = subprocess.Popen(
        [BIN, "--demo", OUT_GIF, "--keys", "--state", STATE],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    try:
        banner = read_until(master, b"keys:")
        assert b"\x1b[?1049h" in banner, f"alt screen entered: {banner!r}"
        assert b"cursor=0" in banner, f"initial cursor: {banner!r}"

        # Raw mode really entered on this tty (proves stty ran against
        # the inherited stdin, not a null stdin).
        during = tty_flags(master)
        assert not (during & termios.ICANON), "raw mode: ICANON off"
        assert not (during & termios.ECHO), "raw mode: ECHO off"

        # j moves and redraws without needing Enter (raw, byte-wise).
        os.write(master, b"j")
        moved = read_until(master, b"cursor=1")
        assert b"gif=" in moved, f"redraw after j: {moved!r}"

        # Ctrl-C quits: raw mode generates no SIGINT, so the byte
        # itself must end the session cleanly.
        os.write(master, b"\x03")
        tail = read_until(master, b"hook state")
        assert b"\x1b[?25h" in tail, f"cursor restored: {tail!r}"
        assert b"\x1b[?1049l" in tail, f"alt screen left: {tail!r}"
        rc = proc.wait(timeout=10)
        assert rc == 0, f"clean exit on Ctrl-C, got {rc}"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    # Terminal mode restored exactly (the saved stty state was applied
    # to the inherited stdin). Before the stdin-inherit fix, `stty -g`
    # captured nothing and the tty stayed raw after exit.
    after = tty_flags(master)
    assert after & termios.ICANON, "ICANON restored after exit"
    assert after & termios.ECHO, "ECHO restored after exit"
    os.close(master)

    with open(STATE) as fh:
        state = fh.read()
    assert "cursor=1" in state, f"state file round-trip: {state!r}"
    assert os.path.getsize(OUT_GIF) > 0, "gif written"
    print("PASS pty_hook: raw enter, j move, Ctrl-C quit, tty restored")


if __name__ == "__main__":
    main()
