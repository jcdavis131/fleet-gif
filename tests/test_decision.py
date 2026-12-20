#!/usr/bin/env python3
"""decision.py: queue/CoD, DAG cycle, stall heuristic, budget, silent
digest, allowlist auto-unblock dry-run/apply/undo, done->next, act
approve/reject/redirect, labelled what-if, hash-chain audit, back-compat
with legacy rows carrying none of the optional fields. Hermetic tmp."""
import json, os, subprocess, sys, tempfile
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
    prop("auto-one", cls="auto", action="retry-idempotent-read"),
    prop("decided-one"), {"v": 1, "id": "decided-one", "event": "decided",
                          "ts": NOW, "actor": "human", "choice": "yes"},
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
assert top["cost_of_delay_source"] == "explicit"
assert "$500.00/h" in top["explain"] and "blast" in top["explain"]
assert top["delay_cost_so_far"] == 500.0  # waited 1h
legacy = next(i for i in q if i["id"] == "legacy")
assert "unknown" in legacy["cost_of_delay_source"]  # honest, not invented
# needs_human lane with no proposal surfaces; covered lane does not dup
chk = [lane("w", "ask", "needs_human", note="sign in?"),
       lane("w", "covered", "needs_human")]
q2 = D.queue([prop("p1", agent="w", lane="covered")], chk, NOW)
assert [i["id"] for i in q2].count("checkin:w/ask") == 1
assert "checkin:w/covered" not in [i["id"] for i in q2]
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
             reversible=True, outward=False, idempotent=True),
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
    D.auto_unblock(dec, NOW, apply=True)  # idempotent: no second receipt
    assert len([r for r in D.read_rows(dec)
                if r["event"] == "auto_unblocked"]) == 1
    # undo appends superseding event; second undo refused
    D.undo_auto_unblock(dec, "retry", now=NOW + 1)
    assert D.read_rows(dec)[-1]["event"] == "superseded"
    raises(lambda: D.undo_auto_unblock(dec, "retry", now=NOW + 2), 4)

    # --- act approve / reject / redirect; expiry + bad choice refused
    write(dec, [prop("g1"), prop("g2"), prop("g3"),
                prop("old", expires=NOW - 5)])
    r = D.act(dec, "g1", "approve", choice="yes", now=NOW)
    assert r["event"] == "decided" and r["scope_hash"] == \
        D.scope_hash("exact scope of g1")
    raises(lambda: D.act(dec, "g1", "approve", now=NOW), 4)  # already decided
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

    # --- CLI + decision.sh wrapper end to end
    write(dec, [prop("cli1", cost_of_delay_per_hour=42)])
    write(chkf, [lane("a", "x", "working", ts=NOW - 30)])
    out = subprocess.run(
        [os.path.join(ROOT, "decision.sh"), "--decisions", dec,
         "--checkins", chkf, "--now", str(NOW), "queue"],
        capture_output=True, text=True)
    assert out.returncode == 0 and "cli1" in out.stdout, out
    assert "$42.00/h" in out.stdout
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", dec, "--checkins", chkf, "--now", str(NOW),
         "--json", "audit"], capture_output=True, text=True)
    assert out.returncode == 0 and json.loads(out.stdout)["ok"], out
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "decision.py"),
         "--decisions", os.path.join(td, "none.jsonl"),
         "--checkins", chkf, "--now", str(NOW), "digest"],
        capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == "", out  # silent: no exception

# no shell execution primitives in the engine
src = open(os.path.join(ROOT, "decision.py")).read()
for prim in ("subprocess", "os.system", "Popen", "eval(", "exec("):
    assert prim not in src, prim
print("test_decision: PASS")
