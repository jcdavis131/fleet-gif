#!/usr/bin/env python3
"""fleet-gif shine v2.0.0: attention surfaces over decision.py. Stdlib only.

cards: 1-tap decision cards (copy exact hash-bound act command; links never
mutate). Synthesized needs_human cards are honest: their command first
records the proposal (propose --from-checkin, question-hash checked) and
only then acts on the recorded id -- there is no proposal to act on yet.
Cards show the true waiting total with a "+N more" footer when limited.
voice: <=28-word spoken summary. health: counts+freshness+MTTA, NO score.
Short/symbol asks surface like any other (decision.queue coverage is
exact-question only); markdown cards HTML-escape question/scope/labels
so "<$5?" renders as asked instead of vanishing as markup.
onboard: 60s seeded demo fixture. Unknown CoD reads unknown, never $0.
"""
import argparse, html, json, os, shlex, sys, time
import decision as D

def items(decisions, checkins, now, limit=5):
    return D.queue(D.read_rows(decisions), D.read_rows(checkins), now, limit)

def items_with_total(decisions, checkins, now, limit=5):
    """(shown items, total waiting): the limit must never masquerade
    as the total on a card or in the voice summary."""
    q = D.queue(D.read_rows(decisions), D.read_rows(checkins), now)
    return q[:limit], len(q)

def cod(i):
    if not i.get("cost_of_delay_reported_per_hour") and "unknown" in str(i.get("cost_of_delay_source","")):
        return "cost of delay unknown"
    s=f"${i['cost_of_delay_per_hour']:,.2f}/h, ${i['delay_cost_so_far']:,.2f} so far ({i['cost_of_delay_source']})"
    return s+(" [capped]" if i.get("cost_of_delay_capped") else "")

def _paths(decisions=None, checkins=None):
    out = ""
    if decisions and decisions != "decisions.jsonl":
        out += " --decisions " + shlex.quote(str(decisions))
    if checkins and checkins != "checkins.jsonl":
        out += " --checkins " + shlex.quote(str(checkins))
    return out

def cmd_for(i, opt, decisions=None, checkins=None):
    paths = _paths(decisions, checkins)
    if i.get("synthesized"):
        # No proposal recorded yet: record the check-in ask first
        # (refused if the ask changed since this card), then act on
        # the recorded id. Honest two-step, one paste.
        lane = i.get("propose_from_checkin") or \
            f"{i.get('agent','?')}/{i.get('lane','?')}"
        return ('id=$(./decision.sh%s propose --from-checkin %s '
                '--expect-question-hash %s --print-id) && '
                './decision.sh%s act approve "$id" --choice %s') % (
            paths, shlex.quote(str(lane)),
            shlex.quote(str(i.get("question_hash", ""))), paths,
            shlex.quote(str(opt.get("key", ""))))
    return "./decision.sh%s act approve %s --choice %s --expect-proposal-hash %s" % (
        paths, shlex.quote(str(i["id"])),
        shlex.quote(str(opt.get("key", ""))),
        shlex.quote(str(i.get("proposal_hash", ""))))

def handling_cmds(i, decisions=None, checkins=None):
    """Ack/claim/snooze commands for a recorded proposal. Synthesized
    items have nothing to ack yet -- record first via cmd_for."""
    if i.get("synthesized"):
        return []
    paths = _paths(decisions, checkins)
    did = shlex.quote(str(i["id"]))
    return [f"./decision.sh{paths} ack {did}",
            f"./decision.sh{paths} claim {did}",
            f"./decision.sh{paths} snooze {did} --hours 4"]

def _status(i):
    bits = []
    if i.get("acknowledged"):
        bits.append(f"acked by {i.get('acked_by')}")
    if i.get("claimed_by"):
        bits.append(f"claimed by {i['claimed_by']}")
    if i.get("snoozed"):
        bits.append(f"snoozed until {i.get('snoozed_until')}")
    if i.get("duplicate_count"):
        lanes = ", ".join(i.get("duplicate_lanes") or [])
        bits.append(f"+{i['duplicate_count']} duplicate(s)"
                    + (f" on {lanes}" if lanes else ""))
    return "; ".join(bits)

