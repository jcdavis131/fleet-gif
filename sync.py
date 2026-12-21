#!/usr/bin/env python3
"""fleet-gif multi-host sync: signed append-only segments (docs/SYNC.md).

Each host appends only to its own segment file (<host>.jsonl). Every
record carries a per-host hash chain (prev_hash) and an HMAC-SHA256
signature under a shared secret. Merge is the union of verified
segments in deterministic (ts, host, host_seq) order; latest row per
agent+lane wins for triage. Merged output renumbers `seq` 1..N in
merge order (the per-host seq is kept as `host_seq`): every consumer
(grid, badge, Rust core, watch) treats `seq` as the latest-wins
authority, so emitting per-host seqs would let a busy host's old
`done` (seq 100) bury another host's newer `needs_human` (seq 1).

HONEST LIMIT: HMAC with a shared secret proves "some holder of the
secret signed this", never "this host signed this". Any key holder can
forge any host/agent. This is tamper/forgery evidence against
non-holders plus fork/replay detection -- not public-key identity.
Python stdlib has no Ed25519; docs/SYNC.md gives the v2 upgrade path.

Synced content is inert data: this module never runs a shell or any
external process, however shell-like a note looks. No network: file
transport (git/rsync/Syncthing/shared folder) is the operator's job.
"""
import argparse, hashlib, hmac, json, os, re, secrets, stat
import sys, tempfile, time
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

ALG = "hmac-sha256"
GENESIS = "0" * 64
HOST = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")       # also the filename
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")  # agent/lane
HEX64 = re.compile(r"^[0-9a-f]{64}$")
STATUSES = ("working", "done", "blocked", "failed", "needs_human", "expired")
KEYS = {"v", "alg", "host", "seq", "ts", "agent", "lane", "status",
        "note", "prev_hash", "hash", "sig"}
PAYLOAD_KEYS = KEYS - {"hash", "sig"}
MAX_SEQ = 2**53 - 1          # JS Number.MAX_SAFE_INTEGER, as command.py
MAX_TS = 4102444800          # 2100-01-01 UTC
MAX_NOTE, MAX_LINE = 512, 4096
MAX_SEGMENT_BYTES, MAX_SEGMENT_ROWS = 32 * 1024 * 1024, 200_000
MAX_MERGE_ROWS = 600_000
DEFAULT_SKEW = 300           # future-ts allowance, seconds
KEY_BYTES = 32
ENV_KEY = "FLEET_GIF_SYNC_KEY_HEX"


class SyncError(Exception):
    """code: 2 validation/usage, 3 lock, 4 corrupt/forged/fork state."""
    def __init__(self, msg, code=2):
        super().__init__(msg); self.code = code


def _bad(msg):
    raise SyncError(f"corrupt segment: {msg}", 4)


def _host(v):
    if not isinstance(v, str) or not HOST.match(v):
        raise SyncError(f"bad host: {v!r} ([a-z0-9-], <=63, lowercase)")
    return v


def _name(v, field):
    if not isinstance(v, str) or not NAME.match(v) or ".." in v \
            or v.endswith("."):
        raise SyncError(f"bad {field}: {v!r} ([A-Za-z0-9._-], <=64, no ..)")
    return v


def _status(v):
    if v == "needs-human":
        v = "needs_human"
    if v not in STATUSES:
        raise SyncError(f"bad status: {v!r} (one of {', '.join(STATUSES)})")
    return v


# Bidi controls (Trojan-Source class): a note must not be able to
# reorder how a terminal/badge renders the text around it.
BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
                 "\u2066\u2067\u2068\u2069")


def _note(v):
    if not isinstance(v, str) or len(v) > MAX_NOTE or any(
            ord(c) < 32 or 127 <= ord(c) <= 159 or c in BIDI for c in v):
        raise SyncError(f"bad note: <= {MAX_NOTE} chars, no C0/C1 "
                        "control or bidi-control chars")
    return v


def _int(v, field, lo, hi):
    if type(v) is not int or not lo <= v <= hi:   # bool/float are not int
        raise SyncError(f"bad {field}: {v!r}")
    return v


# ---- keys ---------------------------------------------------------------

def fingerprint(key):
    """Public identifier for a key; safe to print/log. Not the key."""
    return hashlib.sha256(key).hexdigest()[:16]


