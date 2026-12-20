#!/usr/bin/env python3
"""fleet-gif command verbs: assign/ack/redirect/kill (docs/COMMANDS.md).

Append-only commands.jsonl beside checkins.jsonl. Single trusted host,
self-asserted identity (docs/THREAT-MODEL.md): no auth, no signatures.
SPOOFING: any local writer can forge --from, issue assign/redirect/kill
as anyone, and ack as the target. Ack-by-target guards accidents and
cross-lane mistakes, NOT adversaries. Never expose commands.jsonl to
untrusted writers; never treat a row as proof of who sent it.
Notes are inert data -- this module never runs a shell or external process.
kill = cooperative stop request the target polls for and acks; it does
not signal, stop, or otherwise touch any process.
"""
import argparse, json, os, re, sys, time, uuid
try:
    import fcntl
except ImportError:  # Windows: no fcntl; msvcrt byte-range lock, flock shape
    import msvcrt as _msvcrt

    class _FcntlShim:
        """flock(fd, op) over msvcrt.locking: locks byte 0 of the lock
        file (overlaps the Rust core's whole-file LockFileEx, so the
        writers still exclude each other). Contention raises
        BlockingIOError, the same signal the POSIX call sites catch;
        a blocking LOCK_EX retries until taken; LOCK_UN never raises
        (closing the handle releases the lock regardless)."""
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

        @staticmethod
        def flock(fd, op):
            raw = fd.fileno() if hasattr(fd, "fileno") else fd
            os.lseek(raw, 0, os.SEEK_SET)
            if op & _FcntlShim.LOCK_UN:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                return
            while True:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_NBLCK, 1)
                    return
                except OSError as exc:
                    if op & _FcntlShim.LOCK_NB:
                        raise BlockingIOError(
                            "lock held by another process") from exc
                    time.sleep(0.02)

    fcntl = _FcntlShim()

def _fsync_dir(path):
    """Directory fsync: makes a new directory entry durable. POSIX
    only -- Windows cannot open a directory handle, so this is
    best-effort there (the file itself is already fsynced)."""
    try:
        dfd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)

KINDS = ("assign", "redirect", "kill")          # ack is the consume verb
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$")
IDEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
KEYS = {"v", "seq", "id", "kind", "from", "agent", "lane", "to_lane",
        "note", "ref", "ts", "expires_at"}
MAX_TTL, SKEW = 7 * 86400, 300
# seq/ref cap = JS Number.MAX_SAFE_INTEGER: every consumer (incl. JS)
# reads seq exactly; a forged near-2**63 seq cannot overflow the next
# append or lose precision downstream. At the cap, appends fail loud.
MAX_SEQ = 2**53 - 1
KNOWN_FRESH = 3600  # --require-known: newest check-in <=1h old (stale line)


class CommandError(Exception):
    def __init__(self, msg, code=2):
        super().__init__(msg); self.code = code


def _name(v, field):
    if not isinstance(v, str) or not NAME.match(v) or ".." in v or "//" in v \
            or v.endswith(("/", ".")):
        raise CommandError(f"bad {field}: {v!r} ([A-Za-z0-9._/-], <=64, no ..)")
    return v


def _note(v, required=True):
    if not isinstance(v, str) or len(v) > 1024 or (required and not v.strip()) \
            or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise CommandError("bad note: 1..1024 chars, no control chars")
    return v


