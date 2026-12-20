#!/usr/bin/env python3
"""sync.py counterexamples: tamper, forgery, replay, fork, rollback,
merge idempotence, 3-host simulation, path traversal, shell-payload
notes. Hermetic tmp dirs only; synthetic keys/hosts/timestamps."""
import hashlib, json, os, stat, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sync as S

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1_800_000_000
KEY = bytes.fromhex("11" * 32)
WRONG = bytes.fromhex("22" * 32)


def raises(fn, code=None, needle=None):
    try:
        fn()
    except S.SyncError as e:
        assert code is None or e.code == code, (e, e.code)
        assert needle is None or needle in str(e), e
        return e
    raise AssertionError("expected SyncError")


def seg(d, host):
    return os.path.join(d, host + ".jsonl")


def read_rows(path):
    return [json.loads(l) for l in open(path).read().splitlines()]


def write_rows(path, rows):
    with open(path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True,
                                separators=(",", ":")) + "\n")


def cli(*args, env=None):
    e = dict(os.environ); e.pop(S.ENV_KEY, None)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, os.path.join(ROOT, "sync.py"),
                           *args], capture_output=True, text=True, env=e)


with tempfile.TemporaryDirectory() as d:
    # ---- keygen / load_key -------------------------------------------
    kf = os.path.join(d, "sync.key")
    fp = S.keygen(kf)
    assert stat.S_IMODE(os.stat(kf).st_mode) == 0o600
    key, warn = S.load_key(kf)
    assert len(key) == 32 and warn is None and S.fingerprint(key) == fp
    assert key.hex() not in fp  # fingerprint never leaks the secret
    raises(lambda: S.keygen(kf), 2, "refusing to overwrite")
    bad = os.path.join(d, "bad.key"); open(bad, "w").write("hunter2\n")
    raises(lambda: S.load_key(bad), 2, "bad key")
    os.chmod(kf, 0o644)
    _, warn = S.load_key(kf)
    assert warn and "chmod 600" in warn
    os.chmod(kf, 0o600)

    # ---- sign: chain, seq, monotonic ts, validation ------------------
    a = os.path.join(d, "a")
    r1 = S.sign(a, "host-a", KEY, "worker-1", "ingest", "working",
                "shard 3", ts=NOW)
    r2 = S.sign(a, "host-a", KEY, "worker-1", "ingest", "done",
                "2100 labels", ts=NOW + 60)
    assert (r1["seq"], r2["seq"]) == (1, 2)
    assert r1["prev_hash"] == S.GENESIS and r2["prev_hash"] == r1["hash"]
    assert S.verify_segment(seg(a, "host-a"), KEY, now=NOW + 60) == [r1, r2]
    raises(lambda: S.sign(a, "host-a", KEY, "w", "l", "working", "",
                          ts=NOW + 59), 2, "before last row")
    raises(lambda: S.sign(a, "host-a", KEY, "w", "l", "bogus", "",
                          ts=NOW + 61), 2, "bad status")
    assert S.sign(a, "host-a", KEY, "w", "l", "needs-human", "",
                  ts=NOW + 61)["status"] == "needs_human"  # normalised
    rows_a = read_rows(seg(a, "host-a"))
    assert len(rows_a) == 3

    # path traversal / bad identity shapes never reach the filesystem
    for evil in ("../evil", "host/a", "HOST-A", "-host", "host_a", ""):
        raises(lambda e=evil: S.sign(a, e, KEY, "w", "l", "working", "",
                                     ts=NOW), 2, "bad host")
    raises(lambda: S.sign(a, "host-a", KEY, "../w", "l", "working", "",
                          ts=NOW), 2, "bad agent")
    assert not os.path.exists(os.path.join(d, "evil.jsonl"))

    # ---- tamper: every edit class rejected, sign refuses to extend ---
    counter = [0]

    def tampered(mutate, needle):
        counter[0] += 1
        td = os.path.join(d, f"t{counter[0]}")
        os.makedirs(td)
        rows = [dict(r) for r in rows_a]
        mutate(rows)
        write_rows(seg(td, "host-a"), rows)
        raises(lambda: S.verify_segment(seg(td, "host-a"), KEY,
                                        now=NOW + 3600), 4, needle)
        raises(lambda: S.sign(td, "host-a", KEY, "w", "l", "working", "",
                              ts=NOW + 3600), 4)  # never append onto rot
        return td

    tampered(lambda rs: rs[0].update(note="forged done"), "hash mismatch")
    tampered(lambda rs: rs[1].update(status="done", note="x"),
             "hash mismatch")
    tampered(lambda rs: rs[1].update(sig="00" * 32), "signature mismatch")
    tampered(lambda rs: rs.pop(1), "seq is")                # deleted middle
    tampered(lambda rs: rs.reverse(), "seq is")             # reordered
    tampered(lambda rs: rs.append(dict(rs[-1])), "seq is")  # replayed row
    tampered(lambda rs: rs[2].update(prev_hash=S.GENESIS), "prev_hash")
    # forged append by a non-holder who can compute hashes but not HMAC
    def forge(rs):
        payload = {"v": 1, "alg": S.ALG, "host": "host-a", "seq": 4,
                   "ts": NOW + 120, "agent": "worker-1", "lane": "ingest",
                   "status": "done", "note": "trust me",
                   "prev_hash": rs[-1]["hash"]}
        h = S._record_hash(payload)
        rs.append(dict(payload, hash=h, sig=S._record_sig(WRONG, h)))
    tampered(forge, "signature mismatch")
    # wrong key verifies nothing; duplicate JSON keys are corrupt
    raises(lambda: S.verify_segment(seg(a, "host-a"), WRONG,
                                    now=NOW + 3600), 4, "signature")
    dup = os.path.join(d, "dup"); os.makedirs(dup)
    line = open(seg(a, "host-a")).readline().strip()
    open(seg(dup, "host-a"), "w").write(
        line[:-1] + ',"status":"done"}\n')
    raises(lambda: S.verify_segment(seg(dup, "host-a"), KEY,
                                    now=NOW + 3600), 4, "duplicate")
    # torn tail (partial copy) fails loud
    torn = os.path.join(d, "torn"); os.makedirs(torn)
    data = open(seg(a, "host-a"), "rb").read()
    open(seg(torn, "host-a"), "wb").write(data[:-10])
    raises(lambda: S.verify_segment(seg(torn, "host-a"), KEY,
                                    now=NOW + 3600), 4, "torn")
    # transplant: host-a rows filed as host-b are rejected
    tr = os.path.join(d, "tr"); os.makedirs(tr)
    write_rows(seg(tr, "host-b"), rows_a)
    raises(lambda: S.verify_segment(seg(tr, "host-b"), KEY,
                                    now=NOW + 3600), 4, "transplanted")
    # future-dated row (conflict poisoning) rejected beyond skew
    fut = os.path.join(d, "fut"); os.makedirs(fut)
    S.sign(fut, "host-f", KEY, "w", "l", "done", "", ts=NOW + 10_000)
    raises(lambda: S.verify_segment(seg(fut, "host-f"), KEY, now=NOW),
           4, "future")
    assert S.verify_segment(seg(fut, "host-f"), KEY,
                            now=NOW + 10_000)  # fine once time arrives

    # ---- rollback/truncation: invisible alone, caught by pinned head -
    rb = os.path.join(d, "rb"); os.makedirs(rb)
    write_rows(seg(rb, "host-a"), rows_a[:2])       # tail cut off
    assert len(S.verify_segment(seg(rb, "host-a"), KEY,
                                now=NOW + 3600)) == 2  # chain alone: OK
    anchor = {"host-a": (3, rows_a[2]["hash"])}
    _, rejected = S.collect([rb], KEY, now=NOW + 3600, anchors=anchor)
    assert rejected and "rollback" in rejected[0]["error"], rejected
    segs, rejected = S.collect([a], KEY, now=NOW + 3600, anchors=anchor)
    assert not rejected and len(segs["host-a"]) == 3
    # anchor still satisfied by a longer descendant segment
    S.sign(a, "host-a", KEY, "worker-1", "curate", "working", "",
           ts=NOW + 120)
    segs, rejected = S.collect([a], KEY, now=NOW + 3600, anchors=anchor)
    assert not rejected and len(segs["host-a"]) == 4

    # ---- 3-host simulation + deterministic merge + latest-wins -------
    sim = os.path.join(d, "sim")
    # same agent+lane on two hosts = conflict; ts decides, host breaks ties
    S.sign(sim, "host-b", KEY, "worker-1", "ingest", "blocked",
           "b sees a block", ts=NOW + 30)
    S.sign(sim, "host-c", KEY, "worker-2", "render", "working", "",
           ts=NOW + 30)
    S.sign(sim, "host-c", KEY, "worker-2", "render", "done",
           "frames ok", ts=NOW + 90)
    out1 = os.path.join(d, "merged1.jsonl")
    rows, report = S.merge([sim, a], KEY, out=out1, now=NOW + 3600)
    order = [(r["ts"], r["host"], r["seq"]) for r in rows]
    assert order == sorted(order) and len(rows) == 7
    assert report["ok"] and not report["partial"]
    assert set(report["hosts"]) == {"host-a", "host-b", "host-c"}
    # host-a done@NOW+60 beats host-b blocked@NOW+30 for worker-1/ingest
    win = S.latest(rows)[("worker-1", "ingest")]
    assert (win["host"], win["status"]) == ("host-a", "done"), win
    conf = report["conflicts_latest_wins"]
    assert len(conf) == 1 and conf[0]["winner"]["host"] == "host-a", conf
    merged = read_rows(out1)
    assert merged[0].keys() == {"agent", "lane", "status", "note", "ts",
                                "host", "seq", "host_seq", "hash"}
    # seq renumbered 1..N in merge order; host_seq is per-host provenance
    assert [r["seq"] for r in merged] == list(range(1, len(merged) + 1))
    assert [(r["host"], r["host_seq"]) for r in merged] == \
        [(r["host"], r["seq"]) for r in rows]
    # tie on ts: host name breaks it deterministically (host-c > host-b)
    tie = os.path.join(d, "tie")
    S.sign(tie, "host-b", KEY, "w", "l", "blocked", "", ts=NOW)
    S.sign(tie, "host-c", KEY, "w", "l", "working", "", ts=NOW)
    trows, _ = S.merge([tie], KEY, now=NOW)
    assert S.latest(trows)[("w", "l")]["host"] == "host-c"

    # merge idempotent: same dirs twice, duplicated dirs, prefix copies
    out2 = os.path.join(d, "merged2.jsonl")
    S.merge([a, sim, a], KEY, out=out2, now=NOW + 3600)  # order/dup-proof
    assert open(out1, "rb").read() == open(out2, "rb").read()
    prefix = os.path.join(d, "prefix"); os.makedirs(prefix)
    write_rows(seg(prefix, "host-a"), read_rows(seg(a, "host-a"))[:2])
    prows, preport = S.merge([a, prefix], KEY, now=NOW + 3600)
    assert len(prows) == 4 and preport["ok"]  # stale copy is a subset

    # ---- fork: divergent same-host histories quarantine the host -----
    fork = os.path.join(d, "fork")
    S.sign(fork, "host-a", KEY, "worker-1", "ingest", "working",
           "shard 3", ts=NOW)                       # same seq1 as `a`...
    S.sign(fork, "host-a", KEY, "worker-1", "ingest", "failed",
           "divergent history", ts=NOW + 60)        # ...different seq2
    out3 = os.path.join(d, "merged3.jsonl")
    raises(lambda: S.merge([a, fork], KEY, out=out3, now=NOW + 3600),
           4, "fork")
    assert not os.path.exists(out3)                # strict: nothing written
    frows, freport = S.merge([a, sim, fork], KEY, out=out3, strict=False,
                             now=NOW + 3600)
    assert freport["partial"] and "host-a" not in freport["hosts"]
    assert {r["host"] for r in frows} == {"host-b", "host-c"}  # no branch won
    assert any("fork" in r["error"] for r in freport["rejected"])

    # strict merge refuses a tampered segment; skip-invalid quarantines
    out4 = os.path.join(d, "merged4.jsonl")
    raises(lambda: S.merge([sim, torn], KEY, out=out4, now=NOW + 3600), 4)
    assert not os.path.exists(out4)
    _, qreport = S.merge([sim, torn], KEY, out=out4, strict=False,
                         now=NOW + 3600)
    assert qreport["partial"] and set(qreport["hosts"]) == {"host-b",
                                                            "host-c"}

    # ---- discovery guards: symlinks, bad filenames, output placement -
    guard = os.path.join(d, "guard"); os.makedirs(guard)
    os.symlink(seg(a, "host-a"), seg(guard, "host-a"))
    open(os.path.join(guard, "..evil.jsonl"), "w").write("{}\n")
    open(os.path.join(guard, "notes.txt"), "w").write("ignored\n")
    _, rejected = S.collect([guard], KEY, now=NOW + 3600)
    errs = " ".join(r["error"] for r in rejected)
    assert "symlink" in errs and "not a valid" in errs, rejected
    raises(lambda: S.sign(guard, "host-a", KEY, "w", "l", "working", "",
                          ts=NOW + 200), 4, "symlink")
    raises(lambda: S.merge([sim], KEY, out=seg(sim, "merged"),
                           now=NOW + 3600), 2, "inside input")
    link = os.path.join(d, "link.jsonl"); os.symlink(out1, link)
    raises(lambda: S.merge([sim], KEY, out=link, now=NOW + 3600),
           2, "symlink")

    # shell-payload note is inert data end to end
    marker = os.path.join(d, "pwned")
    payload = f"$(touch {marker}); `touch {marker}`; rm -rf /"
    sh = os.path.join(d, "sh")
    S.sign(sh, "host-s", KEY, "w", "l", "blocked", payload, ts=NOW)
    S.merge([sh], KEY, out=os.path.join(d, "sh-merged.jsonl"), now=NOW)
    assert not os.path.exists(marker)
    src = open(os.path.join(ROOT, "sync.py")).read()
    for prim in ("subprocess", "os.system", "Popen", "eval(", "exec(",
                 "socket", "urllib"):
        assert prim not in src, prim

    # empty/wrong dir fails visible, never merges to a green empty fleet
    empty = os.path.join(d, "empty"); os.makedirs(empty)
    raises(lambda: S.merge([empty], KEY, now=NOW), 4, "no segments found")
    raises(lambda: S.merge([empty], KEY, strict=False, now=NOW), 4,
           "no segments found")
    raises(lambda: S.collect([sim], KEY, now=NOW, skew=-1), 2, "skew")

    # concurrent signers on one segment: lock serialises, chain intact
    import threading
    conc = os.path.join(d, "conc")
    def worker(n):
        for i in range(5):
            S.sign(conc, "host-a", KEY, f"w{n}", "lane", "working",
                   f"{n}-{i}", ts=NOW)
    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    crows = S.verify_segment(seg(conc, "host-a"), KEY, now=NOW)
    assert [r["seq"] for r in crows] == list(range(1, 21))

    # ---- K1: merged seq must not bury needs_human in consumers -------
    # Busy host-a ends worker-1/ingest done at host_seq 20; quiet
    # host-b then escalates the same lane needs_human at host_seq 1.
    # Consumers treat seq as latest-wins authority, so emitting
    # per-host seq would render done/D1 everywhere. Merged seq is
    # renumbered in merge order; every consumer must show !1.
    k1 = os.path.join(d, "k1")
    for i in range(19):
        S.sign(k1, "host-a", KEY, "worker-1", "ingest", "working",
               f"shard {i}", ts=NOW + i)
    S.sign(k1, "host-a", KEY, "worker-1", "ingest", "done",
           "2100 labels", ts=NOW + 19)
    S.sign(k1, "host-b", KEY, "worker-1", "ingest", "needs_human",
           "license decision", ts=NOW + 60)
    k1out = os.path.join(d, "k1-merged.jsonl")
    S.merge([k1], KEY, out=k1out, now=NOW + 3600)
    k1rows = read_rows(k1out)
    assert [r["seq"] for r in k1rows] == list(range(1, 22))
    assert (k1rows[-1]["status"], k1rows[-1]["host_seq"]) == \
        ("needs_human", 1), k1rows[-1]
    assert (k1rows[-2]["status"], k1rows[-2]["host_seq"]) == ("done", 20)
    now_s = str(NOW + 120)
    # badge consumer
    r = subprocess.run([sys.executable,
                        os.path.join(ROOT, "integrations", "badge.py"),
                        k1out, "--json", "--now", now_s],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    badge = json.loads(r.stdout)
    assert badge["label"].startswith("!1") and \
        badge["counts"]["needs_human"] == 1 and \
        badge["counts"]["done"] == 0, badge
    # fleet GIF consumer (main.rs, human-first default)
    grid = os.environ.get("FLEET_GIF_BIN")
    if not grid:
        grid = os.path.join(d, "fleet-gif-grid")
        rustc = os.path.expanduser("~/.cargo/bin/rustc")
        if not os.path.exists(rustc):
            rustc = "rustc"
        r = subprocess.run([rustc, "-O", "-o", grid,
                            os.path.join(ROOT, "main.rs")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
    r = subprocess.run([grid, k1out, os.path.join(d, "k1.gif"), now_s],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "triage=!1" in r.stdout, \
        (r.stdout, r.stderr)
    # Rust core render + watch consumers
    cargo = os.path.expanduser("~/.cargo/bin/cargo")
    if not os.path.exists(cargo):
        cargo = "cargo"
    r = subprocess.run([cargo, "build", "--release", "--quiet",
                        "--manifest-path",
                        os.path.join(ROOT, "rust", "Cargo.toml")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    core = os.path.join(ROOT, "rust", "target", "release",
                        "fleet-gif-core")
    # human-first: plain-word header, never the coded "!1 … D0"
    env = {k: v for k, v in os.environ.items()
           if k not in ("FLEET_MICRO", "FLEET_GIF_MICRO")}
    r = subprocess.run([core, "render", k1out,
                        os.path.join(d, "k1-core.gif"), now_s],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "NEEDS YOU 1" in r.stdout and \
        "DONE 0" in r.stdout and "!1" not in r.stdout, \
        (r.stdout, r.stderr)
    human_bytes = os.path.getsize(os.path.join(d, "k1-core.gif"))
    # micro opt-in (rust crate env): same state, smaller coded GIF
    r = subprocess.run([core, "render", k1out,
                        os.path.join(d, "k1-core-micro.gif"), now_s],
                       capture_output=True, text=True,
                       env={**env, "FLEET_GIF_MICRO": "1"})
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert os.path.getsize(os.path.join(d, "k1-core-micro.gif")) \
        < human_bytes
    r = subprocess.run([core, "watch", k1out, "--once", "--no-render",
                        "--now", now_s], capture_output=True, text=True,
                       env=env)
    assert r.returncode == 0 and "ALERT NEEDS YOU 1" in r.stdout and \
        "ACT worker-1/ingest needs_human" in r.stdout, \
        (r.stdout, r.stderr)

    # ---- K7: sync notes reject C1 + bidi controls ---------------------
    for bad_note in ("a\u0085b", "a\u009bb", "a\u202eb", "a\u2066b",
                     "a\u200fb", "a\u061cb"):
        raises(lambda n=bad_note: S.sign(
            os.path.join(d, "k7"), "host-a", KEY, "w", "l", "working", n,
            ts=NOW), 2, "bidi")
    # verify path too: a holder-crafted signed row with a bidi note
    k7 = os.path.join(d, "k7v"); os.makedirs(k7)
    payload = {"v": 1, "alg": S.ALG, "host": "host-a", "seq": 1,
               "ts": NOW, "agent": "w", "lane": "l", "status": "done",
               "note": "safe\u202egnp.exe", "prev_hash": S.GENESIS}
    h = S._record_hash(payload)
    write_rows(seg(k7, "host-a"),
               [dict(payload, hash=h, sig=S._record_sig(KEY, h))])
    raises(lambda: S.verify_segment(seg(k7, "host-a"), KEY, now=NOW),
           4, "bidi")
    # ordinary unicode (incl. ZWJ emoji) still signs fine
    S.sign(os.path.join(d, "k7ok"), "host-a", KEY, "w", "l", "working",
           "caf\u00e9 \u65e5\u672c \U0001f468\u200d\U0001f4bb", ts=NOW)

    # ---- K8: collect/verify cap before read ---------------------------
    big = os.path.join(d, "big"); os.makedirs(big)
    with open(seg(big, "host-a"), "wb") as fh:
        fh.write(b"\xff" * 5000)  # invalid UTF-8 AND over the patched cap
    saved = S.MAX_SEGMENT_BYTES
    try:
        S.MAX_SEGMENT_BYTES = 100
        _, rejected = S.collect([big], KEY, now=NOW)
        assert rejected and "over 100 bytes" in rejected[0]["error"], \
            rejected  # size rejected from stat, content never decoded
        raises(lambda: S.verify_segment(seg(big, "host-a"), KEY, now=NOW),
               4, "over 100 bytes")
    finally:
        S.MAX_SEGMENT_BYTES = saved
    saved_rows = S.MAX_MERGE_ROWS
    try:
        S.MAX_MERGE_ROWS = 1
        raises(lambda: S.collect([sim], KEY, now=NOW + 3600), 4,
               "rows total")
    finally:
        S.MAX_MERGE_ROWS = saved_rows

    # ---- CLI: keygen/sign/verify/merge, exit codes -------------------
    cdir = os.path.join(d, "cli"); os.makedirs(cdir)
    ck = os.path.join(cdir, "k.hex")
    r = cli("keygen", "--out", ck)
    assert r.returncode == 0 and json.loads(r.stdout)["fingerprint"]
    assert open(ck).read().strip() not in r.stdout  # secret never printed
    assert cli("keygen", "--out", ck).returncode == 2
    segdir = os.path.join(cdir, "segs")
    for host, status, ts in (("host-a", "working", NOW),
                             ("host-b", "done", NOW + 10)):
        r = cli("sign", "--dir", segdir, "--host", host, "--agent", "w1",
                "--lane", "ingest", "--status", status, "--note", "synthetic",
                "--ts", str(ts), "--key-file", ck)
        assert r.returncode == 0, r.stderr
    r = cli("verify", "--dir", segdir, "--key-file", ck,
            "--now", str(NOW + 100))
    assert r.returncode == 0 and json.loads(r.stdout)["ok"], r.stdout
    head = json.loads(r.stdout)["hosts"]["host-a"]
    anchor_arg = f"host-a:{head['head_seq']}:{head['head_hash']}"
    cout = os.path.join(cdir, "merged.jsonl")
    r = cli("merge", "--dir", segdir, "--out", cout, "--key-file", ck,
            "--now", str(NOW + 100), "--expect-head", anchor_arg)
    assert r.returncode == 0, r.stderr
    assert len(read_rows(cout)) == 2
    # tamper via CLI: verify/merge exit 4, merged file untouched
    before = open(cout, "rb").read()
    rows = read_rows(seg(segdir, "host-b")); rows[0]["note"] = "forged"
    write_rows(seg(segdir, "host-b"), rows)
    r = cli("verify", "--dir", segdir, "--key-file", ck,
            "--now", str(NOW + 100))
    assert r.returncode == 4 and not json.loads(r.stdout)["ok"]
    r = cli("merge", "--dir", segdir, "--out", cout, "--key-file", ck,
            "--now", str(NOW + 100))
    assert r.returncode == 4 and open(cout, "rb").read() == before
    r = cli("merge", "--dir", segdir, "--out", cout, "--key-file", ck,
            "--now", str(NOW + 100), "--skip-invalid")
    assert r.returncode == 5 and json.loads(r.stdout)["partial"]
    assert [x["host"] for x in read_rows(cout)] == ["host-a"]
    # env-var key path + no-key error
    r = cli("verify", "--dir", segdir, "--now", str(NOW + 100),
            env={S.ENV_KEY: open(ck).read().strip()})
    assert r.returncode == 4  # key accepted; tampered segment still fails
    assert cli("verify", "--dir", segdir).returncode == 2
    # uppercase hex key via env is accepted input; records stay canonical
    r = cli("verify", "--dir", segdir, "--now", str(NOW + 100),
            env={S.ENV_KEY: open(ck).read().strip().upper()})
    assert r.returncode == 4  # key parsed; tampered segment still fails
    # duplicate anchors and empty dir are loud, not last-wins/green
    r = cli("verify", "--dir", segdir, "--key-file", ck,
            "--expect-head", anchor_arg, "--expect-head", anchor_arg)
    assert r.returncode == 2 and "duplicate" in r.stderr
    emptydir = os.path.join(cdir, "empty"); os.makedirs(emptydir)
    r = cli("verify", "--dir", emptydir, "--key-file", ck)
    assert r.returncode == 4 and not json.loads(r.stdout)["ok"]

# ---- shipped synthetic examples verify + merge to the committed file --
ex = os.path.join(ROOT, "examples", "sync")
demo_key, warn = S.load_key(os.path.join(ex, "DEMO-KEY-DO-NOT-USE.hex"))
assert warn  # demo key is world-readable by design; warning must fire
with tempfile.TemporaryDirectory() as d:
    out = os.path.join(d, "merged.jsonl")
    rows, report = S.merge([os.path.join(ex, "segments")], demo_key,
                           out=out, now=1_735_689_600)
    assert report["ok"] and set(report["hosts"]) == {"host-a", "host-b",
                                                     "host-c"}
    # Committed example may predate the seq renumbering (K1): compare
    # semantically -- same rows/provenance, seq = merge position,
    # host_seq = the example's per-host seq (or its host_seq once
    # regenerated). Regenerate with the merge command in docs/SYNC.md.
    got, want = read_rows(out), read_rows(os.path.join(ex, "merged.jsonl"))
    assert len(got) == len(want)
    for i, (g, w) in enumerate(zip(got, want), start=1):
        assert g["seq"] == i, g
        assert g["host_seq"] == w.get("host_seq", w["seq"]), (g, w)
        for f in ("agent", "lane", "status", "note", "ts", "host", "hash"):
            assert g[f] == w[f], (f, g, w)

print("test_sync PASS")
