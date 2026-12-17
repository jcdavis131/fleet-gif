#!/usr/bin/env python3
"""Token-optimized fleet codec v2 (extends micro.py v1, does not replace it).

Measured lesson (cl100k BPE proxy, 2026-12-17): bytes != tokens.
Punctuation/digit clusters fragment (0d:oa=87%>oc = 12B but 9 tok);
common English words are 1 token (done/working/blocked); spaces merge
into the next token. So v2 wire = space-separated short fields:

  checkin : <lane> <status> [metric] [next-lane]     oa done 87 oc   (5 tok)
  blocked : <lane> b <slug>                          of b paths      (3 tok)
  rollup  : w<n> d<n> b<n> f<n> ?<n>                 w3 d2 b1        (6 tok)
  escalate: ? <slug>                                 ? license       (2 tok)
  task    : <lane> G <goal> M <metric> K <kill> N <next>
            oa G agr M 85 K 85 N oc
Level is implicit from channel (worker->lead etc.); add L<n> only
when a message crosses levels out of band. Emoji display-only:
✅=2 tok, ▶️=3, ⛔=3, 💥=2, 🙋=3, ⏭️=4 vs ASCII status 1 tok in context.
v1 micro.py stays for disk/GIF byte-minimal form; v2 is agent wire.
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import micro

DICT = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "micro-dict.json")))
WORDS = DICT["words"]
REV = {v: k for k, v in WORDS.items()}
STATUS_WORD = {"w": "working", "d": "done", "b": "b", "f": "fail",
               "?": "?", "n": "next", "q": "q"}

def abbrev(text):
    return " ".join(WORDS.get(w, w) for w in text.lower().split())

def expand(text):
    return " ".join(REV.get(w, w) for w in text.split())

def checkin(lane, status, metric="", nxt="", ask=""):
    code, _ = micro.lane_code(lane)
    s = STATUS_WORD.get(status, status)
    parts = [code, s]
    if ask:
        parts.append(ask.replace("-", " "))
    if metric:
        parts.append(str(metric).rstrip("%"))
    if nxt:
        nc = micro.lane_code(nxt)[0] if len(nxt) > 2 else (nxt if micro.lane_name(nxt) else nxt)
        parts.append(nc)
    return " ".join(parts)

def rollup(counts):  # dict status-char -> n
    return " ".join(f"{s}{counts[s]}" for s in "wdbf?" if counts.get(s))

def escalate(ask):
    return "? " + ask.replace("-", " ")

def task(lane, goal, metric, kill, nxt=""):
    """Goal->task decomposition, executable template.
    G outcome, M metric bar, K kill threshold, N next lane on done."""
    code, _ = micro.lane_code(lane)
    out = f"{code} G {abbrev(goal)} M {metric} K {kill}"
    if nxt:
        nc = micro.lane_code(nxt)[0] if len(nxt) > 2 else (nxt if micro.lane_name(nxt) else nxt)
        out += f" N {nc}"
    return out

def decode(msg):
    p = msg.strip().split()
    if p and p[0] == "?":
        return {"kind": "escalate", "ask": " ".join(p[1:])}
    if p and all(re.fullmatch(r"[wdbf\?]\d+", x) for x in p):
        return {"kind": "rollup",
                "counts": {x[0]: int(x[1:]) for x in p}}
    if len(p) >= 2 and p[1] == "G":
        d = {"kind": "task", "lane": micro.lane_name(p[0])}
        key = "goal"
        for x in p[2:]:
            if x in ("M", "K", "N"):
                key = {"M": "metric", "K": "kill", "N": "next"}[x]
                d[key] = ""
            else:
                d[key] = (d.get(key, "") + " " + x).strip()
        if "goal" in d:
            d["goal"] = expand(d["goal"])
        if d.get("next"):
            d["next"] = micro.lane_name(d["next"])
        return d
    if len(p) >= 2:
        return {"kind": "checkin", "lane": micro.lane_name(p[0]),
                "status": p[1], "rest": p[2:]}
    raise ValueError(f"bad v2 message: {msg!r}")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    a = sys.argv[2:]
    if cmd == "chk":
        print(checkin(a[0], a[1], *(a[2:] + ["", "", ""])[:3]))
    elif cmd == "task":
        print(task(a[0], a[1], a[2], a[3], a[4] if len(a) > 4 else ""))
    elif cmd == "dec":
        print(json.dumps(decode(" ".join(a))))
    elif cmd == "abbr":
        print(abbrev(" ".join(a)))
    else:
        print(__doc__)