def _int(v, field, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise CommandError(f"bad {field}: {v!r}")
    return v


def _loads_strict(line):
    """json.loads, but duplicate object keys are corrupt, not last-wins
    ({"kind":"assign","kind":"kill"} must never parse as either)."""
    def hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {k!r}")
            obj[k] = v
        return obj
    return json.loads(line, object_pairs_hook=hook)


def _validate_row(r, now):
    """Strict schema; any deviation is corrupt state -> fail closed."""
    bad = lambda m: (_ for _ in ()).throw(CommandError(f"corrupt row: {m}", 4))
    def vint(v, field, lo, hi):  # _int, but corrupt-state code 4
        try: return _int(v, field, lo, hi)
        except CommandError as e: bad(str(e))
    # v type-strict: True == 1 and 1.0 == 1 in Python; neither is v1.
    if not isinstance(r, dict) or set(r) != KEYS \
            or type(r["v"]) is not int or r["v"] != 1:
        bad(f"keys/version {sorted(r) if isinstance(r, dict) else type(r)}")
    vint(r["seq"], "seq", 1, MAX_SEQ)
    if not isinstance(r["id"], str) or not IDEM.match(r["id"]):
        bad("id")
    if r["kind"] not in KINDS + ("ack",):
        bad(f"kind {r['kind']!r}")
    for f in ("from", "agent", "lane"):
        try: _name(r[f], f)
        except CommandError: bad(f)
    if r["to_lane"] is not None:
        try: _name(r["to_lane"], "to_lane")
        except CommandError: bad("to_lane")
        if r["kind"] != "redirect":
            bad("to_lane only on redirect")
    try: _note(r["note"], required=r["kind"] in ("assign", "redirect"))
    except CommandError: bad("note")
    vint(r["ts"], "ts", 1, 2**63 - 1)
    if r["ts"] > now + SKEW:
        bad(f"ts {r['ts']} > now+{SKEW} (clock skew?)")
    if r["kind"] == "ack":
        vint(r["ref"], "ref", 1, MAX_SEQ)
        if r["expires_at"] is not None or r["to_lane"] is not None:
            bad("ack expires_at/to_lane must be null")
    else:
        if r["ref"] is not None:
            bad("ref only on ack")
        vint(r["expires_at"], "expires_at", 1, 2**63 - 1)
        if not r["ts"] < r["expires_at"] <= r["ts"] + MAX_TTL:
            bad("expires_at outside ts+1..ts+7d")
    return r


def read_rows(path, now=None):
    """Validated rows sorted by seq. Identical replayed lines dedupe
    (first wins); same seq/id with different content, malformed lines,
    and acks not from the target agent are corrupt -> raise."""
    now = int(time.time()) if now is None else now
    if os.path.islink(path):
        raise CommandError(f"refusing symlink: {path}", 4)
    if not os.path.exists(path):
        return []
    by_seq, by_id = {}, {}
    with open(path, encoding="utf-8", errors="strict") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                raise CommandError(f"corrupt: blank line {n}", 4)
            try:
                r = _validate_row(_loads_strict(line), now)
            except CommandError:
                raise
            except Exception as e:
                raise CommandError(f"corrupt line {n}: {e}", 4)
            for key, table in ((r["seq"], by_seq), (r["id"], by_id)):
                if key in table and table[key] != r:
                    raise CommandError(
                        f"corrupt: duplicate {'seq' if table is by_seq else 'id'}"
                        f" {key!r} with different content (line {n})", 4)
            by_seq[r["seq"]] = by_id[r["id"]] = r
    rows = [by_seq[s] for s in sorted(by_seq)]
    for r in rows:  # an ack in the file must be by the command's target
        if r["kind"] == "ack":
            orig = by_seq.get(r["ref"])
            if orig is None or orig["kind"] == "ack" \
                    or r["from"] != orig["agent"] or r["agent"] != orig["agent"] \
                    or r["lane"] != orig["lane"]:
                raise CommandError(f"corrupt: ack seq {r['seq']} not by target"
                                   f" of ref {r['ref']}", 4)
    return rows


def _locked(path, timeout=10.0):
    if os.path.islink(path):
        raise CommandError(f"refusing symlink: {path}", 4)
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        raise CommandError(f"no such directory: {parent}", 4)
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise CommandError("lock timeout; nothing appended", 3)
            time.sleep(0.02)


def _write_row(path, row, rows, now):
    """Caller holds the lock and passes validated rows: seq=max+1, one
    O_APPEND write, fsync file + directory. Check-and-append under one
    lock hold is what makes idempotency/ack races impossible."""
    if rows and rows[-1]["seq"] >= MAX_SEQ:
        raise CommandError(f"seq space exhausted at {MAX_SEQ}; nothing"
                           " appended -- archive/rotate commands.jsonl"
                           " (start a fresh log) to issue more", 4)
    row = dict(row, seq=(rows[-1]["seq"] + 1 if rows else 1))
    _validate_row(row, now)
    line = (json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n").encode()
    out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        if os.write(out, line) != len(line):
            raise CommandError("short write; row may be torn, check file", 4)
        os.fsync(out)
    finally:
        os.close(out)
    _fsync_dir(os.path.dirname(os.path.abspath(path)))
    return row


def _payload(r):
    return {k: r[k] for k in ("kind", "from", "agent", "lane", "to_lane",
                               "note", "ref")}


def _known(checkins, agent, lane, now):
    """Opt-in strict mode: target checked in as agent+lane FRESH --
    newest matching check-in ts within KNOWN_FRESH seconds of now
    (and not >SKEW in the future). A lane seen once long ago is not
    known-running; stale/unknown is refused, never silently issued.
    Caller (issue) holds the commands lock, so this read is at the
    append decision, not a stale pre-lock snapshot. Rows with bad or
    duplicate-key JSON, or non-int ts, never count as evidence."""
    if not checkins or not os.path.exists(checkins):
        raise CommandError(f"--require-known: no checkins file {checkins!r}", 4)
    newest = None
    try:
        with open(checkins, encoding="utf-8", errors="strict") as fh:
            for line in fh:
                try: r = _loads_strict(line)
                except Exception: continue
                if isinstance(r, dict) and r.get("agent") == agent \
                        and r.get("lane") == lane \
                        and type(r.get("ts")) is int:
                    newest = r["ts"] if newest is None else max(newest, r["ts"])
    except (OSError, UnicodeDecodeError) as e:
        raise CommandError(f"--require-known: cannot read checkins: {e}", 4)
    if newest is None:
        raise CommandError(f"unknown target {agent}/{lane}: no such check-in", 4)
    if newest > now + SKEW or now - newest > KNOWN_FRESH:
        raise CommandError(
            f"stale target {agent}/{lane}: newest check-in ts {newest} is"
            f" not within {KNOWN_FRESH}s of now {now}; refusing"
            " --require-known issue (target may be gone; re-check-in first)", 4)


def issue(path, kind, sender, agent, lane, note="", ttl=3600, idem=None,
          to_lane=None, now=None, require_known=False, checkins=None):
    """Append assign/redirect/kill. Same id + same payload while the
    original is still pending = replay of the original row (no append;
    safe retry). Same id + different payload = conflict. Replay AFTER
    the original was acked or expired is an explicit error, never a
    silent success: the command will not be (re)delivered by poll, so
    returning the dead row would lie -- re-issue under a NEW --id for
    a new delivery. --require-known is checked under the lock, fresh,
    at the append decision (replays append nothing, so skip it)."""
    now = int(time.time()) if now is None else _int(now, "now", 1, 2**63 - 1)
    if kind not in KINDS:
        raise CommandError(f"bad kind {kind!r}")
    _name(sender, "from"); _name(agent, "agent"); _name(lane, "lane")
    if to_lane is not None:
        if kind != "redirect":
            raise CommandError("to_lane only on redirect")
        _name(to_lane, "to_lane")
    _note(note, required=kind in ("assign", "redirect"))
    _int(ttl, "ttl", 1, MAX_TTL)
    idem = idem or uuid.uuid4().hex
    if not IDEM.match(idem):
        raise CommandError(f"bad id: {idem!r}")
    row = {"v": 1, "id": idem, "kind": kind, "from": sender, "agent": agent,
           "lane": lane, "to_lane": to_lane, "note": note, "ref": None,
           "ts": now, "expires_at": now + ttl}
    fd = _locked(path)
    try:
        rows = read_rows(path, now)
        acked = {r["ref"] for r in rows if r["kind"] == "ack"}
        for r in rows:
            if r["id"] == idem:
                if _payload(r) != _payload(row):
                    raise CommandError(f"id {idem!r} already used for a"
                                       " different command", 4)
                if r["seq"] in acked:
                    raise CommandError(
                        f"id {idem!r} (seq {r['seq']}) already acked;"
                        " replay would not be redelivered -- re-issue"
                        " with a new --id for a new delivery", 4)
                if now >= r["expires_at"]:
                    raise CommandError(
                        f"id {idem!r} (seq {r['seq']}) expired at"
                        f" {r['expires_at']}; replay would not be"
                        " redelivered -- re-issue with a new --id for a"
                        " new delivery", 4)
                return r
        if require_known:  # under lock + fresh: read at append decision
            _known(checkins or os.path.join(os.path.dirname(
                os.path.abspath(path)), "checkins.jsonl"), agent, lane, now)
        return _write_row(path, row, rows, now)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)


def ack(path, ref, sender, lane=None, note="", idem=None, now=None):
    """Consume one command. Only its target agent may ack. Re-acking an
    already-acked command returns the original ack (idempotent)."""
    now = int(time.time()) if now is None else _int(now, "now", 1, 2**63 - 1)
    _name(sender, "from"); _int(ref, "ref", 1, MAX_SEQ)
    if lane is not None: _name(lane, "lane")
    _note(note, required=False)
    idem = idem or uuid.uuid4().hex
    if not IDEM.match(idem):
        raise CommandError(f"bad id: {idem!r}")
    fd = _locked(path)
    try:
        rows = read_rows(path, now)
        orig = next((r for r in rows if r["seq"] == ref), None)
        if orig is None:
            raise CommandError(f"unknown seq {ref}", 4)
        if orig["kind"] == "ack":
            raise CommandError(f"seq {ref} is an ack, not a command", 4)
        if sender != orig["agent"]:
            raise CommandError(f"only target {orig['agent']!r} may ack"
                               f" seq {ref}, not {sender!r}", 4)
        if lane is not None and lane != orig["lane"]:
            raise CommandError(f"lane {lane!r} != command lane {orig['lane']!r}", 4)
        for r in rows:
            if r["kind"] == "ack" and r["ref"] == ref:
                return r                      # duplicate ack: no append
            if r["id"] == idem:
                raise CommandError(f"id {idem!r} already used", 4)
        if now >= orig["expires_at"]:
            raise CommandError(f"seq {ref} expired at {orig['expires_at']}", 4)
        row = {"v": 1, "id": idem, "kind": "ack", "from": sender,
               "agent": orig["agent"], "lane": orig["lane"], "to_lane": None,
               "note": note, "ref": ref, "ts": now, "expires_at": None}
        return _write_row(path, row, rows, now)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)


