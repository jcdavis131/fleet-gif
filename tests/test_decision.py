#!/usr/bin/env python3
"""decision.py: queue/CoD, DAG cycle, stall heuristic, budget, silent
digest, allowlist auto-unblock dry-run/apply/undo, done->next, act
approve/reject/redirect, labelled what-if, hash-chain audit, back-compat
with legacy rows carrying none of the optional fields. Panel-HOLD
counterexamples: lane-minted receipts, resurrect/re-scope of an approved
gate, audit-log truncation/rewrite. Hermetic tmp."""
import json, math, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import decision as D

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
    """Hash-bind a terminal row to its exact proposal (as act does)."""
    row.update(proposal_hash=D.proposal_hash(p),
               scope_hash=D.scope_hash(p["scope"]),
               question_hash=D.question_hash(p["question"]))
    return row


def auto_kw(**kw):
    base = dict(reversible=True, outward=False, idempotent=True,
                action_params={"method": "GET", "target": "read:status"})
    base.update(kw)
    return base


def lane(agent, name, status, ts=NOW - 60, **kw):
    r = {"agent": agent, "lane": name, "status": status, "note": "n",
         "ts": ts}
    r.update(kw)
    return r


# --- queue: ranking, cost-of-delay explain, hard filters, back-compat
events = [
    prop("cheap", rank={"blast": .1, "urgency": .1, "age": .1, "value": .1},
         cost_of_delay_per_hour=1),
    prop("pricey", rank={"blast": .1, "urgency": .1, "age": .1, "value": .1},
         cost_of_delay_per_hour=500),
    prop("expired-one", expires=NOW - 1, cost_of_delay_per_hour=9999),
    prop("auto-one", cls="auto", action="retry-idempotent-read",
         **auto_kw()),
    prop("decided-one"),
    bound(prop("decided-one"),
          {"v": 1, "id": "decided-one", "event": "decided",
           "ts": NOW, "actor": "human", "choice": "yes",
           "via": "decision.py act approve"}),
    prop("mystery", cls="whatever"),          # unknown class -> gate
    prop("legacy"),                            # no optional fields at all
]
q = D.queue(events, [], NOW)
ids = [i["id"] for i in q]
assert ids[0] == "pricey" and ids.index("pricey") < ids.index("cheap"), ids
assert "expired-one" not in ids and "auto-one" not in ids, ids
assert "decided-one" not in ids and "mystery" in ids and "legacy" in ids
assert next(i for i in q if i["id"] == "mystery")["class"] == "gate"
top = q[0]
assert top["cost_of_delay_per_hour"] == 500
assert top["cost_of_delay_source"] == "self-reported"
assert "$500.00/h" in top["explain"] and "blast" in top["explain"]
assert top["delay_cost_so_far"] == 500.0  # waited 1h
legacy = next(i for i in q if i["id"] == "legacy")
assert "unknown" in legacy["cost_of_delay_source"]  # honest, not invented
# needs_human lane with no proposal surfaces; covered lane does not dup.
# v2 killed lane-only coverage: a proposal covers only the same
# question, short asks included -- the covered lane's note is "n", so
# only a proposal asking "n?" covers it; a different question on the
# same lane leaves the short ask surfaced (never hidden).
chk = [lane("w", "ask", "needs_human", note="sign in?"),
       lane("w", "covered", "needs_human")]
q2 = D.queue([prop("p1", agent="w", lane="covered", question="n?")],
             chk, NOW)
assert [i["id"] for i in q2].count("checkin:w/ask") == 1
assert "checkin:w/covered" not in [i["id"] for i in q2]
q2 = D.queue([prop("p1", agent="w", lane="covered")], chk, NOW)
assert "checkin:w/covered" in [i["id"] for i in q2], \
    "different-question proposal must not hide a short ask"
# deterministic tie-break
assert D.queue(events, [], NOW) == D.queue(list(events), [], NOW)

# --- critical path + cycle
chk = [lane("a", "ingest", "done", eta_seconds=100),
       lane("a", "curate", "working", depends_on=["ingest"],
            eta_seconds=300),
       lane("a", "ship", "blocked", depends_on=["curate", "ingest"],
            eta_seconds=50),
       lane("a", "side", "working", eta_seconds=10)]
cp = D.critical_path(chk)
assert cp["cycle"] is None and cp["path"] == ["a/ingest", "a/curate",
                                              "a/ship"], cp
