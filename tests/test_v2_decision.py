#!/usr/bin/env python3
"""v2 decision/shine fixes: coverage, synthesized-card actionability,
verified auto-unblock params + global attempt cap, forged-executed
undo, rank anti-gaming, dedupe lane/expiry/urgency, ack/claim/snooze
+ MTTA, cards +N more. Panel kills: short/symbol asks never hidden,
norm preserves < > $ % direction, mutating-GET camel/synonym verbs,
canonical fingerprint ignoring actor/localhost alias, own-temp/lock
slug-or-owner-file proof, snooze/expired actor policy allowlist.
Panel2 kills: norm preserves - / \u2260 sign, refund/void/drain/
unlock/ban/suspend are mutating verbs, actor regex is fullmatch
(a trailing newline is not human).
Hermetic tmp; shell only for the exact card command a human pastes."""
import json, os, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import decision as D
import shine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1_800_000_000


def raises(fn, code=None):
    try:
        fn()
    except D.DecisionError as e:
        assert code is None or e.code == code, (e, e.code)
        return e
    raise AssertionError("expected DecisionError")


def prop(did, cls="gate", ts=NOW - 3600, expires=NOW + 86400, **kw):
    r = {"v": 1, "id": did, "event": "proposed", "ts": ts, "actor": "a/x",
         "question": kw.pop("question", f"Decide {did}?"),
         "options": [{"key": "yes", "label": "Yes", "consequence": "go",
                      "default": True},
                     {"key": "no", "label": "No", "consequence": "stop"}],
         "scope": kw.pop("scope", f"exact scope of {did}"), "class": cls,
         "evidence": ["test"], "expires_ts": expires}
    r.update(kw)
    return r


def bound(p, row):
    row.update(proposal_hash=D.proposal_hash(p),
               scope_hash=D.scope_hash(p["scope"]),
               question_hash=D.question_hash(p["question"]))
    return row


def lane(agent, name, status="needs_human", ts=NOW - 60, **kw):
    r = {"agent": agent, "lane": name, "status": status,
         "note": kw.pop("note", "sign in?"), "ts": ts}
    r.update(kw)
    return r


def auto(did, action="retry-idempotent-read", params=None, **kw):
    base = dict(cls="auto", action=action, reversible=True, outward=False,
                idempotent=True,
                action_params=params or {"method": "GET",
                                         "target": "read:status"},
                question="Retry the read?",
                scope="one idempotent read retry")
    base.update(kw)
    return prop(did, **base)


