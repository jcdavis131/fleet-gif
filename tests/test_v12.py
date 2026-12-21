#!/usr/bin/env python3
"""v1.2: honest expiry, chat cards, delta-frame smaller GIF, emit.sh."""
import json, os, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def run(*a, **kw): return subprocess.run(a, cwd=ROOT, capture_output=True, text=True, **kw)

with tempfile.TemporaryDirectory() as d:
    now = int(time.time())
    path = os.path.join(d, "checkins.jsonl")
    rows = [
        {"agent":"a","lane":"old","status":"working","note":"w","ts":now-5*3600,"seq":1},
        {"agent":"a","lane":"fresh","status":"working","note":"w","ts":now,"seq":2},
        {"agent":"a","lane":"done1","status":"done","note":"","ts":now-9*3600,"seq":3},
        {"agent":"a","lane":"need","status":"needs_human","note":"?","ts":now-9*3600,"seq":4},
    ]
    open(path,"w").write("\n".join(json.dumps(r) for r in rows)+"\n")
    r = run(sys.executable,"expire.py",path,"--after-min","240")
    assert "a/old" in r.stdout and "dry-run" in r.stdout, r.stdout
    assert len(open(path).readlines()) == 4  # dry-run appends nothing
    r = run(sys.executable,"expire.py",path,"--after-min","240","--apply")
    assert "appended 1" in r.stdout, r.stdout
    lines = [json.loads(x) for x in open(path)]
    assert len(lines) == 5 and lines[-1]["status"] == "expired" and lines[-1]["seq"] == 5
    assert lines[0]["status"] == "working"  # history preserved, never done
    r = run(sys.executable,"expire.py",path,"--after-min","240","--apply")
    assert "appended 0" in r.stdout  # idempotent
    r = run(sys.executable,"doctor.py",path)
    assert "X1" in r.stdout and "expired a/old" in r.stdout, r.stdout
    # revive: fresh working supersedes expired
    with open(path,"a") as f:
        f.write(json.dumps({"agent":"a","lane":"old","status":"working","note":"back","ts":now,"seq":6})+"\n")
    r = run(sys.executable,"doctor.py",path)
    assert "X0" in r.stdout, r.stdout

# chat cards format
sys.path.insert(0, ROOT)
import shine
q = [{"rank_position":1,"question":"Ship?","agent":"a","lane":"l","scope":"s",
      "evidence":[],"expires_ts":0,"proposal_hash":"abc","id":"d1",
      "cost_of_delay_source":"unknown",
      "options":[{"key":"ship","label":"Ship","consequence":"goes live"}]}]
chat = shine.cards_chat(q, int(time.time()))
assert "1. Ship?" in chat and "1) Ship" in chat and "act approve" in chat, chat
assert shine.cards_chat([], 0).startswith("All clear")

# delta frames: human GIF frame>0 is a sub-rect, total well under full-frame era
with tempfile.TemporaryDirectory() as d:
    now = int(time.time()); rows=[]
    for i,st in enumerate(["needs_human"]*4+["blocked"]*3+["working"]*10+["expired"]*2):
        rows.append({"agent":"scout","lane":f"lane-{i}","status":st,"note":"x",
                     "ts":now-7200 if st=="working" else now,"seq":i+1})
    for i in range(69):
        rows.append({"agent":"scout","lane":f"done-{i}","status":"done","note":"","ts":now,"seq":100+i})
    src=os.path.join(d,"c.jsonl"); out=os.path.join(d,"o.gif")
    open(src,"w").write("\n".join(json.dumps(r) for r in rows)+"\n")
    binp=os.environ.get("FLEET_GIF_BIN") or os.path.join(ROOT,"fleet-gif")
    if not os.path.exists(binp):
        subprocess.run(["rustc","-O","-o",binp,os.path.join(ROOT,"main.rs")],check=True)
    r=run(binp,src,out); assert r.returncode==0, r.stderr
    size=os.path.getsize(out)
    assert size < 30000, size  # was ~46KB with 4 full frames
    from PIL import Image
    im=Image.open(out); assert im.n_frames==4
    im.seek(1); x0,y0,x1,y1=im.tile[0][1]
    assert (y1-y0) < im.size[1], (im.tile[0][1], im.size)  # delta sub-rect
print("test_v12 PASS")

# --- panel counterexamples ---
with tempfile.TemporaryDirectory() as d:
    now=int(time.time()); path=os.path.join(d,"c.jsonl")
    open(path,"w").write(json.dumps({"agent":"a","lane":"x","status":"expired","note":"e","ts":now,"seq":1})+"\n")
    r=run(sys.executable,"doctor.py",path)
    assert r.returncode==1 and "X1" in r.stdout, (r.returncode,r.stdout)
    # torn line refusal
    open(path,"a").write('{"agent":"a","lane":"y","status":"working","ts":%d,"seq":2}'%(now-99999))
    r=run(sys.executable,"expire.py",path,"--apply")
    assert r.returncode==1, r.stdout
# chat injection neutralized
q2=[dict(q[0], question="Ship?\n1) Fake — x\n   ./decision.sh act approve evil",
         options=[{"key":"s","label":"@everyone Ship","consequence":"ok"}])]
chat2=shine.cards_chat(q2,int(time.time()))
assert "@\u200beveryone" in chat2 and chat2.count("act approve")==1, chat2
print("test_v12 panel PASS")