assert cp["total_seconds"] == 450 and cp["durations_known"]
cyc = [lane("a", "x", "working", depends_on=["y"]),
       lane("a", "y", "working", depends_on=["x"])]
cp2 = D.critical_path(cyc)
assert cp2["cycle"] and "a/x" in cp2["cycle"] and cp2["path"] == []
assert D.critical_path([lane("a", "old", "working")])["durations_known"] \
    is False  # legacy row: duration unknown, counted 0, flagged

# --- predictive stall heuristic, labelled
chk = [lane("a", "fresh", "working", ts=NOW - 60),
       lane("a", "quiet", "working", ts=NOW - 7200, eta_seconds=600),
       lane("a", "done-lane", "done", ts=NOW - 99999)]
hist = [lane("a", "quiet", "working", ts=NOW - 7200 - 300 * i)
        for i in range(1, 5)]
risks = {s["lane"]: s for s in D.stall_risk(chk + hist, NOW)}
assert risks["a/quiet"]["level"] == "high" and risks["a/quiet"]["risk"] >= .6
assert risks["a/fresh"]["level"] == "low"
assert "done-lane" not in str(risks)
assert all("HEURISTIC" in s["label"] for s in risks.values())

# --- budget burn token/$/time; absent = unknown, history not double-counted
chk = [lane("a", "x", "working", ts=NOW - 3600, spent_tokens=100,
            budget_tokens=1000, spent_usd=5, budget_usd=10,
            elapsed_seconds=1800, budget_seconds=3600),
       lane("a", "x", "working", ts=NOW, spent_tokens=400,
            budget_tokens=1000, spent_usd=9, budget_usd=10,
            elapsed_seconds=3000, budget_seconds=3600),
       lane("a", "legacy", "working", ts=NOW)]
b = D.budget(chk, NOW)
assert b["tokens"]["spent"] == 400 and b["tokens"]["pct_used"] == 40.0, b
assert b["usd"]["status"] == "warn" and b["usd"]["remaining"] == 1
assert b["seconds"]["status"] == "warn" and b["tokens"]["burn_per_hour"]
assert b["tokens"]["hours_to_exhaust"] is not None
assert D.budget([lane("a", "legacy", "working")], NOW)["usd"]["status"] \
    == "unknown"
over = D.budget([lane("a", "x", "working", spent_usd=11, budget_usd=10)], NOW)
assert over["usd"]["status"] == "over" and over["usd"]["hours_to_exhaust"] == 0

# --- exception-only digest: silent when none
assert D.digest([], [lane("a", "x", "working"), lane("a", "y", "done")],
                NOW) == ""
d = D.digest([prop("gate1")], [lane("a", "bad", "failed", note="boom")], NOW)
assert "DECIDE" in d and "FAILED a/bad" in d, d

# --- what-if labelled, read-only
w = D.what_if(events, [], "pricey", choice="yes", wait_hours=10, now=NOW)
assert "ESTIMATE" in w["label"] and w["delay_cost_if_wait"] == 5000
assert w["inputs"]["cost_of_delay_per_hour"] == 500
raises(lambda: D.what_if(events, [], "pricey", choice="bogus", now=NOW), 2)
raises(lambda: D.what_if(events, [], "nope", now=NOW), 4)