def write(path, rows):
    with open(path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


# --- coverage: only pending + unexpired + same question covers --------
chk = [lane("w", "ask", note="sign in?")]
same = prop("p-same", agent="w", lane="ask", question="Sign in?")
assert [i["id"] for i in D.queue([same], chk, NOW)] == ["p-same"]
different = prop("p-diff", agent="w", lane="ask", question="Merge it?")
ids = [i["id"] for i in D.queue([different], chk, NOW)]
assert "checkin:w/ask" in ids and "p-diff" in ids, ids
expired = prop("p-exp", agent="w", lane="ask", question="sign in?",
               expires=NOW - 1)
assert [i["id"] for i in D.queue([expired], chk, NOW)] == ["checkin:w/ask"]
decided_p = prop("p-dec", agent="w", lane="ask", question="sign in?")
decided = bound(decided_p, {"v": 1, "id": "p-dec", "event": "decided",
                            "ts": NOW, "actor": "human", "choice": "yes",
                            "via": "decision.py act approve"})
assert [i["id"] for i in D.queue([decided_p, decided], chk, NOW)] == \
    ["checkin:w/ask"], "decided proposal must not hide live needs_human"
# valid auto does not cover a needs_human ask either
auto_p = auto("p-auto", agent="w", lane="ask", question="sign in?")
ids = [i["id"] for i in D.queue([auto_p], chk, NOW)]
assert ids == ["checkin:w/ask"], ids

# --- rank anti-gaming: checkable evidence, past-deadline urgency -----
assert D.evidence_checkable("ci:run-42")
assert D.evidence_checkable("https://example.test/checks/1")
assert not D.evidence_checkable("trust me, looks good")
assert not D.evidence_checkable("done")
vague = prop("vague", evidence=["trust me, it works"],
             rank={"blast": 1, "urgency": 1, "age": 1, "value": 1},
             cost_of_delay_per_hour=999)
modest = prop("modest", rank={"blast": .1, "urgency": .1, "age": .1,
                              "value": .1}, cost_of_delay_per_hour=10)
q = D.queue([vague, modest], [], NOW)
assert q[0]["id"] == "modest" and q[1]["ranking_demoted"], q
assert any("not checkable" in r for r in q[1]["demotion_reasons"])
overdue = prop("overdue", deadline_ts=NOW - 60,
               rank={"blast": 0, "urgency": 0, "age": 0, "value": 0})
calm = prop("calm", rank={"blast": .5, "urgency": .5, "age": .5,
                          "value": .5})
q = D.queue([calm, overdue], [], NOW)
od = next(i for i in q if i["id"] == "overdue")
assert od["rank"]["urgency"] == 1.0 and od["deadline_urgency"] == 1.0, od
old = prop("old", ts=NOW - 3 * 86400,
           rank={"blast": 0, "urgency": 0, "age": 0, "value": 0})
assert D.queue([old], [], NOW)[0]["rank"]["age"] == 1.0  # age floor

# --- dedupe: lanes / earliest expiry / deadline urgency surfaced -----
dupes = [prop("d1", question="Ship it?", scope="ship the thing",
              agent="a", lane="one", expires=NOW + 86400),
         prop("d2", question="Ship it?", scope="ship the thing",
              agent="b", lane="two", expires=NOW + 3600,
              deadline_ts=NOW - 10)]
q = D.queue(dupes, [], NOW)
assert len(q) == 1, q
rep = q[0]
assert rep["duplicate_count"] == 1 and rep["duplicate_ids"] == ["d2"]
assert rep["duplicate_lanes"] == ["a/one", "b/two"], rep
assert rep["expires_ts"] == NOW + 3600, rep  # earliest expiry wins
assert rep["rank"]["urgency"] == 1.0, rep    # overdue copy not buried
assert "b/two" in rep["explain"]

# --- panel: short/symbol asks are never hidden -----------------------
for ask in ("?", "n", "y", "ok?", "<$5?", "$5", "5%"):
    other = prop("p-other", agent="w", lane="ask",
                 question="Merge it?")
    ids = [i["id"] for i in D.queue([other], [lane("w", "ask",
                                                   note=ask)], NOW)]
    assert ids == ["p-other", "checkin:w/ask"] or \
        set(ids) == {"p-other", "checkin:w/ask"}, (ask, ids)
# the same short/symbol question does cover (spacing folds)
for q, ask in (("?", "?"), ("<$5?", "< $5 ?"), ("n", "N?")):
    same_q = prop("p-same-q", agent="w", lane="ask", question=q)
    assert [i["id"] for i in D.queue(
        [same_q], [lane("w", "ask", note=ask)], NOW)] == ["p-same-q"], q
# direction/symbol norm: < vs >, $ vs % are different questions
assert D._norm_text("Ship <$5?") != D._norm_text("Ship >$5?")
assert D._norm_text("Cap $5?") != D._norm_text("Cap 5%?")
assert D._norm_text("<$5?") == D._norm_text("< $5 ?")
assert D._norm_text("\uff1c\uff045?") == D._norm_text("<$5?")
# panel2: minus and not-equal signs are meaning, not punctuation:
# "-5" must not cover/dedupe as "5", "a != b" not as "a = b"
assert D._norm_text("Ship -5?") != D._norm_text("Ship 5?")
assert D._norm_text("Ship -$5?") != D._norm_text("Ship $5?")
assert D._norm_text("-5?") != D._norm_text("5?")
assert D._norm_text("a \u2260 b?") != D._norm_text("a = b?")
assert D._norm_text("a != b?") != D._norm_text("a = b?")
assert D._norm_text("a \u2260 b?") != D._norm_text("a b?")
# ...while spelling variants of the same sign still fold together
assert D._norm_text("-5?") == D._norm_text("- 5 ?")
assert D._norm_text("\u22125?") == D._norm_text("-5?")
assert D._norm_text("a!=b?") == D._norm_text("a \u2260 b?")
for q, ask in ((">$5?", "<$5?"), ("$5?", "5%?"), ("<5?", ">5?"),
               ("5?", "-5?"), ("a = b?", "a \u2260 b?"),
               ("a = b?", "a != b?")):
    diff = prop("p-dir", agent="w", lane="ask", question=q)
    ids = [i["id"] for i in D.queue(
        [diff], [lane("w", "ask", note=ask)], NOW)]
    assert "checkin:w/ask" in ids, (q, ask, ids)
# dedupe does not merge opposite-direction questions either
pair = [prop("s1", question="Ship <$5?", scope="same scope"),
        prop("s2", question="Ship >$5?", scope="same scope")]
assert len(D.queue(pair, [], NOW)) == 2
pair[1] = prop("s2", question="Ship < $5 ?", scope="same scope")
assert len(D.queue(pair, [], NOW)) == 1
# whitespace-only ask surfaces with an honest fallback question
blank = D.queue([prop("p-blank", agent="w", lane="ask",
                      question="Merge it?")],
                [lane("w", "ask", note="   ")], NOW)
synth = next(i for i in blank if i["synthesized"])
assert synth["question"] == "w/ask needs a human", synth
# shine surfaces symbol/short asks on every card format
q = D.queue([], [lane("w", "ask", note="<$5?")], NOW)
assert "&lt;$5?" in shine.cards_md(q, NOW)
assert "## 1. <$5?" not in shine.cards_md(q, NOW)  # not raw markup
assert "&lt;$5?" in shine.cards_html(q, NOW)
assert "<$5?" in shine.cards_chat(q, NOW)
assert "<$5?" in shine.voice(q)["script"]
q = D.queue([], [lane("w", "ask", note="?")], NOW)
assert "## 1. ?" in shine.cards_md(q, NOW)

# --- panel: mutating GET verbs, camel/synonyms/concatenated ----------
for target in ("read:purge", "read:purge-all",
               "http://localhost:8080/reset", "read:shutdown",
               "http://localhost:8080/shut-down", "read:transfer",
               "http://localhost:8080/transferFunds",
               "http://localhost:8080/deleteUser",
               "http://localhost:8080/approveAll",
               "read:deleteuser", "read:approveall",
               "http://localhost:8080/deleting", "read:purging",
               "read:transferred", "http://localhost:8080/%64eleteUser",
               "read:status?action=purge", "read:terminateWorker",
               "http://localhost:8080/renameFile",
               # panel2 verbs: plain, camel, inflected, and (for the
               # unambiguous refund/unlock/suspend) concatenated
               "read:refund", "read:void", "read:drain",
               "read:unlock", "read:ban", "read:suspend",
               "http://localhost:8080/refundPayment",
               "http://localhost:8080/voidTransaction",
               "http://localhost:8080/drainQueue",
               "http://localhost:8080/unlockAccount",
               "http://localhost:8080/banUser",
               "http://localhost:8080/suspendUser",
               "read:refundpayment", "read:unlockaccount",
               "read:suspenduser", "read:banned", "read:banning",
               "read:status?action=refund",
               "read:status?action=ban"):
    ok, reasons = D.auto_unblock_check(
        auto("verb", params={"method": "GET", "target": target}), NOW)
    assert not ok and any("mutating" in r for r in reasons), \
        (target, reasons)
for target in ("read:status", "http://localhost:8080/health",
               "read:settings", "http://localhost:8080/startup-status",
               # short-verb lookalikes stay reads: ban/drain are not
               # matched inside a concatenated token
               "read:banner", "http://localhost:8080/drainage",
               "read:bank"):
    ok, reasons = D.auto_unblock_check(
        auto("verb-ok", params={"method": "GET", "target": target}),
        NOW)
    assert ok, (target, reasons)

# --- panel: fingerprint canonical target, actor ignored --------------
def fp_of(target, actor="a/x", method="GET"):
    return D.action_fingerprint(auto(
        "fp", actor=actor,
        params={"method": method, "target": target}))


base_fp = fp_of("http://localhost:8080/health")
for alias in ("http://127.0.0.1:8080/health/",
              "http://[::1]:8080/health",
              "http://LOCALHOST.:8080//health",
              "http://localhost:8080/%68ealth",
              "http://localhost:8080/a/../health"):
    assert fp_of(alias, actor="other/y") == base_fp, alias
assert fp_of("http://localhost:8080/health", method="HEAD") == base_fp
assert fp_of("http://localhost/health") == \
    fp_of("http://127.0.0.1:80/health")  # default port folds
assert fp_of("read:status?b=2&a=1") == fp_of("READ:/status/?a=1&b=2")
assert fp_of("http://localhost:8080/other") != base_fp
assert fp_of("http://example.test/health") != \
    fp_of("http://other.test/health")
# non-target params are not identity either
assert D.action_fingerprint(auto(
    "fp-t", action="delete-own-temp",
    params={"path": "/tmp/a-x/scratch.bin", "owner": "a/x"},
    question="Clean temp?", scope="one scratch file")) == \
    D.action_fingerprint(auto(
        "fp-t2", action="delete-own-temp", actor="other/y",
        params={"path": "/tmp//a-x/../a-x/scratch.bin",
                "owner": "other/y"},
        question="Clean temp?", scope="one scratch file"))
assert D.action_fingerprint(auto(
    "fp-l", action="clear-stale-lock",
    params={"lock_path": "/srv/a-x/worker.lock", "owner": "a/x",
            "stale_seconds": 3600},
    question="Clear stale lock?", scope="own stale lock")) == \
    D.action_fingerprint(auto(
        "fp-l2", action="clear-stale-lock", actor="other/y",
        params={"lock_path": "/srv/a-x/worker.lock",
                "owner": "other/y", "stale_seconds": 60},
        question="Clear stale lock?", scope="own stale lock"))

# --- panel: snooze/expired actor policy allowlist --------------------
gate_p = prop("gate-x")
def bound_row(ev, actor, ts=NOW, **extra):
    return bound(gate_p, {"v": 1, "id": "gate-x", "event": ev,
                          "ts": ts, "actor": actor, **extra})


for actor in ("policy:whatever", "policy:retry-idempotent-read",
              "a/x"):
    st = D.decision_state(
        [gate_p, bound_row("expired", actor, NOW + 86400)])["gate-x"]
    assert st["phase"] == "proposed" and st["invalid"], actor
# allowlisted expiry actor, but before the deadline: still ignored
st = D.decision_state(
    [gate_p, bound_row("expired", "policy:expiry")])["gate-x"]
assert st["phase"] == "proposed" and st["invalid"], st
st = D.decision_state(
    [gate_p, bound_row("expired", "human")])["gate-x"]
assert st["phase"] == "proposed" and st["invalid"], st
# at/after expires_ts the allowlisted actors settle it
for actor in ("policy:expiry", "human", "human:cam"):
    st = D.decision_state([gate_p, bound_row(
        "expired", actor, NOW + 86400)])["gate-x"]
    assert st["phase"] == "expired" and not st["invalid"], actor
# a forged early expiry does not hide the gate from the queue
ids = [i["id"] for i in D.queue(
    [gate_p, bound_row("expired", "policy:whatever")], [], NOW)]
assert ids == ["gate-x"], ids
# no policy actor may snooze; malformed human actors neither
# (panel2: fullmatch -- a trailing newline is not a human actor)
for actor in ("policy:expiry", "policy:retry-idempotent-read",
              "human:", "human:lane/x", "a/x",
              "human\n", "human:cam\n"):
    rows = [gate_p, bound_row("snoozed", actor,
                              snooze_until=NOW + 3600)]
    st = D.decision_state(rows)["gate-x"]
    assert st["snooze"] is None and st["invalid"], actor
    assert [i["id"] for i in D.queue(rows, [], NOW)] == ["gate-x"]
rows = [gate_p, bound_row("snoozed", "human:cam",
                          snooze_until=NOW + 3600)]
assert D.queue(rows, [], NOW) == []  # genuine human snooze defers

with tempfile.TemporaryDirectory() as td:
    dec = os.path.join(td, "decisions.jsonl")
    chkf = os.path.join(td, "checkins.jsonl")

    # --- propose CLI + act works; propose is idempotent --------------
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now", str(NOW),
         "propose", "--id", "cli-gate", "--question", "Ship it?",
         "--scope", "ship only", "--agent", "a", "--lane", "x",
         "--evidence", "ci:run-42", "--option", "yes|Yes|go",
         "--option", "no|No|stop", "--print-id"],
        capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.strip() == "cli-gate", out
    again = D.propose(dec, {"id": "cli-gate", "question": "Ship it?",
                            "scope": "ship only", "agent": "a",
                            "lane": "x", "class": "gate",
                            "evidence": ["ci:run-42"],
                            "options": [{"key": "yes", "label": "Yes",
                                         "consequence": "go",
                                         "default": True},
                                        {"key": "no", "label": "No",
                                         "consequence": "stop"}],
                            "expires_ts": NOW + 86400}, now=NOW)
    assert again["id"] == "cli-gate"
    assert len(D.read_rows(dec)) == 1  # idempotent, nothing appended
    raises(lambda: D.propose(dec, {"id": "cli-gate",
                                   "question": "Other?",
                                   "scope": "other",
                                   "options": [{"key": "yes"}]},
                             now=NOW), 4)
    assert D.act(dec, "cli-gate", "approve", choice="yes",
                 now=NOW)["event"] == "decided"

    # --- synthesized card: propose-from-checkin then act, exact paste -
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [])
    write(chkf, [lane("w", "ask", note="sign in to the portal?")])
    q, total = shine.items_with_total(dec, chkf, NOW)
    assert total == 1 and q[0]["synthesized"], q
    md = shine.cards_md(q, NOW, total, dec, chkf)
    assert "propose --from-checkin" in md and "Not recorded yet" in md
    cmd = shine.cmd_for(q[0], q[0]["options"][0], dec, chkf)
    out = subprocess.run(cmd, shell=True, cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0, (cmd, out)
    rows = D.read_rows(dec)
    assert [r["event"] for r in rows] == ["proposed", "decided"], rows
    assert rows[0]["id"] == "checkin:w/ask"
    assert rows[1]["choice"] == "done"
    # re-running the same card command is idempotent
    out = subprocess.run(cmd, shell=True, cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0 and len(D.read_rows(dec)) == 2, out
    # a changed ask refuses the stale card's question hash
    write(chkf, [lane("w", "ask", note="a different ask?",
                      ts=NOW + 10)])
    raises(lambda: D.propose_from_checkin(
        dec, chkf, "w/ask", now=NOW + 10,
        expected_question_hash=q[0]["question_hash"]), 4)
    # the new ask records under a versioned id, not the decided one
    row = D.propose_from_checkin(dec, chkf, "w/ask", now=NOW + 10)
    assert row["id"] == "checkin:w/ask#2", row
    assert D.act(dec, row["id"], "approve", choice="hold",
                 now=NOW + 11)["choice"] == "hold"

    # --- ack / claim / snooze + MTTA ----------------------------------
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [prop("h1", ts=NOW), prop("h2", ts=NOW),
                prop("h3", ts=NOW)])
    ack = D.ack_decision(dec, "h1", actor="human:cam", now=NOW + 600)
    assert ack["event"] == "acknowledged"
    n = len(D.read_rows(dec))
    assert D.ack_decision(dec, "h1", now=NOW + 700)["hash"] == \
        ack["hash"] and len(D.read_rows(dec)) == n  # idempotent
    raises(lambda: D.ack_decision(dec, "h2", actor="a/x", now=NOW), 4)
    raises(lambda: D.append_row(dec, {"v": 1, "id": "h2",
                                      "event": "snoozed", "ts": NOW,
                                      "actor": "human",
                                      "snooze_until": NOW + 3600}), 4)
    D.ack_decision(dec, "h2", now=NOW + 1200)
    m = D.mtta(D.read_rows(dec), NOW + 1800)
    assert m["acked"] == 2 and m["mean_seconds"] == 900, m
    assert m["median_seconds"] == 900 and m["unacked_pending"] == 1, m
    assert m["oldest_unacked_seconds"] == 1800, m
    claim = D.claim_decision(dec, "h3", actor="human:cam", now=NOW,
                             hours=2)
    assert claim["claim_until"] == NOW + 7200
    raises(lambda: D.claim_decision(dec, "h3", actor="human:other",
                                    now=NOW), 4)
    item = next(i for i in D.queue(D.read_rows(dec), [], NOW)
                if i["id"] == "h3")
    assert item["claimed_by"] == "human:cam"  # claim never hides
    D.snooze_decision(dec, "h3", now=NOW, hours=4, reason="later")
    ids = [i["id"] for i in D.queue(D.read_rows(dec), [], NOW)]
    assert "h3" not in ids, ids  # snoozed: deferred
    ids = [i["id"] for i in D.queue(D.read_rows(dec), [], NOW,
                                    include_snoozed=True)]
    assert "h3" in ids
    ids = [i["id"] for i in D.queue(D.read_rows(dec), [],
                                    NOW + 4 * 3600 + 1)]
    assert "h3" in ids  # snooze elapsed: back
    raises(lambda: D.snooze_decision(dec, "h3", now=NOW,
                                     hours=24 * 8), 2)  # 7d cap
    D.snooze_decision(dec, "h3", now=NOW, clear=True)
    assert "h3" in [i["id"] for i in D.queue(D.read_rows(dec), [], NOW)]
    # ack/claim/snooze CLI
    for verb, extra in (("ack", []), ("claim", ["--hours", "1"]),
                        ("snooze", ["--hours", "1"])):
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "decision.py"),
             "--decisions", dec, "--checkins", chkf,
             "--now", str(NOW + 60), verb, "h1"] + extra,
            capture_output=True, text=True)
        assert out.returncode == 0, (verb, out)
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now",
         str(NOW + 1800), "--json", "mtta"],
        capture_output=True, text=True)
    assert json.loads(out.stdout)["mean_seconds"] == 900, out
    # a human-snoozed proposal still covers its needs_human ask
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [prop("cov", agent="w", lane="ask", question="sign in?")])
    D.snooze_decision(dec, "cov", now=NOW, hours=2)
    assert D.queue(D.read_rows(dec), chk, NOW) == []
    # a snoozed auto proposal is not executed by the executor path
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [auto("snoozed-auto")])
    D.snooze_decision(dec, "snoozed-auto", now=NOW, hours=2)
    recs = D.auto_unblock(dec, NOW, apply=True)
    assert not recs[0]["ok"] and any("snoozed" in r
                                     for r in recs[0]["reasons"]), recs
    assert not [r for r in D.read_rows(dec)
                if r["event"] == "auto_unblocked"]
    # policy/malformed actors cannot mint a snooze either
    for bad_actor in ("policy:expiry", "policy:retry-idempotent-read",
                      "human:", "human:lane/x", "human\n",
                      "human:cam\n"):
        raises(lambda a=bad_actor: D.snooze_decision(
            dec, "snoozed-auto", actor=a, now=NOW, hours=1), 4)

    # --- cards +N more -------------------------------------------------
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [prop(f"many{i}", question=f"Decide many{i}?")
                for i in range(7)])
    write(chkf, [])
    q, total = shine.items_with_total(dec, chkf, NOW, limit=5)
    assert total == 7 and len(q) == 5
    for text in (shine.cards_md(q, NOW, total),
                 shine.cards_html(q, NOW, total),
                 shine.cards_chat(q, NOW, total)):
        assert "+2 more" in text and "7 waiting" in text, text
    v = shine.voice(q, total)
    assert v["script"].startswith("7 decisions waiting"), v
    assert v["total_waiting"] == 7

    # --- auto-unblock verified params ---------------------------------
    def check(p, **kw):
        return D.auto_unblock_check(p, NOW, **kw)

    ok, reasons = check(auto("ext", params={
        "method": "GET", "target": "https://example.test/status"}))
    assert not ok and any("external" in r for r in reasons), reasons
    ok, reasons = check(auto("mut", params={
        "method": "GET", "target": "read:status?action=delete"}))
    assert not ok and any("mutating" in r for r in reasons), reasons
    ok, reasons = check(auto("mut2", params={
        "method": "GET",
        "target": "http://localhost:8080/admin/delete-user"}))
    assert not ok and any("mutating" in r for r in reasons), reasons
    ok, _ = check(auto("local", params={
        "method": "HEAD", "target": "http://localhost:8080/health"}))
    assert ok
    ok, reasons = check(auto("long", expires=NOW + 8 * 86400))
    assert not ok and any("7d" in r for r in reasons), reasons

    tmpdir = tempfile.mkdtemp(prefix="fleet-v2-")
    own_dir = os.path.join(tmpdir, "a-x")  # actor a/x slug namespace
    os.makedirs(own_dir)
    scratch = os.path.join(own_dir, "scratch.bin")
    with open(scratch, "w") as fh:
        fh.write("x")
    delete_p = auto("del", action="delete-own-temp",
                    params={"path": scratch, "owner": "a/x"},
                    question="Clean temp?", scope="one scratch file")
    ok, reasons = check(delete_p, verify=True)
    assert ok, reasons
    link = os.path.join(own_dir, "link.bin")
    os.symlink(scratch, link)
    ok, reasons = check(auto("del-link", action="delete-own-temp",
                             params={"path": link, "owner": "a/x"},
                             question="Clean temp?",
                             scope="one scratch file"), verify=True)
    assert not ok and any("symlink" in r for r in reasons), reasons
    ok, reasons = check(auto("del-dir", action="delete-own-temp",
                             params={"path": own_dir, "owner": "a/x"},
                             question="Clean temp?",
                             scope="one scratch file"), verify=True)
    assert not ok and any("regular file" in r for r in reasons), reasons
    missing = os.path.join(own_dir, "gone.bin")
    ok, reasons = check(auto("del-gone", action="delete-own-temp",
                             params={"path": missing, "owner": "a/x"},
                             question="Clean temp?",
                             scope="one scratch file"), verify=True)
    assert not ok and any("does not exist" in r for r in reasons), reasons
    # structural mode still passes a not-yet-existing own-temp path
    ok, _ = check(auto("del-gone2", action="delete-own-temp",
                       params={"path": "/tmp/a-x/scratch.bin",
                               "owner": "a/x"},
                       question="Clean temp?", scope="one scratch file"))
    assert ok
    # a tmp segment outside the system temp dir does not qualify
    ok, reasons = check(auto("del-home", action="delete-own-temp",
                             params={"path": "/home/user/tmp/x.bin",
                                     "owner": "a/x"},
                             question="Clean temp?",
                             scope="one scratch file"))
    assert not ok and any("system temp" in r for r in reasons), reasons

    # own proof: slug in path or owner file; declaration is nothing
    ok, reasons = check(auto("del-noslug", action="delete-own-temp",
                             params={"path": "/tmp/other-lane/x.bin",
                                     "owner": "a/x"},
                             question="Clean temp?",
                             scope="one scratch file"))
    assert not ok and any("slug" in r and "owner file" in r
                          for r in reasons), reasons
    ok, reasons = check(auto("lock-noslug", action="clear-stale-lock",
                             params={"lock_path": "/srv/other/w.lock",
                                     "owner": "a/x",
                                     "stale_seconds": 3600},
                             question="Clear stale lock?",
                             scope="own stale lock"))
    assert not ok and any("slug" in r for r in reasons), reasons
    # lane slug alone is a namespace; a fused slug is not
    ok, reasons = check(auto("del-lane-slug", action="delete-own-temp",
                             actor="w/ask", agent="w", lane="ask",
                             params={"path": "/tmp/ask/scratch.bin",
                                     "owner": "ask"},
                             question="Clean temp?",
                             scope="one scratch file"))
    assert ok, reasons
    ok, reasons = check(auto("del-fused", action="delete-own-temp",
                             params={"path": "/tmp/ax/scratch.bin",
                                     "owner": "a/x"},
                             question="Clean temp?",
                             scope="one scratch file"))
    assert not ok and any("slug" in r for r in reasons), reasons
    # owner file route: directory .fleet-owner, then <path>.owner
    plain_dir = os.path.join(tmpdir, "plain")
    os.makedirs(plain_dir)
    plain = os.path.join(plain_dir, "scratch.bin")
    with open(plain, "w") as fh:
        fh.write("x")
    plain_p = auto("del-ownerfile", action="delete-own-temp",
                   params={"path": plain, "owner": "a/x"},
                   question="Clean temp?", scope="one scratch file")
    ok, reasons = check(plain_p, verify=True)
    assert not ok and any("owner file" in r for r in reasons), reasons
    with open(os.path.join(plain_dir, ".fleet-owner"), "w") as fh:
        fh.write("a/x\n")
    ok, reasons = check(plain_p, verify=True)
    assert ok, reasons
    with open(os.path.join(plain_dir, ".fleet-owner"), "w") as fh:
        fh.write("other/y\n")
    ok, reasons = check(plain_p, verify=True)
    assert not ok and any("names 'other/y'" in r for r in reasons), \
        reasons
    os.remove(os.path.join(plain_dir, ".fleet-owner"))
    with open(plain + ".owner", "w") as fh:
        fh.write("a/x\n")
    ok, reasons = check(plain_p, verify=True)
    assert ok, reasons
    ok, reasons = check(plain_p)  # structural re-check also passes
    assert ok, reasons

    lock = os.path.join(own_dir, "worker.lock")
    with open(lock, "w") as fh:
        fh.write("pid")
    real_now = int(time.time())
    lock_p = auto("lock", action="clear-stale-lock", ts=real_now - 7200,
                  expires=real_now + 3600,
                  params={"lock_path": lock, "owner": "a/x",
                          "stale_seconds": 3600},
                  question="Clear stale lock?", scope="own stale lock")
    ok, reasons = D.auto_unblock_check(lock_p, real_now, verify=True)
    assert not ok and any("not stale" in r for r in reasons), reasons
    old = real_now - 7200
    os.utime(lock, (old, old))
    ok, reasons = D.auto_unblock_check(lock_p, real_now, verify=True)
    assert ok, reasons
    lock_link = os.path.join(own_dir, "link.lock")
    os.symlink(lock, lock_link)
    ok, reasons = D.auto_unblock_check(
        auto("lock-link", action="clear-stale-lock",
             ts=real_now - 7200, expires=real_now + 3600,
             params={"lock_path": lock_link, "owner": "a/x",
                     "stale_seconds": 60},
             question="Clear stale lock?", scope="own stale lock"),
        real_now, verify=True)
    assert not ok and any("symlink" in r for r in reasons), reasons

    # --- global attempt cap per fingerprint ---------------------------
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [auto("try1", attempt=1, max_attempts=2)])
    recs = D.auto_unblock(dec, NOW, apply=True)
    assert recs[0]["ok"] and recs[0]["prior_attempts"] == 0, recs
    # new id, attempt reset to 1: refused, attempts are global
    D.append_row(dec, auto("try2", attempt=1, max_attempts=2))
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW, apply=True)}
    assert not recs["try2"]["ok"], recs
    assert any("global" in r for r in recs["try2"]["reasons"]), recs
    # honest attempt 2 under a new id spends the last attempt
    D.append_row(dec, auto("try3", attempt=2, max_attempts=2))
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW, apply=True)}
    assert recs["try3"]["ok"] and recs["try3"]["prior_attempts"] == 1
    # cap reached; raising max_attempts does not reset it
    D.append_row(dec, auto("try4", attempt=3, max_attempts=10))
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW, apply=True)}
    assert not recs["try4"]["ok"], recs
    assert any("cap reached" in r for r in recs["try4"]["reasons"]), recs
    assert len([r for r in D.read_rows(dec)
                if r["event"] == "auto_unblocked"]) == 2

    # --- global cap: actor rename + localhost alias do not reset ---
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    write(dec, [auto("alias1", attempt=1, max_attempts=2, params={
        "method": "GET", "target": "http://localhost:8080/health"})])
    recs = D.auto_unblock(dec, NOW, apply=True)
    assert recs[0]["ok"], recs
    alias_fp = recs[0]["action_fingerprint"]
    D.append_row(dec, auto("alias2", attempt=1, max_attempts=2,
                           actor="other/y", agent="other", lane="z",
                           params={"method": "GET", "target":
                                   "http://127.0.0.1:8080/health/"}))
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW, apply=True)}
    assert not recs["alias2"]["ok"], recs
    assert any("global" in r for r in recs["alias2"]["reasons"]), recs
    assert recs["alias2"]["action_fingerprint"] == alias_fp
    D.append_row(dec, auto("alias3", attempt=2, max_attempts=2,
                           actor="third/q", params={
                               "method": "HEAD", "target":
                               "http://[::1]:8080/health"}))
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW, apply=True)}
    assert recs["alias3"]["ok"] and recs["alias3"]["prior_attempts"] == 1
    D.append_row(dec, auto("alias4", attempt=3, max_attempts=10,
                           actor="fourth/r", params={
                               "method": "GET", "target":
                               "http://LOCALHOST.:8080/%68ealth"}))
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW, apply=True)}
    assert not recs["alias4"]["ok"], recs
    assert any("cap reached" in r for r in recs["alias4"]["reasons"])

    # --- forged executed cannot block undo ----------------------------
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    p = auto("undo-me", params={"method": "GET",
                                "target": "read:other"})
    write(dec, [p])
    D.auto_unblock(dec, NOW, apply=True)
    receipt = next(r for r in D.read_rows(dec)
                   if r["event"] == "auto_unblocked")
    with open(dec, "a") as fh:  # raw forged executed, hash-bound
        fh.write(json.dumps(bound(p, {
            "v": 1, "id": "undo-me", "event": "executed", "ts": NOW,
            "actor": "a/x", "idempotency_key": "k1",
            "result": "done"})) + "\n")
        fh.write(json.dumps(bound(p, {
            "v": 1, "id": "undo-me", "event": "verified", "ts": NOW,
            "actor": "a/x", "check": "looks fine"})) + "\n")
    st = D.decision_state(D.read_rows(dec))["undo-me"]
    assert st["phase"] == "auto_unblocked" and len(st["invalid"]) == 2, st
    undo = D.undo_auto_unblock(dec, "undo-me", now=NOW + 1)
    assert undo["event"] == "superseded"
    # genuine executor-bound executed does settle, and blocks undo
    os.path.exists(dec + ".anchor.json") and os.remove(dec + ".anchor.json")
    p2 = auto("exec-me", params={"method": "GET",
                                 "target": "read:third"})
    write(dec, [p2])
    D.auto_unblock(dec, NOW, apply=True)
    receipt = next(r for r in D.read_rows(dec)
                   if r["event"] == "auto_unblocked")
    with open(dec, "a") as fh:
        fh.write(json.dumps(bound(p2, {
            "v": 1, "id": "exec-me", "event": "executed", "ts": NOW,
            "actor": "policy:retry-idempotent-read",
            "via": D.EXECUTOR_VIA,
            "receipt_id": receipt["receipt_id"],
            "idempotency_key": receipt["receipt_id"],
            "result": "read ok"})) + "\n")
    st = D.decision_state(D.read_rows(dec))["exec-me"]
    assert st["phase"] == "executed", st
    raises(lambda: D.undo_auto_unblock(dec, "exec-me", now=NOW + 1), 4)

print("test_v2_decision: PASS")
