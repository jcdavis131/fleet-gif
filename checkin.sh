#!/bin/sh
# Usage: ./checkin.sh agent lane status "note"
#   status: working|done|blocked|needs_human|failed|expired
#   or:   ./checkin.sh --micro '0d:oa=87%>oc' [agent]  (docs/PROTOCOL.md)
# MICRO=1 also prints micro code. ARCH=1 renders pipeline board instead.
# Scale: display is capped (60 cells, exceptions grouped per band with
# exact counts), so the append below stays micro (<~900B) at 100+ lanes;
# a check-in that moves cell identities, or FLEET_COMPACT_BYTES /
# FLEET_COMPACT_FRAMES budgets, triggers a compaction full render instead.
# Append-only JSONL SSOT, monotonic seq under lock. Lock timeout/missing
# flock: row spools to checkins.spool.jsonl (never dropped) exit=3; next
# successful check-in drains spool first, seqs in spool order. Spool
# Poison spool rows drain as visible error/spool failed rows (Rust
# ingest parity), never wedging the drain behind them; empty
# agent/lane are rejected up front. Spool
# append and spool drain are mutually exclusive under a dedicated
# checkins.spool.lock flock (held only for append / rename-aside, never
# while waiting on the main lock, so no lock-ordering cycle): a bare
# rename-drain loses rows opened before the rename (docs/STRESS.md D1).
set -e; cd "$(dirname "$0")"
if [ "$1" = "--micro" ]; then
  _tmp=$(mktemp -p .); trap 'rm -f "$_tmp"' EXIT
  python3 - "$2" "${3:-agent}" > "$_tmp" <<'PY'
import micro, sys
try: d = micro.decode(sys.argv[1])
except Exception as e: sys.exit("bad micro: %s" % e)
note = d["metric"] or d["ask"] or "micro"
if d["next"]: note += " next:" + d["next"]
if d["ask"] and d["metric"]: note += " !" + d["ask"]
sys.stdout.write("\0".join([sys.argv[2], d["lane"], d["status"], note]) + "\0")
PY
  _agent=$(tr '\0' '\n' < "$_tmp" | sed -n 1p)
  _lane=$(tr '\0' '\n' < "$_tmp" | sed -n 2p)
  _status=$(tr '\0' '\n' < "$_tmp" | sed -n 3p)
  _note=$(tr '\0' '\n' < "$_tmp" | sed -n 4p)
  set -- "$_agent" "$_lane" "$_status" "$_note"
fi
[ $# -eq 4 ] || { echo "usage: checkin.sh agent lane status \"note\" (quote the note)" >&2; exit 2; }
[ "$3" = needs-human ] && set -- "$1" "$2" needs_human "$4"
case "$3" in
  working|done|blocked|needs_human|failed|expired) ;;
  *) echo "bad status: $3 (working|done|blocked|needs_human|failed|expired)" >&2; exit 2 ;;
esac
# Each name individually: an empty agent with a non-empty lane (or
# vice versa) must not slip through a concatenated check.
[ -n "$1" ] && [ -n "$2" ] || { echo "agent/lane: must not be empty" >&2; exit 2; }
case "$1$2" in
  *[!A-Za-z0-9._/-]*) echo "agent/lane: [A-Za-z0-9._/-] only" >&2; exit 2 ;;