with tempfile.TemporaryDirectory() as td:
    dec = os.path.join(td, "decisions.jsonl")
    chkf = os.path.join(td, "checkins.jsonl")

    def write(path, rows):
        with open(path, "w") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    # --- auto-unblock: dry-run writes nothing; gate/unknown refused
    write(dec, [
        prop("retry", cls="auto", action="retry-idempotent-read",
             question="Retry the read?", scope="one idempotent read retry",
             **auto_kw()),
        prop("sneaky", cls="auto", action="retry-idempotent-read",
             question="Merge the PR?", scope="merge into main"),
        prop("novel", cls="auto", action="do-a-new-thing"),
        prop("gatey", cls="gate", action="retry-idempotent-read"),
        prop("spent-attempts", cls="auto", action="requeue-failed-job",
             attempt=4, max_attempts=3),
    ])
    before = open(dec).read()
    recs = {r["id"]: r for r in D.auto_unblock(dec, NOW)}  # dry-run default
    assert open(dec).read() == before, "dry-run must not write"
    assert recs["retry"]["ok"] and recs["retry"]["mode"] == "dry-run"
    assert not recs["sneaky"]["ok"] and not recs["novel"]["ok"]
    assert not recs["gatey"]["ok"] and not recs["spent-attempts"]["ok"]
    assert recs["retry"]["undo"]  # reversible receipt names the undo
    recs = D.auto_unblock(dec, NOW, apply=True)
    rows = D.read_rows(dec)
    au = [r for r in rows if r["event"] == "auto_unblocked"]
    assert len(au) == 1 and au[0]["id"] == "retry" and au[0]["hash"], au
    assert au[0]["actor"] == "policy:retry-idempotent-read"
    assert au[0]["via"] == D.EXECUTOR_VIA
    assert au[0]["action_params"] == {"method": "GET",
                                      "target": "read:status"}
    assert au[0]["proposal_hash"] and au[0]["scope_hash"] \
        and au[0]["question_hash"]  # receipt bound to exact proposal
    D.auto_unblock(dec, NOW, apply=True)  # idempotent: no second receipt
    assert len([r for r in D.read_rows(dec)
                if r["event"] == "auto_unblocked"]) == 1
    # undo appends superseding event; repeat undo is idempotent
    D.undo_auto_unblock(dec, "retry", now=NOW + 1)
    assert D.read_rows(dec)[-1]["event"] == "superseded"
    n_rows = len(D.read_rows(dec))
    again = D.undo_auto_unblock(dec, "retry", now=NOW + 2)
    assert again["event"] == "superseded"
    assert len(D.read_rows(dec)) == n_rows  # nothing appended

    # --- act approve / reject / redirect; expiry + bad choice refused
    os.remove(dec + ".anchor.json")  # scenario reset (else: truncation)
    write(dec, [prop("g1"), prop("g2"), prop("g3"),
                prop("old", expires=NOW - 5)])
    r = D.act(dec, "g1", "approve", choice="yes", now=NOW)
    assert r["event"] == "decided" and r["scope_hash"] == \
        D.scope_hash("exact scope of g1")
    assert r["question_hash"] == D.question_hash("Decide g1?")
    assert r["proposal_hash"]
    # terminal act idempotent: same approve returns recorded row,
    # appends nothing; a different choice/action is refused
    n_rows = len(D.read_rows(dec))
    assert D.act(dec, "g1", "approve", choice="yes",
                 now=NOW)["hash"] == r["hash"]
    assert D.act(dec, "g1", "approve", now=NOW)["hash"] == r["hash"]
    assert len(D.read_rows(dec)) == n_rows
    raises(lambda: D.act(dec, "g1", "approve", choice="no", now=NOW), 4)
    raises(lambda: D.act(dec, "g1", "reject", now=NOW), 4)
    assert D.act(dec, "g2", "reject", now=NOW)["event"] == "rejected"
    r = D.act(dec, "g3", "redirect", redirect_to="other-lane",
              question="Redirected question?", now=NOW)
    assert r["event"] == "proposed" and r["id"] == "g3-r1"
    assert r["question"] == "Redirected question?"
    assert [i["id"] for i in D.queue(D.read_rows(dec), [], NOW)] == ["g3-r1"]
    raises(lambda: D.act(dec, "old", "approve", now=NOW), 4)
    raises(lambda: D.act(dec, "g3-r1", "approve", choice="bogus", now=NOW), 2)
    raises(lambda: D.act(dec, "ghost", "approve", now=NOW), 4)

    # --- hash-chain audit: legacy prefix unverified, tamper caught
    v = D.verify_chain(D.read_rows(dec))
    assert v["ok"] and v["checked"] >= 4 and v["unverified_legacy"] == 4, v
    rows = D.read_rows(dec)
    rows[-1]["question"] = "tampered"
    v = D.verify_chain(rows)
    assert not v["ok"] and v["bad_line"] == len(rows), v
    assert D.verify_chain([prop("legacy-only")])["ok"]  # pure legacy log

    # --- done -> next auto-assign, dry then apply, idempotent
    write(chkf, [lane("a", "ingest", "done", seq=1, next_lane="curate"),
                 lane("a", "ship", "blocked", seq=2, depends_on=["curate"]),
                 lane("a", "curate", "blocked", seq=3,
                      depends_on=["ingest"]),
                 lane("a", "busy", "done", seq=4, next_lane="taken"),
                 lane("a", "taken", "working", seq=5)])
    nxt = D.next_assignments(D.read_rows(chkf), NOW)
    assert [a["lane"] for a in nxt] == ["curate"], nxt  # ship waits, taken busy
    applied = D.apply_next(chkf, NOW)
    assert len(applied) == 1 and applied[0]["status"] == "working"
    assert applied[0]["assigned_from"] == "a/ingest"
    assert D.apply_next(chkf, NOW) == []  # idempotent

    # --- panel HOLD counterexamples -------------------------------------
    def fresh(name, rows):
        path = os.path.join(td, name)
        write(path, rows)
        if os.path.exists(path + ".anchor.json"):
            os.remove(path + ".anchor.json")
        return path

    def raw_append(path, row):
        with open(path, "a") as fh:
            fh.write(json.dumps(row) + "\n")

    # 1. lane cannot mint its own auto-unblock receipt (or decision)
    dec = fresh("mint.jsonl", [prop("gate-merge", scope="merge PR #12 only",
                                    question="Merge PR #12?")])
    for ev in ("auto_unblocked", "decided", "rejected", "superseded",
               "executed", "verified", "expired"):
        raises(lambda ev=ev: D.append_row(dec, {
            "v": 1, "id": "gate-merge", "event": ev, "ts": NOW,
            "actor": "policy:retry-idempotent-read",
            "action": "retry-idempotent-read"}), 4)
    raises(lambda: D.append_row(dec, {"v": 1, "id": "x",
                                      "event": "proposed", "hash": "0" * 64}),
           4)  # caller-supplied chain fields refused
    # raw forged rows (bypassing the API) are invalid and ignored:
    # the gate stays in the human queue, flagged
    raw_append(dec, {"v": 1, "id": "gate-merge", "event": "auto_unblocked",
                     "ts": NOW, "actor": "policy:retry-idempotent-read",
                     "action": "retry-idempotent-read"})
    raw_append(dec, {"v": 1, "id": "gate-merge", "event": "decided",
                     "ts": NOW, "actor": "human", "choice": "yes"})
    q = D.queue(D.read_rows(dec), [], NOW)
    assert [i["id"] for i in q] == ["gate-merge"], q
    assert len(q[0]["invalid_events"]) == 2
    assert "AUTO" not in q[0]["explain"]
    # bound but wrong-scope decided, and lane-actor decided, also ignored
    p2 = prop("gate2", scope="read-only report", question="Run report?")
    dec = fresh("forge2.jsonl", [p2])
    raw_append(dec, bound(prop("gate2", scope="merge everything",
                               question="Merge all?"),
                          {"v": 1, "id": "gate2", "event": "decided",
                           "ts": NOW, "actor": "human", "choice": "yes",
                           "via": "tap"}))
    raw_append(dec, bound(p2, {"v": 1, "id": "gate2", "event": "decided",
                               "ts": NOW, "actor": "a/x", "choice": "yes",
                               "via": "tap"}))
    assert [i["id"] for i in D.queue(D.read_rows(dec), [], NOW)] == ["gate2"]
    raises(lambda: D.act(dec, "gate2", "approve", actor="a/x", now=NOW), 4)
    # forged receipt on a valid auto proposal (params swapped) ignored;
    # executor path still mints the real, bound receipt exactly once
    pa = prop("auto-ok", cls="auto", action="retry-idempotent-read",
              question="Retry the read?", scope="one idempotent read retry",
              **auto_kw())
    dec = fresh("forge3.jsonl", [pa])
    raw_append(dec, bound(pa, {
        "v": 1, "id": "auto-ok", "event": "auto_unblocked", "ts": NOW,
        "actor": "policy:retry-idempotent-read",
        "action": "retry-idempotent-read", "via": D.EXECUTOR_VIA,
        "receipt_id": "forged", "undo": D.AUTO_ALLOWLIST[
            "retry-idempotent-read"],
        "action_params": {"method": "GET", "target": "read:other"}}))
    st = D.decision_state(D.read_rows(dec))["auto-ok"]
    assert st["phase"] == "proposed" and st["invalid"], st
    q = D.queue(D.read_rows(dec), [], NOW)  # attempt surfaces, not silent
    assert [i["id"] for i in q] == ["auto-ok"] and q[0]["class"] == "gate"
    D.auto_unblock(dec, NOW, apply=True)
    st = D.decision_state(D.read_rows(dec))["auto-ok"]
    assert st["phase"] == "auto_unblocked", st
    # gate disguised as auto, and under-declared auto, surface as gates
    dec = fresh("disguise.jsonl", [
        prop("disguised", cls="auto", action="retry-idempotent-read",
             scope="merge PR #12 only", question="Merge PR #12?",
             **auto_kw()),
        prop("underdeclared", cls="auto", action="retry-idempotent-read",
             question="Retry?", scope="one read retry")])
    q = {i["id"]: i for i in D.queue(D.read_rows(dec), [], NOW)}
    assert q["disguised"]["class"] == "gate"
    assert "AUTO REFUSED" in q["disguised"]["explain"]
    assert q["underdeclared"]["class"] == "gate"
    assert not any(r["ok"] for r in D.auto_unblock(dec, NOW, apply=True))
    # structured action validation bounds blast radius
    def check(**kw):
        return D.auto_unblock_check(prop("c", cls="auto", **kw), NOW)
    ok, reasons = check(action="delete-own-temp", question="Clean temp?",
                        scope="one scratch file",
                        **auto_kw(action_params={
                            "path": "/home/user/important.txt",
                            "owner": "a/x"}))
    assert not ok and any("own temp" in r for r in reasons), reasons
    # v2 killed declaration-only ownership: the temp path must carry
    # the actor/lane slug (a/x -> a-x) or a matching owner file; an
    # owner string matching the actor proves nothing on its own.
    ok, reasons = check(action="delete-own-temp", question="Clean temp?",
                        scope="one scratch file",
                        **auto_kw(action_params={
                            "path": os.path.join(td, "fleet",
                                                 "scratch.bin"),
                            "owner": "a/x"}))
    assert not ok and any("slug" in r for r in reasons), reasons
    ok, _ = check(action="delete-own-temp", question="Clean temp?",
                  scope="one scratch file",
                  **auto_kw(action_params={
                      "path": os.path.join(td, "a-x", "scratch.bin"),
                      "owner": "a/x"}))
    assert ok
    ok, reasons = check(action="retry-idempotent-read",
                        question="Retry?", scope="one read retry",
                        **auto_kw(action_params={
                            "method": "POST", "target": "read:status"}))
    assert not ok and any("GET/HEAD" in r for r in reasons)
    ok, reasons = check(action="retry-idempotent-read",
                        question="Retry?", scope="one read retry",
                        **auto_kw(action_params={
                            "method": "GET",
                            "target": "https://example.test/merge"}))
    assert not ok and any("gate words" in r for r in reasons)
    ok, reasons = check(action="restart-own-worker",
                        question="Restart worker?", scope="own worker only",
                        **auto_kw(action_params={"worker": "other/lane"}))
    assert not ok and any("own worker" in r for r in reasons)
    ok, reasons = check(action="requeue-failed-job", question="Requeue?",
                        scope="same job, same inputs",
                        **auto_kw(action_params={
                            "job_id": "job-1", "idempotency_key": "k1",
                            "inputs_hash": "not-a-hash"}))
    assert not ok and any("inputs_hash" in r for r in reasons)

    # 2. approved gate cannot be resurrected or re-scoped
    dec = fresh("resurrect.jsonl",
                [prop("g", scope="read-only report", question="Run report?")])
    approved = D.act(dec, "g", "approve", choice="yes", now=NOW)
    raises(lambda: D.append_row(
        dec, prop("g", scope="merge PR #99", question="Merge?")), 4)
    raw_append(dec, prop("g", scope="merge PR #99 and deploy prod",
                         question="Merge and deploy?"))
    assert D.queue(D.read_rows(dec), [], NOW) == []
    n_rows = len(D.read_rows(dec))
    assert D.act(dec, "g", "approve", choice="yes",
                 now=NOW)["hash"] == approved["hash"]
    assert len(D.read_rows(dec)) == n_rows  # idempotent, no resurrect
    raises(lambda: D.act(dec, "g", "reject", now=NOW), 4)
    raises(lambda: D.act(dec, "g", "redirect", question="New?", now=NOW), 4)
    # re-scope before act: second proposal ignored, card hashes bind act
    dec = fresh("rescope.jsonl",
                [prop("g", scope="read-only report", question="Run report?")])
    raw_append(dec, prop("g", scope="merge PR #99", question="Merge?"))
    item = D.queue(D.read_rows(dec), [], NOW)[0]
    assert item["scope"] == "read-only report"
    raises(lambda: D.act(dec, "g", "approve", choice="yes", now=NOW,
                         expected_scope_hash=D.scope_hash("merge PR #99")),
           4)
    assert len(D.read_rows(dec)) == 2  # refused act appended nothing
    r = D.act(dec, "g", "approve", choice="yes", now=NOW,
              expected_scope_hash=item["scope_hash"],
              expected_question_hash=item["question_hash"],
              expected_proposal_hash=item["proposal_hash"])
    assert r["scope_hash"] == item["scope_hash"]
    # redirect/reject repeats are idempotent; different terms refused
    dec = fresh("redir.jsonl", [prop("g"), prop("h")])
    r1 = D.act(dec, "g", "redirect", question="Redirected?", now=NOW)
    n_rows = len(D.read_rows(dec))
    assert D.act(dec, "g", "redirect", question="Redirected?",
                 now=NOW)["id"] == r1["id"]
    assert len(D.read_rows(dec)) == n_rows
    raises(lambda: D.act(dec, "g", "redirect", question="Other?",
                         now=NOW), 4)
    rej = D.act(dec, "h", "reject", now=NOW)
    assert D.act(dec, "h", "reject", now=NOW)["hash"] == rej["hash"]
    raises(lambda: D.act(dec, "h", "approve", choice="yes", now=NOW), 4)
    # concurrent terminal acts: exactly one wins under the lock
    import threading
    dec = fresh("race.jsonl", [prop("g")])
    outcomes = []
    def racer(choice):
        try:
            outcomes.append(("ok", D.act(dec, "g", "approve",
                                         choice=choice, now=NOW)["choice"]))
        except D.DecisionError:
            outcomes.append(("refused", choice))
    threads = [threading.Thread(target=racer, args=(c,))
               for c in ("yes", "no")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(o[0] for o in outcomes) == ["ok", "refused"], outcomes
    assert len([r for r in D.read_rows(dec)
                if r["event"] == "decided"]) == 1

    # 3. audit detects truncation/rewrite via anchored head
    dec = fresh("audit.jsonl", [prop("g")])
    D.act(dec, "g", "approve", choice="yes", now=NOW)
    v = D.audit_log(dec)
    assert v["ok"] and v["anchored"] and v["anchor_status"] == "matched"
    ext_head, ext_rows = v["head"], v["rows"]
    anchor_bytes = open(dec + ".anchor.json").read()
    rows = D.read_rows(dec)
    write(dec, rows[:1])  # truncate the decided row
    v = D.audit_log(dec)
    assert not v["ok"] and "truncation" in v["reason"], v
    write(dec, rows)
    D.append_row(dec, prop("extra"))  # legit append re-anchors...
    with open(dec + ".anchor.json", "w") as fh:
        fh.write(anchor_bytes)  # ...stale anchor = unanchored extension
    v = D.audit_log(dec)
    assert not v["ok"] and "extension" in v["reason"], v
    # whole-chain rewrite with recomputed hashes; appends refuse while
    # the old anchor stands, so the attacker must also remove it --
    # restoring/keeping the original anchor still catches the rewrite
    os.remove(dec)
    raises(lambda: D.append_row(dec, prop("g")), 4)
    os.remove(dec + ".anchor.json")
    D.append_row(dec, prop("g", scope="merge everything",
                           question="Merge all?"))
    with open(dec + ".anchor.json", "w") as fh:
        fh.write(anchor_bytes)
    v = D.audit_log(dec)
    assert not v["ok"] and "anchored head mismatch" in v["reason"], v
    # unanchored audit fails closed; chain-only is labelled as such
    os.remove(dec + ".anchor.json")
    assert not D.audit_log(dec)["ok"]
    v = D.audit_log(dec, allow_unanchored=True)
    assert v["ok"] and not v["anchored"]
    assert D.verify_chain(D.read_rows(dec))["anchored"] is False
    # trusted-host limit, honestly: rewriting log AND anchor together
    # passes local audit; the external anchor still catches it
    D.write_anchor(dec)
    assert D.audit_log(dec)["ok"]
    v = D.audit_log(dec, expected_head=ext_head, expected_rows=ext_rows)
    assert not v["ok"], v
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now", str(NOW),
         "audit", "--expect-head", ext_head,
         "--expect-rows", str(ext_rows)], capture_output=True, text=True)
    assert out.returncode == 1, out
    # corrupt anchor fails loud, never treated as absent, and appends
    # refuse rather than re-anchoring over a possibly rewritten log
    with open(dec + ".anchor.json", "w") as fh:
        fh.write("{not json")
    raises(lambda: D.audit_log(dec), 4)
    raises(lambda: D.append_row(dec, prop("after-corrupt")), 4)
    os.remove(dec + ".anchor.json")
    D.write_anchor(dec)
    D.append_row(dec, prop("extra2"))
    write(dec, D.read_rows(dec)[:1])  # truncate under a valid anchor
    raises(lambda: D.append_row(dec, prop("after-truncate")), 4)
    raises(lambda: D.act(dec, "g", "approve", choice="yes", now=NOW), 4)

    # --- CLI + decision.sh wrapper end to end
    write(dec, [prop("cli1", cost_of_delay_per_hour=42)])
    write(chkf, [lane("a", "x", "working", ts=NOW - 30)])
    out = subprocess.run(
        [os.path.join(ROOT, "decision.sh"), "--decisions", dec,
         "--checkins", chkf, "--now", str(NOW), "queue"],
        capture_output=True, text=True)
    assert out.returncode == 0 and "cli1" in out.stdout, out
    assert "$42.00/h" in out.stdout
    # audit fails closed unanchored; --write-anchor anchors after
    # review, then audit verifies chain + anchored head
    if os.path.exists(dec + ".anchor.json"):
        os.remove(dec + ".anchor.json")
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now", str(NOW),
         "--json", "audit"], capture_output=True, text=True)
    assert out.returncode == 1 and not json.loads(out.stdout)["ok"], out
    assert not json.loads(out.stdout)["anchored"]
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now", str(NOW),
         "--json", "audit", "--write-anchor"], capture_output=True,
        text=True)
    assert out.returncode == 0 and json.loads(out.stdout)["ok"], out
    assert json.loads(out.stdout)["anchored"]
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now", str(NOW),
         "audit", "--print-anchor"], capture_output=True, text=True)
    assert out.returncode == 0 \
        and out.stdout.startswith("fleet-gif-anchor v1 rows=1 head="), out
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", os.path.join(td, "none.jsonl"),
         "--checkins", chkf, "--now", str(NOW), "digest"],
        capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == "", out  # silent: no exception

