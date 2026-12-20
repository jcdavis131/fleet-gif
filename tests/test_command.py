#!/usr/bin/env python3
"""command.py counterexamples: spoofed ack, replay, malformed, duplicate
ack, expiry, shell-payload notes, concurrency. Hermetic tmp dirs only."""
import json, os, subprocess, sys, tempfile, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import command as C

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1_800_000_000


def raises(fn, code=None):
    try:
        fn()
    except C.CommandError as e:
        assert code is None or e.code == code, (e, e.code)
        return e
    raise AssertionError("expected CommandError")


def lines(path):
    return open(path).read().splitlines() if os.path.exists(path) else []


with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "commands.jsonl")

    # assign -> poll (target only, read-only) -> ack by target -> consumed
    r = C.issue(f, "assign", "chief", "worker-1", "ingest", "read index",
                ttl=600, idem="job-42", now=NOW)
    assert r["seq"] == 1 and r["expires_at"] == NOW + 600, r
    assert [x["seq"] for x in C.poll(f, "worker-1", now=NOW)] == [1]
    assert [x["seq"] for x in C.poll(f, "worker-1", now=NOW)] == [1]  # no consume
    assert C.poll(f, "worker-2", now=NOW) == []
    assert C.poll(f, "worker-1", lane="other", now=NOW) == []
    assert C.poll(f, "worker-1", after=1, now=NOW) == []
    assert C.status(f, 1, now=NOW)["state"] == "pending"
    assert C.status(f, 99, now=NOW)["state"] == "unknown"

    # idempotent re-issue: same id+payload -> original, no append.
    # Same id, different payload -> conflict, no append.
    again = C.issue(f, "assign", "chief", "worker-1", "ingest", "read index",
                    ttl=9999, idem="job-42", now=NOW + 5)
    assert again == r and len(lines(f)) == 1, again
    raises(lambda: C.issue(f, "kill", "chief", "worker-1", "ingest", "",
                           idem="job-42", now=NOW), 4)
    assert len(lines(f)) == 1

    # spoofed ack: non-target (and wrong lane) refused; nothing appended.
    # NOTE threat model: identity is self-asserted on a trusted host, so
    # forging --from worker-1 is out of scope (docs/COMMANDS.md) -- this
    # guards accidents/cross-lane mistakes, not adversaries.
    raises(lambda: C.ack(f, 1, "worker-2", now=NOW), 4)
    raises(lambda: C.ack(f, 1, "chief", now=NOW), 4)
    raises(lambda: C.ack(f, 1, "worker-1", lane="other", now=NOW), 4)
    raises(lambda: C.ack(f, 99, "worker-1", now=NOW), 4)
    assert len(lines(f)) == 1

    a = C.ack(f, 1, "worker-1", note="starting", now=NOW + 1)
    assert a["kind"] == "ack" and a["ref"] == 1 and a["expires_at"] is None
    assert C.poll(f, "worker-1", now=NOW + 1) == []
    st = C.status(f, 1, now=NOW + 1)
    assert st["state"] == "acked" and st["ack_seq"] == a["seq"], st
    # duplicate ack: returns original, appends nothing (even past expiry)
    dup = C.ack(f, 1, "worker-1", note="again", now=NOW + 10_000)
    assert dup == a and len(lines(f)) == 2, dup
    raises(lambda: C.ack(f, a["seq"], "worker-1", now=NOW), 4)  # ack an ack

    # redirect + kill, shell-payload note is inert data, never executed
    marker = os.path.join(d, "pwned")
    payload = f"$(touch {marker}); `touch {marker}`; rm -rf /"
    rd = C.issue(f, "redirect", "chief", "worker-1", "ingest", payload,
                 to_lane="curate", now=NOW)
    k = C.issue(f, "kill", "chief", "worker-1", "curate", "superseded", now=NOW)
    assert [x["kind"] for x in C.poll(f, "worker-1", now=NOW)] == ["redirect", "kill"]
    assert not os.path.exists(marker)
    src = open(os.path.join(ROOT, "command.py")).read()
    for prim in ("subprocess", "os.system", "Popen", "eval(", "exec("):
        assert prim not in src, prim

    # expiry: not polled, status expired, ack refused
    e = C.issue(f, "assign", "chief", "worker-1", "late", "too late",
                ttl=10, now=NOW)
    assert e["seq"] not in [x["seq"] for x in C.poll(f, "worker-1", now=NOW + 10)]
    assert C.status(f, e["seq"], now=NOW + 10)["state"] == "expired"
    raises(lambda: C.ack(f, e["seq"], "worker-1", now=NOW + 10), 4)

    # validation: bad names/ttl/note/id/kind, to_lane misuse
    for bad in [dict(agent="../evil"), dict(agent="a b"), dict(lane=""),
                dict(lane="x" * 65), dict(sender="-chief"), dict(ttl=0),
                dict(ttl=604801), dict(note=""), dict(note="x" * 1025),
                dict(note="a\nb"), dict(idem="bad id!")]:
        kw = dict(sender="chief", agent="w", lane="l", note="n", now=NOW)
        kw.update(bad)
        raises(lambda kw=kw: C.issue(f, "assign", **kw), 2)
    raises(lambda: C.issue(f, "explode", "chief", "w", "l", "n", now=NOW), 2)
    raises(lambda: C.issue(f, "assign", "chief", "w", "l", "n",
                           to_lane="x", now=NOW), 2)

    # require-known against checkins: known ok, unknown/missing refused
    chk = os.path.join(d, "checkins.jsonl")
    open(chk, "w").write(json.dumps(
        {"agent": "worker-1", "lane": "ingest", "status": "working",
         "note": "x", "ts": NOW, "seq": 1}) + "\n")
    C.issue(f, "redirect", "chief", "worker-1", "ingest", "switch",
            now=NOW, require_known=True)
    raises(lambda: C.issue(f, "kill", "chief", "ghost", "ingest", "",
                           now=NOW, require_known=True), 4)
    raises(lambda: C.issue(os.path.join(d, "sub", "c.jsonl"), "kill",
                           "chief", "worker-1", "ingest", "", now=NOW,
                           require_known=True,
                           checkins=os.path.join(d, "nope.jsonl")), 4)

    # replay: byte-identical line appended again dedupes (first wins)
    raw = lines(f)
    with open(f, "a") as fh:
        fh.write(raw[0] + "\n")
    assert C.status(f, 1, now=NOW)["state"] == "acked"
    seqs = [r["seq"] for r in C.read_rows(f, NOW)]
    assert seqs == sorted(set(seqs)), seqs