def keygen(path):
    """Write a fresh 256-bit secret as hex, mode 0600, never overwrite.
    Returns the fingerprint; the secret itself is never printed."""
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        raise SyncError(f"keygen: parent dir does not exist: {parent}")
    key = secrets.token_bytes(KEY_BYTES)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise SyncError(f"keygen: refusing to overwrite {path} "
                        "(rotation = new file + new host id, docs/SYNC.md)")
    except OSError as e:
        raise SyncError(f"keygen: {e}")
    try:
        os.write(fd, (key.hex() + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    return fingerprint(key)


def load_key(key_file=None):
    """Key from --key-file, else $FLEET_GIF_SYNC_KEY_HEX. Returns
    (key_bytes, warning_or_None). A group/world-readable key file warns
    but proceeds (the synthetic demo key in examples/sync/ needs this);
    keygen always writes 0600."""
    warning = None
    if key_file:
        try:
            st = os.stat(key_file)
        except OSError as e:
            raise SyncError(f"key file: {e}")
        if not stat.S_ISREG(st.st_mode):
            raise SyncError("key file: not a regular file")
        if st.st_mode & 0o077:
            warning = (f"key file {key_file} is group/world-readable "
                       f"(mode {oct(st.st_mode & 0o777)}); chmod 600 it")
        with open(key_file, encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = os.environ.get(ENV_KEY, "")
        if not text:
            raise SyncError(f"no key: pass --key-file or set {ENV_KEY}")
    text = text.strip().lower()
    if not HEX64.match(text):
        raise SyncError(f"bad key: want {KEY_BYTES * 2} lowercase hex chars "
                        f"({KEY_BYTES} bytes); make one with keygen")
    return bytes.fromhex(text), warning


# ---- record signing / verification --------------------------------------

def _canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("utf-8")


def _record_hash(payload):
    return hashlib.sha256(b"fleet-gif-sync-v1\x00"
                          + _canonical(payload)).hexdigest()


def _record_sig(key, record_hash):
    return hmac.new(key, b"fleet-gif-sync-v1-sig\x00"
                    + bytes.fromhex(record_hash), hashlib.sha256).hexdigest()


def _make_record(key, host, seq, ts, agent, lane, status, note, prev_hash):
    payload = {"v": 1, "alg": ALG, "host": host, "seq": seq, "ts": ts,
               "agent": agent, "lane": lane, "status": status,
               "note": note, "prev_hash": prev_hash}
    h = _record_hash(payload)
    return dict(payload, hash=h, sig=_record_sig(key, h))


def _loads_strict(line):
    def hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {k!r}")
            obj[k] = v
        return obj
    return json.loads(line, object_pairs_hook=hook)


def _verify_bytes(data, host, key, now, skew):
    """Verify one segment's bytes for `host`; return its rows.
    now=None skips the future-ts check (sign path only; chain and
    signatures are still fully verified)."""
    if len(data) > MAX_SEGMENT_BYTES:
        _bad(f"{host}: segment over {MAX_SEGMENT_BYTES} bytes")
    if not data:
        return []
    if not data.endswith(b"\n"):
        _bad(f"{host}: torn last line (no trailing newline); re-copy it")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        _bad(f"{host}: not UTF-8")
    rows, prev_hash, prev_ts = [], GENESIS, 0
    for i, line in enumerate(text.split("\n")[:-1], start=1):
        if not line:
            _bad(f"{host} seq {i}: blank line")
        if len(line.encode("utf-8")) > MAX_LINE:
            _bad(f"{host} seq {i}: line over {MAX_LINE} bytes")
        try:
            r = _loads_strict(line)
        except ValueError as e:
            _bad(f"{host} seq {i}: {e}")
        if not isinstance(r, dict) or set(r) != KEYS \
                or type(r["v"]) is not int or r["v"] != 1 \
                or r["alg"] != ALG:
            _bad(f"{host} seq {i}: keys/version/alg")
        if r["host"] != host:
            _bad(f"{host} seq {i}: row host {r['host']!r} != filename host "
                 "(transplanted row?)")
        # Contiguous seq from 1: gaps, duplicates and replays all fail.
        if type(r["seq"]) is not int or r["seq"] != i or i > MAX_SEQ:
            _bad(f"{host} seq {i}: seq is {r['seq']!r}, want {i} "
                 "(gap/duplicate/replay)")
        try:
            _int(r["ts"], "ts", 0, MAX_TS)
            _name(r["agent"], "agent"); _name(r["lane"], "lane")
            _note(r["note"])
            if r["status"] not in STATUSES:
                raise SyncError("status")
        except SyncError as e:
            _bad(f"{host} seq {i}: {e}")
        if r["ts"] < prev_ts:
            _bad(f"{host} seq {i}: ts goes backwards ({r['ts']} < {prev_ts})")
        if now is not None and r["ts"] > now + skew:
            _bad(f"{host} seq {i}: ts {r['ts']} is in the future "
                 f"(now {now} + skew {skew}); fix the host clock")
        if not isinstance(r["prev_hash"], str) \
                or not HEX64.match(r["prev_hash"]) \
                or r["prev_hash"] != prev_hash:
            _bad(f"{host} seq {i}: prev_hash break (edited/reordered history)")
        payload = {k: r[k] for k in PAYLOAD_KEYS}
        if not isinstance(r["hash"], str) or not HEX64.match(r["hash"]) \
                or not hmac.compare_digest(r["hash"], _record_hash(payload)):
            _bad(f"{host} seq {i}: hash mismatch (tampered row)")
        if not isinstance(r["sig"], str) or not HEX64.match(r["sig"]) \
                or not hmac.compare_digest(r["sig"],
                                           _record_sig(key, r["hash"])):
            _bad(f"{host} seq {i}: signature mismatch "
                 "(forged row or wrong key)")
        rows.append(r)
        prev_hash, prev_ts = r["hash"], r["ts"]
        if len(rows) > MAX_SEGMENT_ROWS:
            _bad(f"{host}: over {MAX_SEGMENT_ROWS} rows; rotate host id")
    return rows


def segment_path(directory, host):
    """<dir>/<host>.jsonl. Host regex makes traversal impossible; the
    commonpath assert is belt-and-braces, never expected to fire."""
    _host(host)
    path = os.path.join(directory, host + ".jsonl")
    if os.path.commonpath([os.path.abspath(path),
                           os.path.abspath(directory)]) \
            != os.path.abspath(directory):
        raise SyncError(f"segment path escapes directory: {path}")
    return path


def verify_segment(path, key, now=None, skew=DEFAULT_SKEW):
    if skew < 0:
        raise SyncError("max future skew must be >= 0")
    host = os.path.basename(path)[:-len(".jsonl")] \
        if path.endswith(".jsonl") else ""
    _host(host)
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        _bad(f"{host}: segment is a symlink or not a regular file")
    if st.st_size > MAX_SEGMENT_BYTES:  # cap before read, not after
        _bad(f"{host}: segment over {MAX_SEGMENT_BYTES} bytes")
    with open(path, "rb") as fh:
        data = fh.read(MAX_SEGMENT_BYTES + 1)  # bounded vs growth race
    return _verify_bytes(data, host, key,
                         int(time.time()) if now is None else now, skew)


# ---- sign (append one record to own segment) ----------------------------

def sign(directory, host, key, agent, lane, status, note, ts=None):
    """Append one signed check-in to <dir>/<host>.jsonl under lock.
    The existing chain is verified first: never append onto tampered
    history. ts defaults to now and must not go backwards."""
    _host(host); _name(agent, "agent"); _name(lane, "lane")
    status = _status(status); _note(note)
    ts = int(time.time()) if ts is None else _int(ts, "ts", 0, MAX_TS)
    os.makedirs(directory, exist_ok=True)
    path = segment_path(directory, host)
    if os.path.islink(path):
        raise SyncError(f"refusing to sign through symlinked segment {path}", 4)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o644)
    try:
        deadline = time.time() + 5
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() > deadline:
                    raise SyncError(f"lock timeout on {path}; retry", 3)
                time.sleep(0.05)
        size = os.fstat(fd).st_size
        if size > MAX_SEGMENT_BYTES:
            _bad(f"{host}: segment over {MAX_SEGMENT_BYTES} bytes")
        # lseek+read, not os.pread (POSIX-only): we hold the lock and
        # the fd is O_APPEND, so the offset cannot affect the write.
        os.lseek(fd, 0, os.SEEK_SET)
        chunks = []
        while sum(map(len, chunks)) < size:
            chunk = os.read(fd, size - sum(map(len, chunks)))
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)
        rows = _verify_bytes(data, host, key, now=None, skew=0)
        if rows and ts < rows[-1]["ts"]:
            raise SyncError(
                f"ts {ts} is before last row ts {rows[-1]['ts']} "
                "(clock stepped back?); refusing to break monotonic ts")
        if len(rows) >= MAX_SEQ:
            raise SyncError("seq cap reached; rotate to a new host id", 4)
        row = _make_record(key, host, len(rows) + 1, ts, agent, lane,
                           status, note,
                           rows[-1]["hash"] if rows else GENESIS)
        line = (json.dumps(row, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True) + "\n").encode("utf-8")
        os.write(fd, line)
        os.fsync(fd)
        if not rows:  # new file: make the directory entry durable too
            _fsync_dir(directory)
        return row
    finally:
        os.close(fd)


# ---- collect / merge ------------------------------------------------------

def _discover(directory):
    """Segment candidates in one directory: direct children only, no
    recursion. Non-.jsonl files are ignored; a .jsonl whose stem is
    not a valid host, or a symlinked/non-regular segment, is a
    rejected entry (fail-visible, never silently skipped)."""
    if not os.path.isdir(directory):
        raise SyncError(f"not a directory: {directory}")
    found, rejected = [], []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(directory, name)
        host = name[:-len(".jsonl")]
        if not HOST.match(host):
            rejected.append({"source": path,
                             "error": "filename is not a valid <host>.jsonl"})
            continue
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            rejected.append({"source": path,
                             "error": "symlink or not a regular file"})
            continue
        found.append((host, path))
    return found, rejected


def _check_anchor(host, rows, anchor):
    seq, pinned = anchor
    if len(rows) < seq:
        return (f"{host}: pinned head seq {seq} but segment has "
                f"{len(rows)} rows (rollback/truncation?)")
    if rows[seq - 1]["hash"] != pinned:
        return f"{host}: pinned head hash mismatch at seq {seq} (fork?)"
    return None


def collect(directories, key, now=None, skew=DEFAULT_SKEW, anchors=None):
    """Verify every segment in every directory. Returns
    (segments, rejected): segments maps host -> rows (longest
    prefix-consistent copy); rejected lists {source, error} for
    invalid segments, forked hosts (whole host quarantined, no branch
    picked), and failed pinned-head anchors."""
    if skew < 0:
        raise SyncError("max future skew must be >= 0")
    now = int(time.time()) if now is None else now
    anchors = anchors or {}
    by_host, rejected = {}, []
    total_rows = 0
    for directory in directories:
        found, bad = _discover(directory)
        rejected.extend(bad)
        for host, path in found:
            try:
                # Cap before read: a hostile/huge segment must be
                # rejected from its stat size, never slurped whole
                # and only then measured. The bounded read also
                # covers growth between stat and read.
                if os.lstat(path).st_size > MAX_SEGMENT_BYTES:
                    _bad(f"{host}: segment over {MAX_SEGMENT_BYTES} bytes")
                with open(path, "rb") as fh:
                    data = fh.read(MAX_SEGMENT_BYTES + 1)
                rows = _verify_bytes(data, host, key, now, skew)
            except SyncError as e:
                rejected.append({"source": path, "error": str(e)})
                continue
            except OSError as e:
                rejected.append({"source": path, "error": str(e)})
                continue
            total_rows += len(rows)
            if total_rows > MAX_MERGE_ROWS:
                # Fail closed, even under --skip-invalid: a partial
                # load past the cap must not render as a fleet.
                # (Duplicate/prefix copies count: they cost the
                # memory this cap bounds.)
                raise SyncError(
                    f"collect over {MAX_MERGE_ROWS} rows total "
                    f"(at {path}); refusing to load more segments", 4)
            by_host.setdefault(host, []).append((path, rows))
    segments = {}
    for host, copies in sorted(by_host.items()):
        copies.sort(key=lambda c: len(c[1]), reverse=True)
        longest_path, longest = copies[0]
        fork = None
        for path, rows in copies[1:]:
            for i, row in enumerate(rows):
                if row["hash"] != longest[i]["hash"]:
                    fork = (f"fork: {host} seq {i + 1} hash differs between "
                            f"{longest_path} and {path}; host quarantined")
                    break
            if fork:
                break
        if fork:
            rejected.append({"source": host, "error": fork})
            continue
        if host in anchors:
            err = _check_anchor(host, longest, anchors[host])
            if err:
                rejected.append({"source": host, "error": err})
                continue
        segments[host] = longest
    for host in anchors:
        if host not in by_host:
            rejected.append({"source": host,
                             "error": f"{host}: pinned head but no segment"})
    return segments, rejected


def merge_rows(segments):
    """Union of verified segments, deterministic (ts, host, seq)
    where seq is still the per-host seq (renumbered only in the
    merged output file; see _write_merged)."""
    rows = [r for host in sorted(segments) for r in segments[host]]
    if len(rows) > MAX_MERGE_ROWS:
        raise SyncError(f"merge over {MAX_MERGE_ROWS} rows", 4)
    rows.sort(key=lambda r: (r["ts"], r["host"], r["seq"]))
    return rows


def latest(rows):
    """Latest row per (agent, lane): last in merge order wins, i.e.
    max (ts, host, seq). ts is host-asserted (signed, not truthful):
    a fast clock wins conflicts until the skew cap stops it."""
    out = {}
    for r in rows:
        out[(r["agent"], r["lane"])] = r
    return out


def _conflicts(rows):
    hosts = {}
    for r in rows:
        hosts.setdefault((r["agent"], r["lane"]), set()).add(r["host"])
    win = latest(rows)
    return [{"agent": a, "lane": l, "hosts": sorted(hs),
             "winner": {"host": win[(a, l)]["host"],
                        "seq": win[(a, l)]["seq"],
                        "ts": win[(a, l)]["ts"]}}
            for (a, l), hs in sorted(hosts.items()) if len(hs) > 1]


def _write_merged(rows, out, directories):
    parent = os.path.dirname(os.path.abspath(out))
    if not os.path.isdir(parent):
        raise SyncError(f"merge: output parent does not exist: {parent}")
    if os.path.islink(out):
        raise SyncError(f"merge: refusing to write through symlink {out}")
    if os.path.isdir(out):
        raise SyncError(f"merge: output is a directory: {out}")
    real_out = os.path.realpath(out)
    for d in directories:
        real_d = os.path.realpath(d)
        if os.path.commonpath([real_out, real_d]) == real_d:
            raise SyncError(
                f"merge: output {out} is inside input directory {d}; "
                "it would be re-read as a segment next merge. "
                "Write merged output elsewhere.")
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".fleet-merged-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for i, r in enumerate(rows, start=1):
                # seq is renumbered in merge order: consumers treat
                # seq as latest-wins authority, so a per-host seq
                # would bury a newer needs_human from a quiet host
                # under an older done from a busy host. host_seq
                # keeps the signed per-host provenance.
                fh.write(json.dumps(
                    {"agent": r["agent"], "lane": r["lane"],
                     "status": r["status"], "note": r["note"],
                     "ts": r["ts"], "host": r["host"], "seq": i,
                     "host_seq": r["seq"], "hash": r["hash"]},
                    separators=(",", ":"), ensure_ascii=True) + "\n")
            fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, out)
        _fsync_dir(parent)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def merge(directories, key, out=None, strict=True, now=None,
          skew=DEFAULT_SKEW, anchors=None):
    """Merge verified segments. Strict (default): any rejected segment
    or fork raises and nothing is written -- a partial fleet must
    never render as the whole fleet. strict=False quarantines the
    rejected hosts/segments and merges the rest; the report says so.
    Returns (rows, report)."""
    if not directories:
        raise SyncError("merge: at least one --dir required")
    segments, rejected = collect(directories, key, now, skew, anchors)
    if rejected and strict:
        first = rejected[0]
        raise SyncError(
            f"merge refused: {len(rejected)} rejected segment(s); first: "
            f"{first['source']}: {first['error']} "
            "(nothing written; --skip-invalid quarantines instead)", 4)
    if not segments and not rejected:
        raise SyncError("merge refused: no segments found in "
                        f"{directories} (wrong --dir?)", 4)
    rows = merge_rows(segments)
    if out:
        _write_merged(rows, out, directories)
    report = {
        "ok": not rejected,
        "partial": bool(rejected),
        "rows": len(rows),
        "order": "ts,host,host_seq (seq renumbered in merge order)",
        "key_fingerprint": fingerprint(key),
        "hosts": {h: {"rows": len(rs),
                      "head_seq": rs[-1]["seq"] if rs else 0,
                      "head_hash": rs[-1]["hash"] if rs else GENESIS}
                  for h, rs in sorted(segments.items())},
        "rejected": rejected,
        "conflicts_latest_wins": _conflicts(rows),
    }
    if out:
        report["out"] = out
    return rows, report