# --- panel residuals K4/K8: gameable ranking, dedupe, NaN/negative
# Inflated self-reported rank+cod with no evidence/expiry cannot buy
# the top slot from a modest evidenced, expiring proposal.
modest = prop("modest", rank={"blast": .1, "urgency": .1, "age": .1,
                              "value": .1},
              cost_of_delay_per_hour=10)
inflated = prop("inflated", expires=None, evidence=[],
                rank={"blast": 99, "urgency": 99, "age": 99, "value": 99},
                cost_of_delay_per_hour=10**9)
q = D.queue([inflated, modest], [], NOW)
assert [i["id"] for i in q] == ["modest", "inflated"], q
inf = q[1]
assert inf["ranking_demoted"] and inf["demotion_reasons"] == [
    "missing evidence", "missing expires_ts"], inf
assert inf["cost_of_delay_per_hour"] == D.COD_CAP_PER_HOUR
assert inf["cost_of_delay_reported_per_hour"] == 10**9
assert inf["cost_of_delay_capped"] and "self-reported" in \
    inf["cost_of_delay_source"] and "capped" in inf["explain"]
assert all(v <= 1 for v in inf["rank"].values()), inf["rank"]
assert inf["score"] <= D.SCORE_CAP * D.DEMOTION_FACTOR
assert "DEMOTED" in inf["explain"]
# each missing leg demotes on its own; far-future expiry is no expiry;
# blank evidence entries are no evidence
for did, kw in (("no-evidence", dict(evidence=["  "])),
                ("no-expiry", dict(expires=None)),
                ("far-expiry", dict(expires=NOW + 365 * 86400)),
                ("future-ts", dict(ts=NOW + 99999))):
    bad = prop(did, cost_of_delay_per_hour=999,
               rank={"blast": 1, "urgency": 1, "age": 1, "value": 1}, **kw)
    q = D.queue([bad, modest], [], NOW)
    assert q[0]["id"] == "modest" and q[1]["ranking_demoted"], (did, q)
