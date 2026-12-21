#!/usr/bin/env python3
"""Fleet micro-language: byte-minimal check-ins below chief level.

Wire format (ASCII, 1 byte/char; emoji is display-only decode):
  <level><status>:<lane>[=<metric>][><next>][!<ask>]
  level : 0 worker 1 project-lead 2 program-lead(conductor)
          3 department-lead 4 chief 5 human
  status: w working  d done  b blocked  f failed
          ? needs-decision  n next-planned  q question-answered
  lane  : 2-char base36 code from pre-registered micro-lanes.json
         (read-only at encode/decode; register explicitly, never auto-assign)
  metric: compact k:v pairs comma-joined, e.g. p:1511,r:364
          or bare value e.g. 87%
  next  : lane code or short slug of the next planned lane (done->next)
  ask   : short slug, ONLY for ?/b/f escalation
Rollup (lead -> lead): <level>:<n>w<n>d<n>b<n>f<n>?   e.g. 1:3w2d1b
Escalation: prefix ^<target-level>  e.g. ^4? :li!license  (to chief)

Examples:
  0w:ag                 worker, agreement lane, working
  0d:ag=87%>sp          done, 87%, next lane sp (spec v3)
  0b:fn!paths-trunc     blocked, blocker slug
  ^4?:li!license        escalate decision to chief
  1:3w2d1b              project lead rollup counts
  2:9w7d0b0f1?          program lead rollup
Chief->human is words, never micro. Decisions/blockers/fails only
escalate; everything else rolls up as counts.
"""
import json, os, re, sys, time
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

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.environ.get("FLEET_LANES", os.path.join(HERE, "micro-lanes.json"))
LEVELS = "012345"
LEVEL_NAME = ["worker", "project-lead", "program-lead",
              "department-lead", "chief", "human"]
STATUS = {"w": "working", "d": "done", "b": "blocked", "f": "failed",
          "?": "needs_human", "n": "next", "q": "question", "x": "expired"}
STATUS_EMOJI = {"w": "▶️", "d": "✅", "b": "⛔", "f": "💥",
                "?": "🙋", "n": "⏭️", "q": "💡", "x": "⌛"}
REV_STATUS = {v: k for k, v in STATUS.items()}
B36 = "0123456789abcdefghijklmnopqrstuvwxyz"

def load_reg():
    """Pre-registered, read-only. Missing/corrupt/duplicate-code registry
    fails closed (no invented codes, no reassignment)."""
    if not os.path.exists(REG):
        raise ValueError(f"lane registry missing: {REG} (copy examples/micro-lanes.json, pre-register lanes)")
    reg = json.load(open(REG))
    if not isinstance(reg, dict) or len(set(reg.values())) != len(reg):
        raise ValueError("lane registry corrupt: duplicate codes")
    for lane, code in reg.items():
        if not re.fullmatch(r"[0-9a-z]{2}", str(code)):
            raise ValueError(f"lane registry corrupt: {lane}={code!r}")
    return reg

def save_reg(reg):
    tmp = f"{REG}.tmp{os.getpid()}"
    with open(tmp, "w") as fh:
        json.dump(reg, fh, indent=0, sort_keys=True); fh.flush(); os.fsync(fh.fileno())
    os.replace(tmp, REG)

