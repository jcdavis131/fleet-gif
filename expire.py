#!/usr/bin/env python3
"""Honest stale expiry: working lanes with no heartbeat past threshold get
an explicit appended `expired` record. History is never rewritten, lanes
are never silently marked done, and a fresh check-in revives the lane.
Dry-run by default; --apply appends under the same flock as checkin.sh,
re-reading and re-checking age under lock (seq is latest-wins authority,
matching main.rs). Refuses to append onto a torn final line or while a
spool file holds undrained heartbeats.
Usage: expire.py [checkins.jsonl] [--after-min 240] [--apply] [--now EPOCH]
"""
import argparse, json, os, sys, time
try:
    import fcntl
except ImportError:
    fcntl = None
    try:
        import msvcrt
    except ImportError:
        msvcrt = None

def latest(path):
    rows, latest = [], {}
    try:
        raw = open(path, "rb").read()
    except OSError as e:
        print(f"expire: cannot read {path}: {e}"); sys.exit(2)
    torn = bool(raw) and not raw.endswith(b"\n")
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if not isinstance(r, dict) or not isinstance(r.get("agent"), str) \
           or not isinstance(r.get("lane"), str) or type(r.get("ts")) is not int:
            continue
        rows.append(r)
        k = (r["agent"], r["lane"])
        cur = latest.get(k)
        # seq authority when either row carries seq>0 (main.rs parity);
        # else ts, then file order.
        def key(x):
            seq = x.get("seq") if type(x.get("seq")) is int else 0
            return (1, seq) if seq > 0 else (0, x["ts"])
        if cur is None or key(r) >= key(cur):
            latest[k] = r
    return rows, latest, torn

def plan(path, after_min, now):
    _, lat, _ = latest(path)
    out = []
    for (agent, lane), r in sorted(lat.items()):
        if r.get("status") == "working" and now - r["ts"] > after_min * 60:
            out.append({"agent": agent, "lane": lane,
                        "age_min": (now - r["ts"]) // 60,
                        "note": f"expired: no heartbeat {(now-r['ts'])//60}m "
                                f"(was working; revive with check-in)"})
    return out

def _lock(lfd):
    if fcntl:
        fcntl.flock(lfd, fcntl.LOCK_EX)
    elif msvcrt:
        msvcrt.locking(lfd, msvcrt.LK_LOCK, 1)

def apply(path, items, now, after_min):
    if not items:
        return 0
    spool = os.path.join(os.path.dirname(os.path.abspath(path)), "checkins.spool.jsonl")
    if os.path.exists(spool) and os.path.getsize(spool) > 0:
        print("expire: spool holds undrained heartbeats; run a check-in first")
        return -1
    lock_path = os.path.join(os.path.dirname(os.path.abspath(path)), ".fleet-gif.lock")
    lfd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        _lock(lfd)
        rows, lat, torn = latest(path)  # re-read under lock: race-safe
        if torn:
            print("expire: torn final line; refusing to append onto it")
            return -1
        seq = max([r.get("seq", 0) for r in rows if type(r.get("seq")) is int], default=0)
        written = 0
        with open(path, "a") as f:
            for it in items:
                cur = lat.get((it["agent"], it["lane"]), {})
                # Re-check status AND age under lock: a heartbeat that
                # landed after planning must not be expired.
                if cur.get("status") != "working" or now - cur.get("ts", now) <= after_min * 60:
                    continue
                seq += 1
                f.write(json.dumps({"agent": it["agent"], "lane": it["lane"],
                                    "status": "expired", "note": it["note"],
                                    "ts": now, "seq": seq},
                                   separators=(",", ":")) + "\n")
                written += 1
            f.flush(); os.fsync(f.fileno())
        return written
    finally:
        os.close(lfd)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", nargs="?", default="checkins.jsonl")
    ap.add_argument("--after-min", type=int, default=240)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--now", type=int)
    a = ap.parse_args(argv)
    if a.after_min < 15:
        print("expire: --after-min must be >=15 (stale band is 15m)"); return 2
    now = a.now if a.now is not None else int(time.time())
    items = plan(a.path, a.after_min, now)
    if a.apply:
        n = apply(a.path, items, now, a.after_min)
        if n < 0:
            return 1
        for it in items[:n]:
            print(f"expired {it['agent']}/{it['lane']} age={it['age_min']}m")
        print(f"appended {n} expired record(s); history preserved")
    else:
        for it in items:
            print(f"expired {it['agent']}/{it['lane']} age={it['age_min']}m")
        print(f"dry-run: {len(items)} lane(s) would expire; pass --apply")
    return 0

if __name__ == "__main__":
    sys.exit(main())