def parse_anchor(text):
    """--expect-head host:seq:hash -> (host, (seq, hash)). Pin heads
    out-of-band (e.g. from the last merge report) to detect rollback
    or tail truncation, which a hash chain alone cannot see."""
    parts = text.split(":")
    if len(parts) != 3 or not HOST.match(parts[0]) \
            or not parts[1].isdigit() or not HEX64.match(parts[2]):
        raise SyncError(f"bad --expect-head {text!r}: want host:seq:hash64")
    seq = int(parts[1])
    if not 1 <= seq <= MAX_SEQ:
        raise SyncError(f"bad --expect-head seq: {seq}")
    return parts[0], (seq, parts[2])


# ---- CLI ------------------------------------------------------------------

def _add_key(p):
    p.add_argument("--key-file", help=f"hex key file (else ${ENV_KEY})")


def _add_now(p):
    p.add_argument("--now", type=int,
                   help="override now (epoch s) for future-ts check; "
                        "synthetic examples/tests")
    p.add_argument("--max-future-skew", type=int, default=DEFAULT_SKEW,
                   help=f"future-ts allowance seconds (default {DEFAULT_SKEW})")
    p.add_argument("--expect-head", action="append", default=[],
                   metavar="HOST:SEQ:HASH",
                   help="pinned head anchor; repeatable")


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="sync.py",
        description="Signed append-only multi-host sync (docs/SYNC.md). "
                    "HMAC shared secret: proves a key holder signed, "
                    "not which host.")
    sub = p.add_subparsers(dest="verb", required=True)
    k = sub.add_parser("keygen", help="write a new 0600 hex key file")
    k.add_argument("--out", required=True)
    s = sub.add_parser("sign", help="append one signed check-in to own segment")
    s.add_argument("--dir", required=True); s.add_argument("--host", required=True)
    s.add_argument("--agent", required=True); s.add_argument("--lane", required=True)
    s.add_argument("--status", required=True); s.add_argument("--note", default="")
    s.add_argument("--ts", type=int, help="epoch s (default now; must not "
                                           "go backwards within the segment)")
    _add_key(s)
    v = sub.add_parser("verify", help="verify every segment in a directory")
    v.add_argument("--dir", required=True); _add_key(v); _add_now(v)
    m = sub.add_parser("merge", help="union verified segments -> merged JSONL")
    m.add_argument("--dir", action="append", required=True,
                   help="segment directory; repeatable")
    m.add_argument("--out", required=True,
                   help="merged checkins JSONL (outside every --dir)")
    m.add_argument("--skip-invalid", action="store_true",
                   help="quarantine rejected segments/hosts and merge the "
                        "rest (exit 5 = partial); default refuses all")
    _add_key(m); _add_now(m)
    a = p.parse_args(argv)
    try:
        if a.verb == "keygen":
            out = {"key_file": a.out, "fingerprint": keygen(a.out),
                   "warning": "shared secret: every holder can sign as "
                              "any host (docs/SYNC.md)"}
            print(json.dumps(out, sort_keys=True)); return 0
        key, warning = load_key(a.key_file)
        if warning:
            print(f"warning: {warning}", file=sys.stderr)
        if a.verb == "sign":
            row = sign(a.dir, a.host, key, a.agent, a.lane, a.status,
                       a.note, ts=a.ts)
            print(json.dumps(row, sort_keys=True, separators=(",", ":")))
            return 0
        anchors = {}
        for t in a.expect_head:
            host, anchor = parse_anchor(t)
            if host in anchors:
                raise SyncError(f"duplicate --expect-head for {host}")
            anchors[host] = anchor
        if a.verb == "verify":
            segments, rejected = collect([a.dir], key, a.now,
                                         a.max_future_skew, anchors)
            report = {"ok": not rejected and bool(segments),
                      "key_fingerprint": fingerprint(key),
                      "hosts": {h: {"rows": len(rs),
                                    "head_seq": rs[-1]["seq"] if rs else 0,
                                    "head_hash": rs[-1]["hash"] if rs
                                    else GENESIS}
                                for h, rs in sorted(segments.items())},
                      "rejected": rejected}
            print(json.dumps(report, sort_keys=True))
            return 0 if report["ok"] else 4
        rows, report = merge(a.dir, key, out=a.out,
                             strict=not a.skip_invalid, now=a.now,
                             skew=a.max_future_skew, anchors=anchors)
        print(json.dumps(report, sort_keys=True))
        return 5 if report["partial"] else 0
    except SyncError as e:
        print(f"error: {e}", file=sys.stderr); return e.code
    except OSError as e:
        print(f"error: {e}", file=sys.stderr); return 2


if __name__ == "__main__":
    sys.exit(main())
