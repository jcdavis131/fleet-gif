#!/usr/bin/env python3
"""fleet-gif shine v1.1: attention surfaces over decision.py. Stdlib only.

cards: 1-tap decision cards (copy exact hash-bound act command; links never
mutate). voice: <=28-word spoken summary. health: counts+freshness, NO score.
onboard: 60s seeded demo fixture. Unknown CoD reads unknown, never $0.
"""
import argparse, html, json, os, shlex, sys, time
import decision as D

def items(decisions, checkins, now, limit=5):
    return D.queue(D.read_rows(decisions), D.read_rows(checkins), now, limit)

def cod(i):
    if not i.get("cost_of_delay_reported_per_hour") and "unknown" in str(i.get("cost_of_delay_source","")):
        return "cost of delay unknown"
    s=f"${i['cost_of_delay_per_hour']:,.2f}/h, ${i['delay_cost_so_far']:,.2f} so far ({i['cost_of_delay_source']})"
    return s+(" [capped]" if i.get("cost_of_delay_capped") else "")

def cmd_for(i, opt):
    return "./decision.sh act approve %s --choice %s --expect-proposal-hash %s" % (
        shlex.quote(str(i["id"])), shlex.quote(str(opt.get("key",""))),
        shlex.quote(str(i.get("proposal_hash",""))))

def _chat_safe(t):
    # One line, no mention pings: chat is a paste surface.
    return " ".join(str(t).split()).replace("@", "@\u200b").replace("act approve", "act-approve")

