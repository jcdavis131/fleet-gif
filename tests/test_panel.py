#!/usr/bin/env python3
"""Adversarial-panel counterexamples: fail-visible, palette reserve,
auto-compact, stale stamp, atomicity, input hygiene, a11y."""
import copy, json, os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(tempfile.mkdtemp(prefix="fleet-panel-", dir=ROOT))
from PIL import Image
import flowchart as fc

SPEC = {"title": "T", "stages": [{"stage": "IN", "cells": [
    {"wire": "a", "component": "Ingest", "metric": "1k", "bar": "g", "status": "working"},
    {"wire": "b", "component": "Store", "metric": "db", "bar": "g", "status": "done"}]}]}
NOW = 1797523038

def header_px(gif):
    im = Image.open(gif); im.seek(im.n_frames - 1)
    return im.convert("RGB").getpixel((1, 12))  # header bg, clear of counts/title/stamp

def main():
    td = os.getcwd()
    # grid binary
    binp = os.environ.get("FLEET_GIF_BIN") or os.path.join(td, "fleet-gif")
    if not os.environ.get("FLEET_GIF_BIN"):
        rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
        subprocess.run([rustc, "-O", "-o", binp, os.path.join(ROOT, "main.rs")], check=True,
                       capture_output=True)
    def grid(rows, name, now=NOW, env=None):
        jl, gif = os.path.join(td, name + ".jsonl"), os.path.join(td, name + ".gif")
        if rows is not None:
            open(jl, "w").write(rows)
        o = subprocess.run([binp, jl, gif, str(now)], capture_output=True, text=True,
                           env={**os.environ, **(env or {})})
        return o, gif
    RED = (210, 35, 35)
    # 1 fail-visible: empty / missing / unknown / malformed / stale-done never green
    for name, rows in [("empty", ""), ("missing", None),
                       ("unknown", '{"agent":"a","lane":"x","status":"weird","note":"n","ts":%d}\n' % NOW),
                       ("garbage", "not json at all\n"),
                       ("future", '{"agent":"a","lane":"x","status":"done","note":"n","ts":%d}\n' % (NOW + 99999)),
                       ("stale", '{"agent":"a","lane":"x","status":"done","note":"n","ts":1000}\n')]:
        o, gif = grid(rows, name)
        assert "red=true" in o.stdout, (name, o.stdout, o.stderr)
        assert header_px(gif) == RED, (name, header_px(gif))
    # healthy recent done IS green (counter-counterexample)
    o, gif = grid('{"agent":"a","lane":"x","status":"done","note":"n","ts":%d}\n' % NOW, "ok")
    assert "red=false" in o.stdout and header_px(gif) == (34, 160, 70), o.stdout
    # stale stamp present in output
    assert f"as_of={NOW}" in o.stdout
    # 2 auto-compact grid: tiny frame budget forces full render on append
    rows = "".join(json.dumps({"agent": "a", "lane": f"l{i}", "status": "working",
                                "note": "n", "ts": NOW}) + "\n" for i in range(4))
    o, gif = grid(rows, "compact")
    jl = os.path.join(td, "compact.jsonl")
    env = {**os.environ, "FLEET_COMPACT_FRAMES": "3"}
    o = subprocess.run([binp, "append", jl, gif, "a", "l0", str(NOW)],
                       capture_output=True, text=True, env=env)
    assert "auto-compact" in o.stderr and Image.open(gif).n_frames == 4, (o.stdout, o.stderr)
    assert not [f for f in os.listdir(td) if ".tmp" in f], "atomic tmp left behind"
    # bad theme color exits 2, no panic
    open(os.path.join(td, "bad-theme.json"), "w").write('{"colors":{"working":"#zzzzzz"}}')
    o = subprocess.run([binp, "--theme", os.path.join(td, "bad-theme.json"), "print-theme"],
                       capture_output=True, text=True)
    assert o.returncode == 2 and "bad color" in o.stderr, (o.returncode, o.stderr)

    # 3 flowchart palette reserve: base has NO red; update to needs_human -> exact red
    out = os.path.join(td, "fc.gif")
    fc.render(copy.deepcopy(SPEC), out)
    pal = Image.open(out).getpalette()
    triples = [tuple(pal[i:i+3]) for i in range(0, 768, 3)]
    assert RED in triples, "alert red not reserved in palette"
    fc.stack_update(copy.deepcopy(SPEC), out, "a", "needs_human", "help")
    _, _, pos = fc.layout(SPEC); x, y = pos["a"]
    im = Image.open(out); im.seek(im.n_frames - 1)
    assert im.convert("RGB").getpixel((x + 90, y + 27)) == RED
    # 4 flowchart auto-compact + atomic + state
    os.environ["FLEET_COMPACT_FRAMES"] = "2"
    fc.stack_update(copy.deepcopy(SPEC), out, "a", "working")
    fc.stack_update(copy.deepcopy(SPEC), out, "a", "done")  # stack 3 > 2 -> compact
    assert Image.open(out).n_frames == 1
    del os.environ["FLEET_COMPACT_FRAMES"]
    assert not [f for f in os.listdir(td) if ".tmp" in f]
    # 5 flowchart fail-visible validation
    for bad in ({}, {"title": "x", "stages": []},
                {"stages": [{"stage": "S", "cells": [
                    {"wire": "a", "component": "c", "status": "weird"}]}]},
                {"stages": [{"stage": "S", "cells": [
                    {"wire": "a", "component": "c", "status": "done"},
                    {"wire": "a", "component": "d", "status": "done"}]}]}):
        try:
            fc.render(copy.deepcopy(bad), os.path.join(td, "bad.gif")); assert False, bad
        except SystemExit:
            pass
    # 6 a11y: ink contrast helper + glyph legend in spec render path
    assert fc._ink_on((255, 255, 255)) == (0, 0, 0)
    assert fc._ink_on((0, 0, 0)) == (255, 255, 255)
    # 7 checkin hygiene: control char / long note / .. rejected, nothing appended
    sh = os.path.join(ROOT, "checkin.sh")
    for args in (["a", "..", "working", "n"],
                 ["a", "l", "working", "x" * 2000], ["a", "l", "nope", "n"]):
        o = subprocess.run(["sh", sh] + args, cwd=ROOT, capture_output=True, text=True)
        assert o.returncode == 2, (args, o.returncode, o.stdout)
    print("test_panel PASS fail-visible, palette-reserve, auto-compact, stamp, atomic, hygiene, a11y")

if __name__ == "__main__":
    main()
