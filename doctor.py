#!/usr/bin/env python3
"""Terse fleet doctor: one line triage + stale/exception lanes only.
Usage: python3 doctor.py [checkins.jsonl] [--stale-min 60]
Exit 1 if needs_human/failed/stale-working present, else 0."""
import json,sys,time,collections
path=sys.argv[1] if len(sys.argv)>1 and not sys.argv[1].startswith("-") else "checkins.jsonl"
stale_min=60
if "--stale-min" in sys.argv: stale_min=int(sys.argv[sys.argv.index("--stale-min")+1])
latest={}
try: lines=open(path).read().splitlines()
except OSError as e: print(f"doctor: cannot read {path}: {e}"); sys.exit(2)
err=0
for line in lines:
 if not line.strip(): continue
 try: r=json.loads(line)
 except Exception: err+=1; continue
 if r.get("status")=="needs-human": r["status"]="needs_human"
 latest[(r.get("agent"),r.get("lane"))]=r
now=int(time.time()); c=collections.Counter(r["status"] for r in latest.values())
stale=[r for r in latest.values() if r["status"]=="working" and now-r["ts"]>stale_min*60]
print(f"triage !{c['needs_human']} F{c['failed']} B{c['blocked']} W{c['working']} D{c['done']} S{len(stale)} E{err} lanes={len(latest)}")
for r in sorted(latest.values(),key=lambda r:r["ts"]):
 age=(now-r["ts"])//60
 if r["status"] in ("needs_human","failed") or r in stale:
  print(f"{r['status']} {r['agent']}/{r['lane']} age={age}m {r.get('note','')[:80]}")
sys.exit(1 if c["needs_human"] or c["failed"] or stale else 0)