def poll(path, agent, lane=None, after=0, now=None):
    """Pending commands for agent: unacked, unexpired, seq > after, in
    seq order. Read-only -- polling never consumes (at-least-once);
    ack(seq) is the consume. Re-poll returns the same rows until ack."""
    now = int(time.time()) if now is None else _int(now, "now", 1, 2**63 - 1)
    _name(agent, "agent")
    if lane is not None: _name(lane, "lane")
    _int(after, "after", 0, MAX_SEQ)
    rows = read_rows(path, now)
    acked = {r["ref"] for r in rows if r["kind"] == "ack"}
    return [r for r in rows if r["kind"] in KINDS and r["agent"] == agent
            and (lane is None or r["lane"] == lane) and r["seq"] > after
            and r["seq"] not in acked and now < r["expires_at"]]


def status(path, seq, now=None):
    now = int(time.time()) if now is None else _int(now, "now", 1, 2**63 - 1)
    _int(seq, "seq", 1, MAX_SEQ)
    rows = read_rows(path, now)
    orig = next((r for r in rows if r["seq"] == seq), None)
    if orig is None:
        return {"seq": seq, "state": "unknown"}
    if orig["kind"] == "ack":
        return {"seq": seq, "state": "ack", "ref": orig["ref"]}
    a = next((r for r in rows if r["kind"] == "ack" and r["ref"] == seq), None)
    if a:
        return {"seq": seq, "state": "acked", "ack_seq": a["seq"],
                "acked_by": a["from"], "acked_at": a["ts"]}
    if now >= orig["expires_at"]:
        return {"seq": seq, "state": "expired", "expires_at": orig["expires_at"]}
    return {"seq": seq, "state": "pending", "expires_at": orig["expires_at"]}


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser(prog="command.py", description=__doc__)
    p.add_argument("--file", default=os.path.join(here, "commands.jsonl"),
                   help="commands.jsonl path (default: beside command.py)")
    p.add_argument("--now", type=int, help="epoch seconds (tests/replay)")
    sub = p.add_subparsers(dest="verb", required=True)
    for verb in KINDS:
        s = sub.add_parser(verb)
        s.add_argument("--from", dest="sender", required=True)
        s.add_argument("--agent", required=True, help="target agent")
        s.add_argument("--lane", required=True, help="target lane")
        s.add_argument("--note", default="", required=verb != "kill")
        s.add_argument("--ttl", type=int, default=3600,
                       help="seconds until expiry, 1..604800 (default 3600)")
        s.add_argument("--id", dest="idem", help="idempotency key")
        s.add_argument("--require-known", action="store_true",
                       help="target agent+lane must have a fresh (<=1h)"
                            " check-in; checked under lock")
        s.add_argument("--checkins", help="checkins.jsonl for --require-known")
        if verb == "redirect":
            s.add_argument("--to-lane")
    s = sub.add_parser("ack")
    s.add_argument("--seq", type=int, required=True)
    s.add_argument("--from", dest="sender", required=True, help="target agent")
    s.add_argument("--lane"); s.add_argument("--note", default="")
    s.add_argument("--id", dest="idem")
    s = sub.add_parser("poll")
    s.add_argument("--agent", required=True); s.add_argument("--lane")
    s.add_argument("--after", type=int, default=0)
    s = sub.add_parser("status"); s.add_argument("--seq", type=int, required=True)
    a = p.parse_args(argv)
    try:
        if a.verb in KINDS:
            out = [issue(a.file, a.verb, a.sender, a.agent, a.lane, a.note,
                         ttl=a.ttl, idem=a.idem, now=a.now,
                         to_lane=getattr(a, "to_lane", None),
                         require_known=a.require_known, checkins=a.checkins)]
        elif a.verb == "ack":
            out = [ack(a.file, a.seq, a.sender, lane=a.lane, note=a.note,
                       idem=a.idem, now=a.now)]
        elif a.verb == "poll":
            out = poll(a.file, a.agent, lane=a.lane, after=a.after, now=a.now)
        else:
            out = [status(a.file, a.seq, now=a.now)]
    except CommandError as e:
        print(f"error: {e}", file=sys.stderr); return e.code
    for r in out:
        print(json.dumps(r, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