def register_lane(lane):
    """Explicit registration only: locked, atomic, collision-checked."""
    with open(REG + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reg = load_reg() if os.path.exists(REG) else {}
        if lane in reg:
            return reg[lane]
        code, reg = _assign(lane, reg)
        save_reg(reg)
        return code

def lane_code(lane, reg=None, create=False):
    reg = load_reg() if reg is None else reg
    if lane in reg:
        return reg[lane], reg
    if not create:
        raise ValueError(f"unknown lane {lane!r}: pre-register it (micro.py register {lane})")
    return _assign(lane, reg)

def _assign(lane, reg):
    used = set(reg.values())
    # prefer initials-ish: first letters of hyphen parts, else scan base36
    parts = [p for p in re.split(r"[-_]", lane) if p]
    cands = []
    if len(parts) >= 2:
        cands.append((parts[0][0] + parts[1][0]).lower())
        cands += [(parts[0][0] + c).lower() for c in parts[1][1:]]
        cands += [(c + parts[1][0]).lower() for c in parts[0][1:]]
    if parts:
        cands.append(parts[0][:2].lower())
        cands += [(parts[0][0] + c).lower() for c in parts[0][2:]]
    cands += [a + b for a in B36 for b in B36]
    for c in cands:
        if len(c) == 2 and c not in used and all(ch in B36 for ch in c):
            reg[lane] = c
            return c, reg
    raise ValueError("lane registry full (1296)")

def lane_name(code, reg=None):
    reg = load_reg() if reg is None else reg
    for k, v in reg.items():
        if v == code:
            return k
    raise ValueError(f"unknown lane code {code!r}: not in registry (fail closed)")

def encode(level, status, lane, metric="", nxt="", ask="", escalate_to=None):
    code, _ = lane_code(lane)
    s = STATUS[status] if status in STATUS else status
    sc = REV_STATUS[s]
    out = f"{level}{sc}:{code}"
    if metric:
        out += "=" + metric.replace(" ", "")
    if nxt:
        nc = lane_code(nxt)[0] if len(nxt) > 2 else (nxt if lane_name(nxt) else nxt)
        out += ">" + nc
    if ask:
        out += "!" + ask.replace(" ", "-")
    if escalate_to is not None:
        out = f"^{escalate_to}" + out[1:] if out[0].isdigit() else f"^{escalate_to}" + out
        # ^4?:li!license  (level digit replaced by target)
    return out

MSG = re.compile(r"^(?:\^(\d))?(\d)?([wdbf\?nq]):([0-9a-z]{2})"
                 r"(?:=([^>!]+))?(?:>([0-9a-z]{2}|[a-z0-9-]+))?(?:!(.+))?$")
ROLL = re.compile(r"^(\d):((?:\d+[wdbf\?])+)")

def decode(msg):
    msg = msg.strip()
    m = ROLL.match(msg)
    if m and ":" in msg and not MSG.match(msg):
        counts = {s: int(n) for n, s in re.findall(r"(\d+)([wdbf\?])", m.group(2))}
        return {"kind": "rollup", "level": int(m.group(1)),
                "level_name": LEVEL_NAME[int(m.group(1))], "counts": counts}
    m = MSG.match(msg)
    if not m:
        raise ValueError(f"bad micro message: {msg!r}")
    esc, lvl, st, code, metric, nxt, ask = m.groups()
    return {"kind": "checkin",
            "level": int(lvl) if lvl else None,
            "level_name": LEVEL_NAME[int(lvl)] if lvl else None,
            "escalate_to": int(esc) if esc else None,
            "status": STATUS[st], "status_code": st,
            "emoji": STATUS_EMOJI[st],
            "lane": lane_name(code), "lane_code": code,
            "metric": metric or "", "next": lane_name(nxt) if nxt and len(nxt) == 2 else (nxt or ""),
            "ask": ask or ""}

def rollup(level, statuses):
    from collections import Counter
    c = Counter(REV_STATUS.get(s, s) for s in statuses)
    return f"{level}:" + "".join(f"{c[s]}{s}" for s in "wdbf?" if c.get(s))

def display(msg):
    d = decode(msg)
    if d["kind"] == "rollup":
        return f"{d['level_name']}: " + " ".join(
            f"{STATUS_EMOJI[s]}{n}" for s, n in d["counts"].items())
    s = f"{d['emoji']} {d['lane']} {d['status']}"
    if d["metric"]:
        s += f" ={d['metric']}"
    if d["next"]:
        s += f" ⏭️{d['next']}"
    if d["ask"]:
        s += f" !{d['ask']}"
    if d["escalate_to"] is not None:
        s += f" ⬆️{LEVEL_NAME[d['escalate_to']]}"
    return s

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "enc":   # enc level status lane [metric] [next] [ask]
        a = sys.argv[2:] + ["", "", ""]
        print(encode(int(a[0]), a[1], a[2], a[3], a[4], a[5]))
    elif cmd == "dec":
        print(json.dumps(decode(sys.argv[2])))
    elif cmd == "show":
        print(display(sys.argv[2]))
    elif cmd == "rollup":  # rollup level status...
        print(rollup(int(sys.argv[2]), sys.argv[3:]))
    elif cmd == "register":
        print(register_lane(sys.argv[2]))
    elif cmd == "lanes":
        print(json.dumps(load_reg(), indent=1, sort_keys=True))
    else:
        print(__doc__)