esac
[ ${#1} -le 64 ] && [ ${#2} -le 64 ] && [ ${#4} -le 1024 ] || { echo "field too long" >&2; exit 2; }
case "$1$2" in *..*) echo "agent/lane: no .." >&2; exit 2 ;; esac
# Note is one plain line: control chars (ESC/newline/BEL...) are a
# terminal-injection vector for doctor/watch readers; tab is fine.
# Shell catches ESC/newline/CR with no spawn; the append/spool
# python below rejects the full C0/DEL set as backstop.
_esc=$(printf '\033'); _cr=$(printf '\r')
case "$4" in *"$_esc"*|*"$_cr"*|*"
"*) echo "note: control characters not allowed (one plain line)" >&2; exit 2 ;; esac
spool() {
  python3 - "$1" "$2" "$3" "$4" <<'PY'
import json, os, sys, time
try:
    import fcntl
except ImportError:  # Windows python (Git Bash): msvcrt byte lock, flock shape
    import msvcrt as _m
    class _F:
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8
        @staticmethod
        def flock(fd, op):
            raw = fd.fileno() if hasattr(fd, "fileno") else fd
            os.lseek(raw, 0, os.SEEK_SET)
            if op & 8:
                try: _m.locking(raw, _m.LK_UNLCK, 1)
                except OSError: pass
                return
            while True:
                try: _m.locking(raw, _m.LK_NBLCK, 1); return
                except OSError as e:
                    if op & 4: raise BlockingIOError("lock held") from e
                    time.sleep(0.02)
    fcntl = _F()
if any(ord(c)<32 and c!="\t" or ord(c)==127 for c in sys.argv[4]): print("note: control characters not allowed",file=sys.stderr); sys.exit(2)
row = {"agent": sys.argv[1], "lane": sys.argv[2], "status": sys.argv[3],
       "note": sys.argv[4], "ts": int(time.time()), "spooled": True}
# Spool lock serializes this append against a drainer's rename-aside;
# without it a row can land in the renamed/removed inode and vanish.
lfd = os.open("checkins.spool.lock", os.O_RDWR | os.O_CREAT, 0o644)
try:
    try: fcntl.flock(lfd, fcntl.LOCK_EX)
    except OSError: pass  # lock unavailable: append anyway, never drop
    fd = os.open("checkins.spool.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (json.dumps(row,separators=(',',':')) + "\n").encode()); os.fsync(fd)
    finally:
        os.close(fd)
finally:
    os.close(lfd)  # closing releases the spool flock
PY
  _rc=$?; [ $_rc -eq 0 ] || exit $_rc
  echo "spooled (lock unavailable): $3 $2 -> checkins.spool.jsonl; not dropped" >&2
  exit 3
}
command -v flock >/dev/null 2>&1 || spool "$1" "$2" "$3" "$4"
exec 9>.fleet-gif.lock
case "${FLEET_LOCK_TIMEOUT:-10}" in *[!0-9.]*|'') echo "bad FLEET_LOCK_TIMEOUT, using 10" >&2; FLEET_LOCK_TIMEOUT=10 ;; esac
flock -w "${FLEET_LOCK_TIMEOUT:-10}" 9 || spool "$1" "$2" "$3" "$4"
python3 - "$1" "$2" "$3" "$4" <<'PY'
import glob, json, os, sys, time
try:
    import fcntl
except ImportError:  # Windows python (Git Bash): msvcrt byte lock, flock shape
    import msvcrt as _m
    class _F:
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8
        @staticmethod
        def flock(fd, op):
            raw = fd.fileno() if hasattr(fd, "fileno") else fd
            os.lseek(raw, 0, os.SEEK_SET)
            if op & 8:
                try: _m.locking(raw, _m.LK_UNLCK, 1)
                except OSError: pass
                return
            while True:
                try: _m.locking(raw, _m.LK_NBLCK, 1); return
                except OSError as e:
                    if op & 4: raise BlockingIOError("lock held") from e
                    time.sleep(0.02)
    fcntl = _F()

if any(ord(c)<32 and c!="\t" or ord(c)==127 for c in sys.argv[4]): print("note: control characters not allowed",file=sys.stderr); sys.exit(2)
def spool_lock():
    fd = os.open("checkins.spool.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try: fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError: pass
    return fd

# We hold the main flock, so any pre-existing draining file is an
# orphan from a crashed drainer (no live drainer can exist): drain
# those first, then rename the live spool aside under the spool lock
# so concurrent spool appends land in a fresh file, never in the
# inode being read/removed (docs/STRESS.md D1).
asides = sorted(glob.glob("checkins.spool.draining.*"),
                key=lambda p: (os.path.getmtime(p), p))
lfd = spool_lock()
try:
    if os.path.exists("checkins.spool.jsonl"):
        aside = "checkins.spool.draining.%d.%d" % (os.getpid(), time.time_ns())
        os.rename("checkins.spool.jsonl", aside)
        asides.append(aside)
finally:
    os.close(lfd)
try:
    # Validate spool rows exactly like the Rust core's ingest
    # (parse_line): a poison row (bare `123`, empty agent, dup keys,
    # bool/float ts, ...) becomes a visible error/spool failed row
    # and draining continues. It must never wedge the drain and
    # drop the live check-in behind it (the escalation included).
    def _no_dupes(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj: raise ValueError("duplicate key")
            obj[k] = v
        return obj
    def _spool_row(line):
        if len(line.encode("utf-8", "replace")) > 65536:
            raise ValueError("line too long")
        r = json.loads(line, object_pairs_hook=_no_dupes,
                       parse_constant=lambda c: (_ for _ in ()).throw(
                           ValueError("bad constant " + c)))
        if not isinstance(r, dict): raise ValueError("not an object")
        for f in ("agent", "lane", "status"):
            if not isinstance(r.get(f), str) or not r[f].strip():
                raise ValueError("bad " + f)
        if not isinstance(r.get("note", ""), str):
            raise ValueError("bad note")
        ts, seq = r.get("ts"), r.get("seq", 0)
        if type(ts) is not int or not 1 <= ts <= 4102444800:
            raise ValueError("bad ts")
        if type(seq) is not int or not 0 <= seq <= 2**53 - 1:
            raise ValueError("bad seq")
        status = "needs_human" if r["status"] == "needs-human" else r["status"] if r["status"] in (
            "working", "done", "blocked", "needs_human", "failed", "expired") \
            else "unknown"
        return {"agent": r["agent"], "lane": r["lane"], "status": status,
                "note": r.get("note", ""), "ts": ts}
    rows = []
    for aside in asides:
        for line in open(aside, errors="replace"):
            if line.strip():
                try: rows.append(_spool_row(line))
                except Exception: rows.append({"agent": "error", "lane": "spool",
                    "status": "failed", "note": "corrupt spool row",
                    "ts": int(time.time())})
    rows.append({"agent": sys.argv[1], "lane": sys.argv[2], "status": sys.argv[3],
                 "note": sys.argv[4], "ts": int(time.time())})
    seq = 0
    if os.path.exists("checkins.jsonl"):
        # Fast path: writers assign seq monotonically under the lock
        # and the JSONL is never edited (SKILL.md), so the last
        # row's seq is the max. Anything unparsable/seq-less in the
        # tail falls back to the exact full scan below.
        seq = None
        try:
            with open("checkins.jsonl", "rb") as fh:
                fh.seek(0, 2); size = fh.tell()
                fh.seek(max(0, size - 65536)); tail = fh.read().decode("utf-8", "replace")
            for line in reversed(tail.splitlines()):
                if line.strip():
                    v = json.loads(line).get("seq")
                    if type(v) is int and 0 <= v <= 2**53 - 1: seq = v
                    break
        except Exception:
            seq = None
        if seq is None:
            seq = 0
            for line in open("checkins.jsonl", errors="replace"):
                try: seq = max(seq, int(json.loads(line).get("seq", 0)))
                except Exception: pass
    with open("checkins.jsonl", "a") as fh:
        for r in rows:
            seq += 1; r.pop("spooled", None); r["seq"] = seq
            fh.write(json.dumps(r,separators=(',',':')) + "\n")
        fh.flush(); os.fsync(fh.fileno())
except BaseException:
    # Append failed: put drained rows back under the spool lock
    # (appended after any newer spool rows) -- never silently drop.
    lfd = spool_lock()
    try:
        with open("checkins.spool.jsonl", "ab") as out:
            for aside in asides:
                if os.path.exists(aside):
                    out.write(open(aside, "rb").read())
            out.flush(); os.fsync(out.fileno())
        for aside in asides:
            if os.path.exists(aside): os.remove(aside)
    finally:
        os.close(lfd)
    raise
for aside in asides:
    if os.path.exists(aside): os.remove(aside)
PY
if [ "$FLEET_DEFER_RENDER" = 1 ]; then [ "$FLEET_QUIET" = 1 ] || echo "deferred $1/$2 $3"; exit 0; fi
RUSTC=$(command -v rustc || echo "$HOME/.cargo/bin/rustc")
[ -x ./fleet-gif ] && [ ./fleet-gif -nt main.rs ] || "$RUSTC" -O -o fleet-gif main.rs
if [ "$MICRO" = "1" ]; then python3 micro.py enc 0 "$3" "$2"; fi
if [ "$ARCH" = "1" ]; then exec python3 arch_fleet.py render; fi
if [ "$FLEET_QUIET" = 1 ]; then _render() { ./fleet-gif append checkins.jsonl fleet.gif "$1" "$2" >/dev/null; }; else _render() { ./fleet-gif append checkins.jsonl fleet.gif "$1" "$2"; }; fi
if ! _render "$1" "$2"; then
  printf '%s %s %s\n' "$(date +%s)" "$1" "$2" >> .render-spool
  echo "render failed; row saved, debt in .render-spool; run ./update.sh" >&2
  exit 4
fi
rm -f .render-spool
# v1.1 companions by default: clickable SVG/HTML + decision cards, regenerated
# (not live-push). Best-effort: companion failure never loses the check-in.
if [ "$FLEET_NO_COMPANIONS" != 1 ]; then
  python3 hotspots.py checkins.jsonl >/dev/null 2>&1 || true
  python3 shine.py cards --format html --out fleet-cards.html >/dev/null 2>&1 || true
fi