def _more(q, total):
    total = len(q) if total is None else total
    extra = total - len(q)
    return extra if extra > 0 else 0

def _chat_safe(t):
    # One line, no mention pings: chat is a paste surface.
    return " ".join(str(t).split()).replace("@", "@\u200b").replace("act approve", "act-approve")

def _md_safe(t):
    # One line, HTML-escaped: a symbol ask ("<$5?", "<details>...")
    # must render as the question the human was asked, never as
    # markup that hides it or injects a fake card/command. Commands
    # in backticks are not passed through here.
    return html.escape(" ".join(str(t).split()), quote=False)\
        .replace("`", "\\`")

def cards_md(q, now, total=None, decisions=None, checkins=None):
    if not q: return "# Decisions\n\nAll clear. Nothing needs you.\n"
    total = len(q) if total is None else total
    out=["# Decide first (%d waiting%s)" % (
        total, f", showing {len(q)}" if total > len(q) else ""), ""]
    for i in q:
        exp = "no expiry" if not i.get("expires_ts") else "expires in %dm"%max(0,(i["expires_ts"]-now)//60)
        out += [f"## {i['rank_position']}. {_md_safe(i['question'])}", f"- Lane: {_md_safe(i.get('agent','?'))}/{_md_safe(i.get('lane','?'))} · {exp} · {cod(i)}",
                f"- Scope: {_md_safe(i.get('scope',''))}", f"- Evidence: {_md_safe(', '.join(map(str,i.get('evidence',[]))) or 'none')}"]
        if _status(i): out.append("- Status: " + _md_safe(_status(i)))
        if i.get("ranking_demoted"): out.append("- Demoted: "+_md_safe("; ".join(i.get("demotion_reasons",[]))))
        if i.get("synthesized"):
            out.append("- Not recorded yet: the command records this "
                       "check-in ask as a proposal first, then acts.")
        for o in i.get("options",[]):
            out += [f"- **{_md_safe(o.get('label',o.get('key')))}** — {_md_safe(o.get('consequence',''))}", f"  `{cmd_for(i,o,decisions,checkins)}`"]
        for c in handling_cmds(i, decisions, checkins):
            out.append(f"  `{c}`")
        out.append("")
    if _more(q, total):
        out.append(f"+{_more(q, total)} more waiting "
                   f"(showing {len(q)} of {total})")
    return "\n".join(out)

def cards_html(q, now, total=None, decisions=None, checkins=None):
    e=html.escape
    total = len(q) if total is None else total
    body=[]
    if not q: body.append("<p>All clear. Nothing needs you.</p>")
    for i in q:
        opts="".join(f"<li><b>{e(str(o.get('label',o.get('key'))))}</b> — {e(str(o.get('consequence','')))}<br><code>{e(cmd_for(i,o,decisions,checkins))}</code></li>" for o in i.get("options",[]))
        ev=", ".join(e(str(x)) for x in i.get("evidence",[])) or "none"
        status = f"<p>Status: {e(_status(i))}</p>" if _status(i) else ""
        synth = ("<p>Not recorded yet: the command records this "
                 "check-in ask as a proposal first, then acts.</p>"
                 if i.get("synthesized") else "")
        handling = "".join(
            f"<br><code>{e(c)}</code>"
            for c in handling_cmds(i, decisions, checkins))
        body.append(f"<section><h2>{i['rank_position']}. {e(str(i['question']))}</h2><p>{e(str(i.get('agent','?')) )}/{e(str(i.get('lane','?')))} · {e(cod(i))}</p><p>Scope: {e(str(i.get('scope','')))}</p><p>Evidence: {ev}</p>{status}{synth}<ul>{opts}</ul>{handling}</section>")
    more = (f"<p>+{_more(q, total)} more waiting "
            f"(showing {len(q)} of {total})</p>"
            if _more(q, total) else "")
    head = f"Decide first ({total} waiting)" if q else "Decide first"
    return ("<!doctype html><meta charset=utf-8><title>Decide first</title>"
            f"<h1>{head}</h1>" + "".join(body) + more + "\n")

def cards_chat(q, now, total=None, decisions=None, checkins=None):
    """Chat-ready 1-tap cards: numbered options, exact act command each."""
    if not q: return "All clear. Nothing needs you.\n"
    total = len(q) if total is None else total
    out=[f"Decide first ({total} waiting"
         + (f", showing {len(q)}" if total > len(q) else "") + ")"]
    for i in q:
        exp = "no expiry" if not i.get("expires_ts") else (
            "expired" if i["expires_ts"]<=now else "expires in %dm"%((i["expires_ts"]-now)//60))
        out.append(f"\n{i['rank_position']}. {_chat_safe(i['question'])} [{_chat_safe(i.get('agent','?'))}/{_chat_safe(i.get('lane','?'))}, {exp}, {cod(i)}]")
        out.append(f"   Scope: {_chat_safe(i.get('scope',''))} · Evidence: {_chat_safe(', '.join(map(str,i.get('evidence',[]))) or 'none')}")
        if _status(i):
            out.append(f"   Status: {_chat_safe(_status(i))}")
        if i.get("synthesized"):
            out.append("   Not recorded yet: command records the "
                       "check-in ask first, then acts.")
        for n,o in enumerate(i.get("options",[]),1):
            out.append(f"   {n}) {_chat_safe(o.get('label',o.get('key')))} — {_chat_safe(o.get('consequence',''))}")
            out.append(f"      {cmd_for(i,o,decisions,checkins)}")
        for c in handling_cmds(i, decisions, checkins):
            out.append(f"      {c}")
    if _more(q, total):
        out.append(f"\n+{_more(q, total)} more waiting "
                   f"(showing {len(q)} of {total})")
    return "\n".join(out)+"\n"

def voice(q, total=None):
    total = len(q) if total is None else total
    if not q: s="All clear. Nothing needs you."
    else:
        i=q[0]; c="" if "unknown" in cod(i) else f" Delay costs ${i['cost_of_delay_per_hour']:,.0f} per hour."
        s=f"{total} decision{'s' if total>1 else ''} waiting. First: {i['question']}{c}"
    words=s.split()[:28]; s=" ".join(words)
    return {"script":s,"words":len(words),"est_seconds":round(len(words)/2.5,1),
            "source_ids":[i["id"] for i in q],"total_waiting":total}

def health(checkins, now, decisions=None):
    rows=D.read_rows(checkins); latest={}
    for r in rows:
        k=(r.get("agent"),r.get("lane"))
        if k not in latest or r.get("ts",0)>=latest[k].get("ts",0): latest[k]=r
    counts={}
    for r in latest.values(): counts[r.get("status","?")]=counts.get(r.get("status","?"),0)+1
    newest=max([r.get("ts",0) for r in latest.values()],default=0)
    out={"lanes":len(latest),"counts":counts,"freshness_seconds":max(0,now-newest) if newest else None,
            "note":"counts+freshness only; no health score (would bury exceptions)"}
    if decisions is not None:
        try:
            out["mtta"]=D.mtta(D.read_rows(decisions), now)
        except D.DecisionError as e:
            out["mtta_error"]=str(e)
    return out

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
    if a.cmd=="health": print(json.dumps(health(a.checkins,now,decisions=a.decisions),indent=1)); return 0
    q,total=items_with_total(a.decisions,a.checkins,now,getattr(a,"limit",5))
    if a.cmd=="voice": print(json.dumps(voice(q,total),indent=1)); return 0
    if a.format=="json":
        text=json.dumps({"total_waiting":total,"showing":len(q),
                         "more":_more(q,total),"items":q},indent=1)
    elif a.format=="html":
        text=cards_html(q,now,total,a.decisions,a.checkins)
    elif a.format=="chat":
        text=cards_chat(q,now,total,a.decisions,a.checkins)
    else:
        text=cards_md(q,now,total,a.decisions,a.checkins)
    if a.out:
        tmp=a.out+".tmp"
        with open(tmp,"w") as f: f.write(text)
        os.replace(tmp,a.out)
    else: print(text,end="" if text.endswith("\n") else "\n")
    return 0
if __name__=="__main__": sys.exit(main())