# malformed / forged state: every verb fails closed, nothing appended
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "commands.jsonl")
    good = C.issue(f, "assign", "chief", "w1", "lane", "task",
                   idem="a1", now=NOW)
    orig = open(f).read()

    def corrupt(text, label):
        open(f, "w").write(text)
        raises(lambda: C.poll(f, "w1", now=NOW), 4)
        raises(lambda: C.issue(f, "kill", "chief", "w1", "lane", "",
                               now=NOW), 4)
        assert open(f).read() == text, label  # fail-closed: no append

    corrupt(orig + "not json\n", "malformed json")
    corrupt(orig + "\n", "blank line")
    row = json.loads(orig)
    corrupt(orig + json.dumps(dict(row, seq=2, note="forged")) + "\n",
            "duplicate id, different content")
    corrupt(orig + json.dumps(dict(row, id="a2", note="forged")) + "\n",
            "duplicate seq, different content")
    corrupt(json.dumps(dict(row, kind="explode")) + "\n", "unknown kind")
    corrupt(json.dumps(dict(row, extra=1)) + "\n", "unknown key")
    corrupt(json.dumps(dict(row, ts=NOW + 10_000,
                            expires_at=NOW + 10_600)) + "\n", "future ts")
    forged_ack = dict(row, seq=2, id="ack1", kind="ack", **{"from": "chief"},
                      ref=1, expires_at=None)
    corrupt(orig + json.dumps(forged_ack) + "\n", "ack not by target")
    corrupt(orig + json.dumps(dict(forged_ack, **{"from": "w1"}, ref=77)) + "\n",
            "ack of unknown ref")
    # symlink log refused
    open(f, "w").write(orig)
    link = os.path.join(d, "link.jsonl")
    os.symlink(f, link)
    raises(lambda: C.poll(link, "w1", now=NOW), 4)

# concurrency: parallel issuers (incl. same-id retries) -> unique seqs
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "commands.jsonl")
    errs = []

    def worker(i):
        try:
            for j in range(5):
                C.issue(f, "assign", "chief", f"w{i}", "lane", f"task {j}",
                        idem=f"w{i}-{j}", now=NOW)
                C.issue(f, "assign", "chief", f"w{i}", "lane", f"task {j}",
                        idem=f"w{i}-{j}", now=NOW)  # retry: no duplicate
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs, errs
    rows = C.read_rows(f, NOW)
    assert [r["seq"] for r in rows] == list(range(1, 41)), len(rows)
    assert len(lines(f)) == 40

