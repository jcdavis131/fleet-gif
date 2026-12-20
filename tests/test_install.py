#!/usr/bin/env python3
"""Hermetic v0.2 install/adapters/bench test: scratch prefix only,
synthetic state, no real fleet files touched. Builds the renderer
once via a real prefix install (needs rustc; static/bench/adapter
checks still run without it)."""
import json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)

# --- static: installer shape -----------------------------------------
install = os.path.join(ROOT, "install.sh")
ok(os.access(install, os.X_OK), "install.sh not executable")
ok(run(["sh", "-n", install]).returncode == 0, "install.sh fails sh -n")
for line in open(install):
    ok(not re.search(r"(^|[;&|]\s*)sudo\b", line), f"sudo in install.sh: {line}")
src = open(install).read()
for needle in ("--dry-run", "--prefix", "Darwin", "Pillow", "flock", "rustc", "python3",
               "Pillow>=10.1,<12", "no network", "rustc >= 1.70", "python3 >= 3.8",
               "strip", "sha256", "refusing symlinked"):
    ok(needle in src, f"install.sh missing {needle}")
ci = open(os.path.join(ROOT, ".github/workflows/ci.yml")).read()
ok("macos-latest" in ci, "CI has no macOS job")
ok(ci.count("Pillow>=10.1,<12") >= 2, "CI Pillow spec not pinned like install.sh")
upd = open(os.path.join(ROOT, "update.sh")).read()
ok("./bin/flock" in upd, "update.sh does not route through the flock shim")

rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
have_rustc = os.access(rustc, os.X_OK)