# evidenced + expiring still caps cod/rank and labels self-reported
q = D.queue([prop("capped", rank={"blast": 5, "urgency": -5, "age": 5,
                                  "value": 5},
                  cost_of_delay_per_hour=10**9)], [], NOW)
assert q[0]["cost_of_delay_per_hour"] == 1000
assert q[0]["rank"] == {"blast": 1, "urgency": 0, "age": 1, "value": 1}
assert q[0]["score"] <= D.SCORE_CAP and not q[0]["ranking_demoted"]
# negative/NaN/inf cod claims are ignored, never negative delay cost
for bad_cod in (-50, math.nan, math.inf):
    q = D.queue([prop("badcod", cost_of_delay_per_hour=bad_cod)], [], NOW)
    assert q[0]["cost_of_delay_per_hour"] == 0, bad_cod
    assert "unknown" in q[0]["cost_of_delay_source"]
# dedupe spam: same question/scope/options under new ids = one slot,
# copies named, score not boosted; distinct scope/options stay
spam = [prop(f"spam{i}", question="Ship it?", scope="ship the thing",
             agent=f"a{i}", lane=f"l{i}", cost_of_delay_per_hour=100 * i)
        for i in range(5)]
q = D.queue(spam + [prop("other-scope", question="Ship it?",
                         scope="ship the other thing"),
                    prop("other-opts", question="Ship it?",
                         scope="ship the thing",
                         options=[{"key": "maybe", "label": "Maybe",
                                   "consequence": "wait"}])], [], NOW)
