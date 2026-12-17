#!/usr/bin/env python3
"""Publish-gate counterexamples: fail-visible arch/flowchart, spool/quote/
collision/seq, registry fail-closed, claims/threat/prior-art docs."""
import copy, json, os, shutil, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FLEET_LANES", os.path.join(ROOT, "examples/micro-lanes.json"))
from PIL import Image
import flowchart as fc, micro

SPEC = {"title": "T", "stages": [{"stage": "IN", "cells": [
    {"wire": "a", "component": "Ingest", "metric": "1k", "bar": "g", "status": "working"}]}]}
RED = (210, 35, 35)

def header(gif):
    im = Image.open(gif); im.seek(im.n_frames - 1)
    return im.convert("RGB").getpixel((1, 12))  # header bg, clear of counts/title/stamp

def main():
    td = tempfile.mkdtemp(prefix="fleet-gate-", dir=ROOT)
    try:
        # flowchart: corrupt state -> red, stale state -> red, bad spec -> red error GIF
        out = os.path.join(td, "fc.gif"); fc.render(copy.deepcopy(SPEC), out)
        open(out + ".state.json", "w").write("{corrupt")
        fc.render(copy.deepcopy(SPEC), out); assert header(out) == RED, header(out)
        st = {"_as_of": int(time.time()) - 7200, "_stack": 0}
        json.dump(st, open(out + ".state.json", "w"))
        fc.render(copy.deepcopy(SPEC), out); assert header(out) == RED, "stale flowchart green"
        bad = os.path.join(td, "bad.gif")
        try:
            fc.render({"stages": []}, bad); assert False
        except SystemExit:
            assert header(bad) == RED
        # seq replay rejected
        fc.render(copy.deepcopy(SPEC), out)
        if os.path.exists(out + ".state.json"): os.remove(out + ".state.json")
        fc.stack_update(copy.deepcopy(SPEC), out, "a", "done", seq=5)
        try:
            fc.stack_update(copy.deepcopy(SPEC), out, "a", "working", seq=3); assert False
        except SystemExit:
            pass
        # arch: empty/missing/future checkins never green (subprocess, fresh env)
        for name, rows in [("empty", ""), ("missing", None),
                           ("future", json.dumps({"agent": "a", "lane": "ingest",
                            "status": "done", "note": "x", "ts": int(time.time()) + 99999}) + "\n"),
                           ("garbage", "\xff\xfe not json\n")]:
            jl = os.path.join(td, name + ".jsonl"); gif = os.path.join(td, name + ".gif")
            if rows is not None: open(jl, "w", errors="replace").write(rows)
            env = {**os.environ, "FLEET_CHECKINS": jl}
            o = subprocess.run([sys.executable, os.path.join(ROOT, "arch_fleet.py"),
                                "render", "--out", gif], capture_output=True, text=True, env=env)
            assert o.returncode == 0, (name, o.stderr)
            assert header(gif) == RED, (name, header(gif))
        # registry fail-closed: unknown lane/code, no auto-assign, no file mutation
        before = open(os.environ["FLEET_LANES"]).read()
        for fn in (lambda: micro.encode(0, "done", "no-such-lane"),
                   lambda: micro.decode("0d:zz=1")):
            try: fn(); assert False
            except ValueError: pass
        assert open(os.environ["FLEET_LANES"]).read() == before
        # checkin: quotes survive, seq monotonic, collision lanes distinct, spool on lock
        work = os.path.join(td, "work"); os.makedirs(work)
        for f in ("checkin.sh", "update.sh", "main.rs", "micro.py", "codec.py",
                  "micro-dict.json", "theme.py", "flowchart.py", "arch_fleet.py"):
            shutil.copy(os.path.join(ROOT, f), work)
        shutil.copy(os.path.join(ROOT, "examples/micro-lanes.json"),
                    os.path.join(work, "micro-lanes.json"))
        def checkin(*args, env=None):
            return subprocess.run(["sh", "checkin.sh", *args], cwd=work,
                                  capture_output=True, text=True,
                                  env={**os.environ, **(env or {})})
        o = checkin("a/b", "c", "working", 'quote " and \\ slash')
        assert o.returncode == 0, o.stderr
        o = checkin("a", "b/c", "done", "distinct lane")
        assert o.returncode == 0, o.stderr
        rows = [json.loads(x) for x in open(os.path.join(work, "checkins.jsonl"))]
        assert rows[0]["note"] == 'quote " and \\ slash' and rows[0]["seq"] < rows[1]["seq"]
        assert "cells=2" in subprocess.run(
            ["sh", "update.sh"], cwd=work, capture_output=True, text=True).stdout
        # hold lock -> needs_human spools, exit 3, then drains on next checkin
        lock = subprocess.Popen(["flock", os.path.join(work, ".fleet-gif.lock"),
                                 "sleep", "3"])
        time.sleep(0.3)
        o = checkin("a", "b/c", "needs_human", "help", env={"FLEET_LOCK_TIMEOUT": "1"})
        assert o.returncode == 3 and os.path.exists(os.path.join(work, "checkins.spool.jsonl")), o.stderr
        lock.wait()
        o = checkin("a", "b/c", "working", "resumed")
        assert o.returncode == 0, o.stderr
        rows = [json.loads(x) for x in open(os.path.join(work, "checkins.jsonl"))]
        assert [r["status"] for r in rows][-2:] == ["needs_human", "working"]
        assert rows[-2]["seq"] < rows[-1]["seq"]
        # docs: claims demoted, threat/prior/platform present, no personal alias
        blob = ""
        for base, _, files in os.walk(ROOT):
            if "__pycache__" in base: continue
            for f in files:
                if f.endswith((".md", ".py", ".rs", ".sh")):
                    blob += open(os.path.join(base, f), errors="ignore").read()
        assert "needs_" + "cameron" not in blob
        assert blob.count("19.7") <= 2 and "lossy" in blob
        for needle in ("THREAT-MODEL", "Healthchecks", "OpenTelemetry",
                       "macOS/Windows", "pre-register", "spool"):
            assert needle in blob, needle
        print("test_gate PASS fail-visible/spool/quote/collision/seq/registry/docs")
    finally:
        shutil.rmtree(td, ignore_errors=True)

if __name__ == "__main__":
    main()