tmp = tempfile.mkdtemp(prefix="fleet-gif-install-test-")
try:
    # --- dry-run writes nothing --------------------------------------
    prefix = os.path.join(tmp, "prefix")
    r = run([install, "--dry-run", "--prefix", prefix])
    if have_rustc:
        ok(r.returncode == 0, r.stdout + r.stderr)
        ok(not os.path.exists(prefix), "dry-run created the prefix")
        for needle in ("dry-run", "Pillow", "flock", "python3", "rustc", "no files written",
                       "no network", "sha256"):
            ok(needle in r.stdout, f"dry-run output missing {needle}:\n{r.stdout}")

    if have_rustc:
        # --- real prefix install (flock shim forced) ------------------
        r = run([install, "--prefix", prefix, "--flock-shim"])
        ok(r.returncode == 0, r.stdout + r.stderr)
        ok("smoke test: PASS" in r.stdout, r.stdout)
        for rel in ("fleet-gif", "checkin.sh", "main.rs", "micro.py", "codec.py",
                    "micro-lanes.json", "bin/flock", "bin/fleet-checkin",
                    "examples/adapters/wrap.sh", "docs/ADAPTERS.md"):
            ok(os.path.isfile(os.path.join(prefix, rel)), f"missing installed {rel}")
        ok(os.access(os.path.join(prefix, "fleet-gif"), os.X_OK), "binary not executable")
        ok(json.load(open(os.path.join(prefix, "micro-lanes.json")))
           == json.load(open(os.path.join(ROOT, "examples/micro-lanes.json"))),
           "seeded lane registry differs from examples")
        ok(not os.path.exists(os.path.join(prefix, "checkins.jsonl")),
           "install created real check-in state (smoke must stay synthetic)")

        # --- idempotent rerun; existing state never overwritten -------
        binp = os.path.join(prefix, "fleet-gif")
        before = (os.stat(binp).st_mtime_ns, open(binp, "rb").read())
        sentinel = '{"agent":"sentinel","lane":"ingest","status":"working","note":"keep me","ts":1797523000,"seq":1}\n'
        open(os.path.join(prefix, "checkins.jsonl"), "w").write(sentinel)
        lanes = json.load(open(os.path.join(prefix, "micro-lanes.json")))
        lanes["my-lane"] = "zz"
        json.dump(lanes, open(os.path.join(prefix, "micro-lanes.json"), "w"))
        r = run([install, "--prefix", prefix, "--flock-shim"])
        ok(r.returncode == 0, r.stdout + r.stderr)
        ok("unchanged:" in r.stdout, r.stdout)
        ok((os.stat(binp).st_mtime_ns, open(binp, "rb").read()) == before,
           "rerun rebuilt/changed the binary (not idempotent)")
        ok(open(os.path.join(prefix, "checkins.jsonl")).read() == sentinel,
           "rerun overwrote checkins.jsonl")
        ok(json.load(open(os.path.join(prefix, "micro-lanes.json")))["my-lane"] == "zz",
           "rerun overwrote micro-lanes.json")

        # --- installed check-in end-to-end via flock-shim wrapper -----
        r = run([os.path.join(prefix, "bin/fleet-checkin"),
                 "test-agent", "ingest", "done", "install test row"])
        ok(r.returncode == 0, r.stdout + r.stderr)
        rows = [json.loads(l) for l in open(os.path.join(prefix, "checkins.jsonl"))]
        ok(rows[-1]["agent"] == "test-agent" and rows[-1]["status"] == "done", rows)
        ok(open(os.path.join(prefix, "fleet.gif"), "rb").read(6) == b"GIF89a",
           "installed check-in did not render a GIF89a")

        # --- flock shim lock semantics --------------------------------
        import fcntl
        lockfile = os.path.join(tmp, "held.lock")
        fd = os.open(lockfile, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        shim = os.path.join(prefix, "bin/flock")
        r = run(["sh", "-c", f'exec 9>{lockfile}; "{shim}" -w 1 9'])
        ok(r.returncode != 0, "shim acquired a held lock")
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)
        r = run(["sh", "-c", f'exec 9>{lockfile}; "{shim}" -w 2 9'])
        ok(r.returncode == 0, f"shim failed on free lock: {r.stderr}")
        r = run([shim, "-w", "2", lockfile, "-c", "true"])
        ok(r.returncode == 0, f"shim file/-c form failed: {r.stderr}")

        # --- flock shim -n/-w counterexamples -------------------------
        import time as _time
        fd = os.open(lockfile, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        for args in (["-n", "9"], ["-w", "0", "9"], ["-w", "5", "-n", "9"], ["-ns", "9"],
                     ["--nonblock", "9"], ["--wait=0", "9"]):
            t0 = _time.time()
            r = run(["sh", "-c", f'exec 9>{lockfile}; "{shim}" ' + " ".join(args)])
            ok(r.returncode != 0, f"shim {args} acquired a held lock")
            ok(_time.time() - t0 < 2, f"shim {args} blocked instead of failing fast")
        for args in (["-w"], ["-w", "bogus", "9"], ["-w", "-1", "9"],
                     ["--bogus", "9"], ["-z", "9"]):
            r = run(["sh", "-c", f'exec 9>{lockfile}; "{shim}" ' + " ".join(args)],
                    cwd=tmp)
            ok(r.returncode == 2, f"shim {args} exit={r.returncode} (want usage 2)")
        ok(not os.path.exists(os.path.join(tmp, "--bogus")),
           "shim treated unknown option as a lock filename")
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)
        # shared lock coexists with shared, blocks exclusive -n
        fd = os.open(lockfile, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_SH)
        r = run(["sh", "-c", f'exec 9>{lockfile}; "{shim}" -s -n 9'])
        ok(r.returncode == 0, f"shim shared lock failed: {r.stderr}")
        r = run(["sh", "-c", f'exec 9>{lockfile}; "{shim}" -x -n 9'])
        ok(r.returncode != 0, "shim exclusive -n took a shared-held lock")
        fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)
        # -c takes exactly one command string, quoting preserved
        out_c = os.path.join(tmp, "shim-c.out")
        r = run([shim, lockfile, "-c", f'printf "%s" "a b" > "{out_c}"'])
        ok(r.returncode == 0 and open(out_c).read() == "a b", r.stderr)
        r = run([shim, lockfile, "-c", "true", "extra"])
        ok(r.returncode == 2, "shim -c accepted extra args")

        # --- pre-seeded binary is never executed -----------------------
        evil_prefix = os.path.join(tmp, "evil-prefix"); os.makedirs(evil_prefix)
        marker = os.path.join(tmp, "evil-ran")
        evil = os.path.join(evil_prefix, "fleet-gif")
        open(evil, "w").write(f'#!/bin/sh\ntouch "{marker}"\n')
        os.chmod(evil, 0o755)
        future = _time.time() + 3600
        os.utime(evil, (future, future))  # newer than main.rs: mtime trap
        r = run([install, "--prefix", evil_prefix, "--flock-shim"])
        ok(r.returncode == 0, r.stdout + r.stderr)
        ok(not os.path.exists(marker), "installer executed pre-seeded binary")
        ok(open(evil, "rb").read(4) != b"#!/b", "pre-seeded binary not replaced")
        ok("sha256" in r.stdout, r.stdout)

        # --- symlink refusal: prefix and destination ------------------
        real_dir = os.path.join(tmp, "real-target"); os.makedirs(real_dir)
        link_prefix = os.path.join(tmp, "link-prefix")
        os.symlink(real_dir, link_prefix)
        r = run([install, "--prefix", link_prefix])
        ok(r.returncode != 0 and "symlink" in (r.stdout + r.stderr), r.stdout + r.stderr)
        ok(os.listdir(real_dir) == [], "installer wrote through symlinked prefix")
        victim = os.path.join(tmp, "victim"); open(victim, "w").write("keep")
        sym_prefix = os.path.join(tmp, "sym-prefix"); os.makedirs(sym_prefix)
        os.symlink(victim, os.path.join(sym_prefix, "fleet-gif"))
        r = run([install, "--prefix", sym_prefix])
        ok(r.returncode != 0 and "symlink" in (r.stdout + r.stderr), r.stdout + r.stderr)
        ok(open(victim).read() == "keep", "installer wrote through symlinked binary")

        # --- quoted prefix: spaces, quote, dollar ----------------------
        qprefix = os.path.join(tmp, "fleet prefix's $home")
        r = run([install, "--prefix", qprefix, "--flock-shim"])
        ok(r.returncode == 0, r.stdout + r.stderr)
        ok(os.path.isfile(os.path.join(qprefix, "fleet-gif")), "quoted prefix install missing binary")
        ok("cd '" in r.stdout and f"cd {qprefix}" not in r.stdout,
           f"final instructions do not shell-quote the prefix:\n{r.stdout}")
        r = run([os.path.join(qprefix, "bin/fleet-checkin"),
                 "test-agent", "ingest", "done", "quoted prefix row"])
        ok(r.returncode == 0, r.stdout + r.stderr)

        # --- update.sh routes through ./bin/flock, rebuild-verifies ----
        upd_prefix = os.path.join(tmp, "upd-prefix")
        shutil.copytree(prefix, upd_prefix)
        shim_real = os.path.join(upd_prefix, "bin/flock.real")
        os.rename(os.path.join(upd_prefix, "bin/flock"), shim_real)
        shim_log = os.path.join(tmp, "shim.log")
        open(os.path.join(upd_prefix, "bin/flock"), "w").write(
            f'#!/bin/sh\necho "$@" >> "{shim_log}"\nexec "{shim_real}" "$@"\n')
        os.chmod(os.path.join(upd_prefix, "bin/flock"), 0o755)
        marker2 = os.path.join(tmp, "upd-evil-ran")
        open(os.path.join(upd_prefix, "fleet-gif"), "w").write(
            f'#!/bin/sh\ntouch "{marker2}"\n')
        os.chmod(os.path.join(upd_prefix, "fleet-gif"), 0o755)
        tools = os.path.join(tmp, "tools"); os.makedirs(tools)
        for tool in ("dirname", "mktemp", "cmp", "mv", "rm", "chmod", "strip",
                     "python3", "sh", "cc", "gcc", "ld", "rustc", "sed", "head", "wc", "tr", "cat", "mkdir", "cp", "ln", "basename", "uname"):  # rustc needs a linker
            src_tool = shutil.which(tool)
            if src_tool:
                os.symlink(src_tool, os.path.join(tools, tool))
        ok(not os.path.exists(os.path.join(tools, "flock")), "tools dir must lack flock")
        env = {**os.environ, "PATH": tools}
        r = run([os.path.join(upd_prefix, "update.sh")], env=env)
        ok(r.returncode == 0, r.stdout + r.stderr)
        ok(os.path.exists(shim_log) and "-w" in open(shim_log).read(),
           "update.sh did not use ./bin/flock shim")
        ok(not os.path.exists(marker2), "update.sh executed pre-seeded binary")
        ok(open(os.path.join(upd_prefix, "fleet.gif"), "rb").read(6) == b"GIF89a",
           "update.sh did not regenerate fleet.gif")
        # symlinked output refused before any write through the link
        victim2 = os.path.join(tmp, "upd-victim"); open(victim2, "w").write("keep")
        os.remove(os.path.join(upd_prefix, "fleet.gif"))
        os.symlink(victim2, os.path.join(upd_prefix, "fleet.gif"))
        r = run([os.path.join(upd_prefix, "update.sh")], env=env)
        ok(r.returncode == 3 and open(victim2).read() == "keep",
           f"update.sh wrote through symlinked fleet.gif: {r.returncode}")

        # --- minimum versions enforced --------------------------------
        fakebin = os.path.join(tmp, "fakebin"); os.makedirs(fakebin)
        open(os.path.join(fakebin, "rustc"), "w").write(
            '#!/bin/sh\necho "rustc 1.60.0 (fake)"\n')
        os.chmod(os.path.join(fakebin, "rustc"), 0o755)
        old_prefix = os.path.join(tmp, "old-rustc-prefix")
        r = run([install, "--dry-run", "--prefix", old_prefix],
                env={**os.environ, "PATH": fakebin + os.pathsep + os.environ["PATH"]})
        ok(r.returncode != 0 and "1.70" in (r.stdout + r.stderr), r.stdout + r.stderr)
        ok(not os.path.exists(old_prefix), "old-rustc dry-run created prefix")
        fakepil = os.path.join(tmp, "fakepil"); os.makedirs(os.path.join(fakepil, "PIL"))
        open(os.path.join(fakepil, "PIL/__init__.py"), "w").write('__version__ = "9.0.0"\n')
        r = run([install, "--dry-run", "--prefix", os.path.join(tmp, "old-pil-prefix")],
                env={**os.environ, "PYTHONPATH": fakepil})
        ok(r.returncode == 0 and "too old" in (r.stdout + r.stderr), r.stdout + r.stderr)
    else:
        print("SKIP install-build checks: rustc not found")

    # --- wrap.sh adapter ----------------------------------------------
    stub = os.path.join(tmp, "stubhome"); os.makedirs(stub)
    log = os.path.join(tmp, "wrap.log")
    open(os.path.join(stub, "checkin.sh"), "w").write(
        f'#!/bin/sh\necho "$@" >> "{log}"\n')
    os.chmod(os.path.join(stub, "checkin.sh"), 0o755)
    wrap = os.path.join(ROOT, "examples/adapters/wrap.sh")
    ok(run(["sh", "-n", wrap]).returncode == 0, "wrap.sh fails sh -n")
    env = dict(os.environ, FLEET_GIF_HOME=stub)
    r = run([wrap, "codex", "ingest", "--", "true"], env=env)
    ok(r.returncode == 0, r.stderr)
    r = run([wrap, "codex", "ingest", "--", "sh", "-c", "exit 7"], env=env)
    ok(r.returncode == 7, f"wrap.sh did not propagate exit code: {r.returncode}")
    lines = open(log).read().splitlines()
    ok([l.split()[2] for l in lines] == ["working", "done", "working", "failed"], lines)

    # --- adapter snippets ---------------------------------------------
    for name in ("claude-code", "codex", "hermes", "muse"):
        p = os.path.join(ROOT, f"examples/adapters/{name}.md")
        text = open(p).read()
        for needle in ("checkin.sh", "needs_human", "15 min"):
            ok(needle in text, f"{name}.md missing {needle}")
        ok("freshness" in text.lower(), f"{name}.md missing never-fake-freshness rule")
    settings = json.load(open(os.path.join(ROOT, "examples/adapters/claude-settings.json")))
    ok("SessionStart" in settings["hooks"], "claude-settings.json missing SessionStart hook")
    adapters = open(os.path.join(ROOT, "docs/ADAPTERS.md")).read()
    for name in ("claude-code.md", "codex.md", "hermes.md", "muse.md", "wrap.sh"):
        ok(name in adapters, f"docs/ADAPTERS.md does not index {name}")

    # --- benchmark reproducibility ------------------------------------
    r1 = run([sys.executable, os.path.join(ROOT, "bench_tokens.py"), "--json"])
    r2 = run([sys.executable, os.path.join(ROOT, "bench_tokens.py"), "--json"])
    ok(r1.returncode == 0 and r1.stdout == r2.stdout, "bench --json not reproducible")
    bench = json.loads(r1.stdout)
    ok(bench["seed"] == 20261217 and bench["n"] == 200, bench)
    ok(bench["corpus_sha256"]
       == "9003316dd1606b5e9ba9d952cb217088ff24d76bf48c93a4a5445045577391e6",
       "seeded corpus changed — update docs/BENCHMARKS.md hash/table with it")
    ok(bench["tokenizer"] in ("cl100k_base", "chars/4-estimate"), bench["tokenizer"])
    forms = bench["forms"]
    ok(forms["v2 realistic"]["bytes_per_msg"] > forms["v2 bare (lossy)"]["bytes_per_msg"],
       "realistic form must cost more than lossy bare (metric+next)")
    ok(forms["v2 realistic"]["tok_per_msg"] > forms["v2 bare (lossy)"]["tok_per_msg"], forms)
    ok(bench["examples"]["oa done 87 oc"]["bytes"] == 13, bench["examples"])
    r = run([sys.executable, os.path.join(ROOT, "bench_tokens.py")])
    ok("lossy" in r.stdout and "synthetic seeded corpus" in r.stdout, r.stdout)

    # --- README hero / v0.2 placeholder / demo -------------------------
    readme = open(os.path.join(ROOT, "README.md")).read()
    ok(readme.index("assets/demo.gif") < readme.index("assets/flowchart.gif"),
       "demo GIF is not the hero (must precede flowchart GIF)")
    ok(readme.index("assets/demo.gif") < readme.index("## Quickstart"),
       "hero demo GIF must be at the top")
    for needle in ("Triage first", "What's new in v0.2", "Command verbs",
                   "git clone https://github.com/jcdavis131/fleet-gif.git && cd fleet-gif && ./install.sh",
                   "~5 tokens/msg realistic"):
        ok(needle in readme, f"README missing: {needle}")
    demo = open(os.path.join(ROOT, "assets/demo.gif"), "rb").read()
    ok(demo[:6] == b"GIF89a" and len(demo) > 1000, "assets/demo.gif is not a real GIF")
    try:
        from PIL import Image
        im = Image.open(os.path.join(ROOT, "assets/demo.gif"))
        ok(im.n_frames >= 4, f"demo.gif frames={im.n_frames}")
        im.seek(0)
        ok(im.convert("RGB").getpixel((1, 12)) == (210, 35, 35),
           "demo frame 0 header is not triage red (needs-human present)")
    except ImportError:
        print("SKIP demo pixel checks: Pillow absent")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("test_install PASS")