assert sorted(i["id"] for i in q) == ["other-opts", "other-scope",
                                      "spam0"], q
rep = next(i for i in q if i["id"] == "spam0")
assert rep["duplicate_count"] == 4
assert rep["duplicate_ids"] == ["spam1", "spam2", "spam3", "spam4"]
assert "deduped" in rep["explain"]
assert D.queue([modest], [], NOW, limit=0) == []
raises(lambda: D.queue([modest], [], NOW, limit=-1), 2)
raises(lambda: D.digest([modest], [], NOW, limit=-1), 2)
# budget K8: negative/NaN/inf ignored (never offset real lanes),
# flat+nested counts once, zero cap, overflow totals -> unknown
chk = [lane("a", "neg", "working", spent_usd=-100, budget_usd=-10),
       lane("a", "nan", "working", spent_usd=math.nan,
            budget_usd=math.inf),
       lane("a", "real", "working", spent_usd=5, budget_usd=10,
            spent_tokens=400, budget_tokens=1000,
            spent={"tokens": 400}, budget={"tokens": 1000})]
b = D.budget(chk, NOW)
assert (b["usd"]["spent"], b["usd"]["budget"]) == (5, 10), b
assert (b["tokens"]["spent"], b["tokens"]["budget"]) == (400, 1000), b
assert D.budget([lane("a", "neg", "working", spent_usd=-1,
                      budget_usd=-1)], NOW)["usd"]["status"] == "unknown"