# --- panel K2+K7 counterexamples -------------------------------------
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "commands.jsonl")
    # replay AFTER ack: explicit error, no append, no fake redelivery;
    # a new --id is the new delivery.
    r = C.issue(f, "assign", "chief", "w1", "lane", "task",
                ttl=600, idem="job-1", now=NOW)
    C.ack(f, r["seq"], "w1", now=NOW + 1)
    n = len(lines(f))
    e = raises(lambda: C.issue(f, "assign", "chief", "w1", "lane", "task",
                               ttl=600, idem="job-1", now=NOW + 2), 4)
    assert "already acked" in str(e) and "new --id" in str(e), e
    assert len(lines(f)) == n and C.poll(f, "w1", now=NOW + 2) == []
    r2 = C.issue(f, "assign", "chief", "w1", "lane", "task",
                 ttl=600, idem="job-1b", now=NOW + 2)
    assert [x["seq"] for x in C.poll(f, "w1", now=NOW + 2)] == [r2["seq"]]
    # replay AFTER expiry: explicit error, no append; pending replay ok.
    x = C.issue(f, "kill", "chief", "w1", "lane", "stop",
                ttl=10, idem="kill-1", now=NOW)
    assert C.issue(f, "kill", "chief", "w1", "lane", "stop",
                   ttl=10, idem="kill-1", now=NOW + 9) == x
    n = len(lines(f))
    e = raises(lambda: C.issue(f, "kill", "chief", "w1", "lane", "stop",
                               ttl=9999, idem="kill-1", now=NOW + 10), 4)
    assert "expired" in str(e) and "new --id" in str(e), e
    assert len(lines(f)) == n

    # duplicate JSON keys + v type strictness: corrupt, fail closed.
    orig = open(f).read()
    row = json.loads(orig.splitlines()[0])
    dup = orig.splitlines()[0].replace('"kind":"assign"',
                                       '"kind":"assign","kind":"kill"')
    assert dup != orig.splitlines()[0]
    for text, label in [(dup + "\n", "duplicate kind key"),
                        (orig + dup.replace('"seq":1', '"seq":99') + "\n",
                         "duplicate key on appended row")]:
        open(f, "w").write(text)
        e = raises(lambda: C.poll(f, "w1", now=NOW), 4)
        assert "duplicate JSON key" in str(e), (label, e)
        raises(lambda: C.issue(f, "kill", "chief", "w1", "lane", "",
                               now=NOW), 4)
        assert open(f).read() == text, label
    for bad_v in (True, 1.0, "1", 2, None):
        open(f, "w").write(json.dumps(dict(row, v=bad_v)) + "\n")
        raises(lambda: C.poll(f, "w1", now=NOW), 4)
    open(f, "w").write(orig)

    # seq overflow cap: MAX_SEQ row reads/polls, next append fails loud
    # with nothing appended; MAX_SEQ+1 (and 2**63-1) rows are corrupt.
    cap = dict(row, seq=C.MAX_SEQ, id="cap-1")
    open(f, "w").write(json.dumps(cap) + "\n")
    assert [x["seq"] for x in C.poll(f, "w1", now=NOW)] == [C.MAX_SEQ]
    e = raises(lambda: C.issue(f, "assign", "chief", "w1", "lane", "t",
                               now=NOW), 4)
    assert "seq space exhausted" in str(e), e
    e = raises(lambda: C.ack(f, C.MAX_SEQ, "w1", now=NOW), 4)  # ack append too
    assert "seq space exhausted" in str(e), e
    assert len(lines(f)) == 1
    for bad_seq in (C.MAX_SEQ + 1, 2**63 - 1, True, 1.0):
        open(f, "w").write(json.dumps(dict(row, seq=bad_seq)) + "\n")
        raises(lambda: C.poll(f, "w1", now=NOW), 4)
    raises(lambda: C.poll(f, "w1", after=C.MAX_SEQ + 1, now=NOW), 2)
    raises(lambda: C.status(f, C.MAX_SEQ + 1, now=NOW), 2)
    open(f, "w").write(orig)

    # require-known fresh: stale/future/bad-ts/dup-key check-ins refuse;
    # boundary (exactly 1h) passes; newest matching row decides.
    chk = os.path.join(d, "checkins.jsonl")

    def chk_write(rows):
        open(chk, "w").write("".join(
            (r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))

    base = {"agent": "w1", "lane": "lane", "status": "working", "note": "x"}
    for rows, label in [
            ([dict(base, ts=NOW - 3601)], "stale >1h"),
            ([dict(base, ts=NOW + 301)], "future beyond skew"),
            ([dict(base, ts=True)], "bool ts"),
            ([dict(base, ts=str(NOW))], "str ts"),
            (['{"agent":"ghost","agent":"w1","lane":"lane","ts":%d}' % NOW],
             "duplicate-key check-in is not evidence")]:
        chk_write(rows)
        e = raises(lambda: C.issue(f, "kill", "chief", "w1", "lane", "",
                                   now=NOW, require_known=True), 4)
        assert label.split()[0] in str(e) or "unknown" in str(e) \
            or "stale" in str(e), (label, e)
    chk_write([dict(base, ts=NOW - 7200), dict(base, ts=NOW - 3600)])
    C.issue(f, "redirect", "chief", "w1", "lane", "switch",
            now=NOW, require_known=True)  # newest exactly at boundary: ok

    # require-known under lock: check-in landing while the issuer waits
    # on the commands lock must count (read at append decision, not a
    # pre-lock snapshot that would refuse this fresh target).
    import fcntl
    chk_write([dict(base, ts=NOW - 7200)])  # stale at call time
    lockfd = os.open(f + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(lockfd, fcntl.LOCK_EX)
    outcome = []
    t = threading.Thread(target=lambda: outcome.append(
        C.issue(f, "kill", "chief", "w1", "lane", "stop", now=NOW,
                require_known=True)))
    t.start()
    t.join(0.3)
    assert t.is_alive() and not outcome  # blocked on lock, not refused
    chk_write([dict(base, ts=NOW)])      # fresh check-in lands meanwhile
    fcntl.flock(lockfd, fcntl.LOCK_UN); os.close(lockfd)
    t.join(5)
    assert not t.is_alive() and outcome and outcome[0]["kind"] == "kill", outcome

# adapters: poll/ack consumer snippet + spoof warning in all 4, wrap
# failure visible (no || true anywhere in adapter examples).
for name, agent in [("claude-code", "claude"), ("codex", "codex"),
                    ("hermes", "hermes"), ("muse", "muse")]:
    text = open(os.path.join(ROOT, f"examples/adapters/{name}.md")).read()
    for needle in ("command.sh poll", f"--agent {agent}", "command.sh ack",
                   "SPOOF", "never execute", "kill"):
        assert needle in text, (name, needle)
wrap_src = open(os.path.join(ROOT, "examples/adapters/wrap.sh")).read()
settings_src = open(os.path.join(
    ROOT, "examples/adapters/claude-settings.json")).read()
assert "|| true" not in wrap_src and "|| true" not in settings_src
cmds_doc = open(os.path.join(ROOT, "docs/COMMANDS.md")).read()
assert "SPOOF" in cmds_doc[:2000], "spoof warning not prominent in COMMANDS.md"
threat = open(os.path.join(ROOT, "docs/THREAT-MODEL.md")).read()
assert "command" in threat.lower() and "SPOOF" in threat
with tempfile.TemporaryDirectory() as d:
    stub = os.path.join(d, "stub"); os.makedirs(stub)
    open(os.path.join(stub, "checkin.sh"), "w").write(
        "#!/bin/sh\necho checkin-down >&2\nexit 3\n")
    os.chmod(os.path.join(stub, "checkin.sh"), 0o755)
    env = dict(os.environ, FLEET_GIF_HOME=stub)
    wrap = os.path.join(ROOT, "examples/adapters/wrap.sh")
    p = subprocess.run([wrap, "codex", "lane", "--", "true"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 3 and "WARNING" in p.stderr \
        and "check-in failed" in p.stderr, p  # visible, not || true
    p = subprocess.run([wrap, "codex", "lane", "--", "sh", "-c", "exit 7"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 7 and "WARNING" in p.stderr, p  # cmd code wins

# CLI + command.sh smoke, exit codes
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "commands.jsonl")
    sh = os.path.join(ROOT, "command.sh")

    def cli(*args):
        return subprocess.run(["sh", sh, "--file", f, "--now", str(NOW), *args],
                              capture_output=True, text=True)

    p = cli("assign", "--from", "chief", "--agent", "w1", "--lane", "ingest",
            "--note", "$(touch SHOULD_NOT_EXIST)", "--id", "cli-1")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["seq"] == 1
    p = cli("poll", "--agent", "w1")
    assert p.returncode == 0 and len(p.stdout.splitlines()) == 1, p
    p = cli("ack", "--seq", "1", "--from", "intruder")
    assert p.returncode == 4 and "only target" in p.stderr, p
    p = cli("ack", "--seq", "1", "--from", "w1")
    assert p.returncode == 0, p.stderr
    p = cli("status", "--seq", "1")
    assert json.loads(p.stdout)["state"] == "acked", p.stdout
    p = cli("assign", "--from", "chief", "--agent", "w1", "--lane", "ingest",
            "--note", "$(touch SHOULD_NOT_EXIST)", "--id", "cli-1")
    assert p.returncode == 4 and "already acked" in p.stderr, p  # no replay lie
    p = cli("assign", "--from", "chief", "--agent", "../evil",
            "--lane", "x", "--note", "n")
    assert p.returncode == 2, p
    assert not os.path.exists(os.path.join(d, "SHOULD_NOT_EXIST"))
    assert not os.path.exists(os.path.join(ROOT, "SHOULD_NOT_EXIST"))

print("test_command PASS")