def cards_md(q, now):
    if not q: return "# Decisions\n\nAll clear. Nothing needs you.\n"
    out=["# Decide first (%d waiting)"%len(q),""]
    for i in q:
        exp = "no expiry" if not i.get("expires_ts") else "expires in %dm"%max(0,(i["expires_ts"]-now)//60)
        out += [f"## {i['rank_position']}. {i['question']}", f"- Lane: {i.get('agent','?')}/{i.get('lane','?')} · {exp} · {cod(i)}",
                f"- Scope: {i.get('scope','')}", f"- Evidence: {', '.join(map(str,i.get('evidence',[]))) or 'none'}"]
        if i.get("ranking_demoted"): out.append("- Demoted: "+"; ".join(i.get("demotion_reasons",[])))
        for o in i.get("options",[]):
            out += [f"- **{o.get('label',o.get('key'))}** — {o.get('consequence','')}", f"  `{cmd_for(i,o)}`"]
        out.append("")
    return "\n".join(out)

def cards_html(q, now):
    e=html.escape
    body=[]
    if not q: body.append("<p>All clear. Nothing needs you.</p>")
    for i in q:
        opts="".join(f"<li><b>{e(str(o.get('label',o.get('key'))))}</b> — {e(str(o.get('consequence','')))}<br><code>{e(cmd_for(i,o))}</code></li>" for o in i.get("options",[]))
        ev=", ".join(e(str(x)) for x in i.get("evidence",[])) or "none"
        body.append(f"<section><h2>{i['rank_position']}. {e(str(i['question']))}</h2><p>{e(str(i.get('agent','?')) )}/{e(str(i.get('lane','?')))} · {e(cod(i))}</p><p>Scope: {e(str(i.get('scope','')))}</p><p>Evidence: {ev}</p><ul>{opts}</ul></section>")
    return "<!doctype html><meta charset=utf-8><title>Decide first</title><h1>Decide first</h1>"+"".join(body)+"\n"

def cards_chat(q, now):
    """Chat-ready 1-tap cards: numbered options, exact act command each."""
    if not q: return "All clear. Nothing needs you.\n"
    out=[f"Decide first ({len(q)} waiting)"]
    for i in q:
        exp = "no expiry" if not i.get("expires_ts") else (
            "expired" if i["expires_ts"]<=now else "expires in %dm"%((i["expires_ts"]-now)//60))
        out.append(f"\n{i['rank_position']}. {_chat_safe(i['question'])} [{_chat_safe(i.get('agent','?'))}/{_chat_safe(i.get('lane','?'))}, {exp}, {cod(i)}]")
        out.append(f"   Scope: {_chat_safe(i.get('scope',''))} · Evidence: {_chat_safe(', '.join(map(str,i.get('evidence',[]))) or 'none')}")
        for n,o in enumerate(i.get("options",[]),1):
            out.append(f"   {n}) {_chat_safe(o.get('label',o.get('key')))} — {_chat_safe(o.get('consequence',''))}")
            out.append(f"      {cmd_for(i,o)}")
    return "\n".join(out)+"\n"

def voice(q):
    if not q: s="All clear. Nothing needs you."
    else:
        i=q[0]; c="" if "unknown" in cod(i) else f" Delay costs ${i['cost_of_delay_per_hour']:,.0f} per hour."
        s=f"{len(q)} decision{'s' if len(q)>1 else ''} waiting. First: {i['question']}{c}"
    words=s.split()[:28]; s=" ".join(words)
    return {"script":s,"words":len(words),"est_seconds":round(len(words)/2.5,1),"source_ids":[i["id"] for i in q]}

def health(checkins, now):
    rows=D.read_rows(checkins); latest={}
    for r in rows:
        k=(r.get("agent"),r.get("lane"))
        if k not in latest or r.get("ts",0)>=latest[k].get("ts",0): latest[k]=r
    counts={}
    for r in latest.values(): counts[r.get("status","?")]=counts.get(r.get("status","?"),0)+1
    newest=max([r.get("ts",0) for r in latest.values()],default=0)
    return {"lanes":len(latest),"counts":counts,"freshness_seconds":max(0,now-newest) if newest else None,
            "note":"counts+freshness only; no health score (would bury exceptions)"}

def onboard(outdir, now):
    os.makedirs(outdir,exist_ok=True)
    dec=[{"v":1,"id":"demo-dec-1","event":"proposed","ts":now,"actor":"demo/agent",
      "question":"Ship the demo fix?","options":[{"key":"ship","label":"Ship","consequence":"demo only","default":True},
      {"key":"hold","label":"Hold","consequence":"stays blocked"}],
      "scope":"demo fixture only","agent":"demo","lane":"fix","class":"gate","evidence":["demo:checks-green"],
      "expires_ts":now+3600,"rank":{"blast":0.5,"urgency":0.5,"age":0.1,"value":0.5},"synthetic":True}]
    chk=[{"agent":"demo","lane":"fix","status":"blocked","note":"awaiting ship decision","ts":now,"seq":1}]
    for name,rows in [("decisions.jsonl",dec),("checkins.jsonl",chk)]:
        with open(os.path.join(outdir,name),"w") as f:
            for r in rows: f.write(json.dumps(r)+"\n")
    return {"dir":outdir,"next":[f"python3 shine.py --decisions {outdir}/decisions.jsonl --checkins {outdir}/checkins.jsonl cards",
            f"python3 shine.py --decisions {outdir}/decisions.jsonl --checkins {outdir}/checkins.jsonl voice"],
            "story":"needs-you -> card -> copy act command -> unblocked (synthetic demo)"}

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--decisions",default="decisions.jsonl"); ap.add_argument("--checkins",default="checkins.jsonl")
    ap.add_argument("--now",type=int); sub=ap.add_subparsers(dest="cmd",required=True)
    c=sub.add_parser("cards"); c.add_argument("--format",choices=("md","html","json","chat"),default="md"); c.add_argument("--limit",type=int,default=5); c.add_argument("--out")
    sub.add_parser("voice"); sub.add_parser("health")
    o=sub.add_parser("onboard"); o.add_argument("--out",default="demo-fleet")
    a=ap.parse_args(argv); now=a.now or int(time.time())
    if a.cmd=="onboard": print(json.dumps(onboard(a.out,now),indent=1)); return 0
    if a.cmd=="health": print(json.dumps(health(a.checkins,now),indent=1)); return 0
    q=items(a.decisions,a.checkins,now,getattr(a,"limit",5))
    if a.cmd=="voice": print(json.dumps(voice(q),indent=1)); return 0
    text=json.dumps(q,indent=1) if a.format=="json" else (cards_html(q,now) if a.format=="html" else (cards_chat(q,now) if a.format=="chat" else cards_md(q,now)))
    if a.out:
        tmp=a.out+".tmp"
        with open(tmp,"w") as f: f.write(text)
        os.replace(tmp,a.out)
    else: print(text,end="" if text.endswith("\n") else "\n")
    return 0
if __name__=="__main__": sys.exit(main())