zero = D.budget([lane("a", "z", "working", spent_usd=1, budget_usd=0)],
                NOW)
assert zero["usd"]["status"] == "over" and zero["usd"]["pct_used"] is None
big = D.budget([lane("a", "b1", "working", spent_tokens=1e308,
                     budget_tokens=1e308),
                lane("a", "b2", "working", spent_tokens=1e308,
                     budget_tokens=1e308)], NOW)
assert big["tokens"]["spent"] is None
assert big["tokens"]["status"] == "unknown"
json.dumps(big, allow_nan=False)  # no inf/NaN leaks into JSON
json.dumps(D.queue([inflated, modest], [], NOW), allow_nan=False)
# what-if K8: NaN/inf/negative/bool/str/huge horizons refused
for bad_wait in (math.nan, math.inf, -1, True, "24", 10**9):
    raises(lambda bad_wait=bad_wait: D.what_if(
        events, [], "pricey", wait_hours=bad_wait, now=NOW), 2)
w0 = D.what_if(events, [], "pricey", wait_hours=0, now=NOW)
assert w0["delay_cost_if_wait"] == 0
json.dumps(w0, allow_nan=False)

# no shell execution primitives in the engine
src = open(os.path.join(ROOT, "decision.py")).read()
for prim in ("subprocess", "os.system", "Popen", "eval(", "exec("):
    assert prim not in src, prim
print("test_decision: PASS")
