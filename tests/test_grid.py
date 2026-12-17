#!/usr/bin/env python3
"""Hermetic grid GIF test: synthetic check-ins, scratch dir, no real state.
Builds main.rs with rustc if FLEET_GIF_BIN unset. Requires Pillow."""
import json, os, shutil, subprocess, tempfile
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = tempfile.mkdtemp(prefix="fleet-gif-test-", dir=ROOT)
try:
    binp = os.environ.get("FLEET_GIF_BIN") or os.path.join(d, "fleet-gif")
    if not os.environ.get("FLEET_GIF_BIN"):
        rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
        subprocess.run([rustc, "-O", "-o", binp, os.path.join(ROOT, "main.rs")],
                       check=True)
    gif, jl = os.path.join(d, "fleet.gif"), os.path.join(d, "checkins.jsonl")
    rows = [{"agent": "demo", "lane": f"lane-{i+1}",
             "status": ["working", "done", "blocked", "needs_human", "failed"][i % 5],
             "note": "synthetic", "ts": 1797523000} for i in range(12)]
    open(jl, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
    out = subprocess.run([binp, jl, gif, "1797523038"], check=True,
                         capture_output=True, text=True).stdout
    assert "cells=12 display=12 170x94 frames=4" in out, out
    assert "triage=!2 F2 B2 W3 D3 S0" in out, out  # header counts, triage order
    # urgency sort: needs first, done last, regardless of input order
    lines=[l for l in out.splitlines() if l.startswith("demo/")]
    assert lines[0].split()[1]=="needs_human" and lines[-1].split()[1]=="done", lines
    # first frame alone = whole story: red header + exception cell top-left
    _im=Image.open(gif); _im.seek(0); _rgb=_im.convert("RGB")
    assert _rgb.getpixel((1,12))==(210,35,35)
    assert _rgb.getpixel((22,28))==(210,35,35), _rgb.getpixel((22,28))  # needs cell fill
    base = os.path.getsize(gif)

    def checkin(lane, status, ts):
        open(jl, "a").write(json.dumps(
            {"agent": "demo", "lane": lane, "status": status,
             "note": "synthetic update", "ts": ts}) + "\n")
        o = subprocess.run([binp, "append", jl, gif, "demo", lane, str(ts)],
                           check=True, capture_output=True, text=True).stdout
        return int(o.split("bytes_added=")[1].split()[0])

    # same-band update stays micro-append (order unchanged)
    delta = checkin("lane-1", "working", 1797523100)
    assert 0 < delta < 400, delta
    im = Image.open(gif)
    assert im.n_frames == 6, im.n_frames  # 4 full + header+cell
    for i in range(4, 6):
        im.seek(i)
        assert im.disposal_method == 1, (i, im.disposal_method)
        x0, y0, x1, y1 = im.tile[0][1]
        assert x1 - x0 <= 170 and y1 - y0 <= 24, im.tile[0][1]
    # urgency move (needs_human -> done) re-sorts: compaction, never wrong-cell paint
    open(jl, "a").write(json.dumps(
        {"agent": "demo", "lane": "lane-4", "status": "done",
         "note": "resolved", "ts": 1797523160}) + "\n")
    o = subprocess.run([binp, "append", jl, gif, "demo", "lane-4", "1797523160"],
                       check=True, capture_output=True, text=True)
    assert "triage=!1" in o.stdout, o.stdout
    im = Image.open(gif); assert im.n_frames == 4, im.n_frames  # compacted
    im.seek(0); rgb = im.convert("RGB")
    assert rgb.getpixel((22, 34)) == (210, 35, 35)  # remaining needs still top-left
    # stall: working silent >900s amber header, >3600s magenta S cell
    sjl, sgif = os.path.join(d, "s.jsonl"), os.path.join(d, "s.gif")
    open(sjl, "w").write(json.dumps(
        {"agent": "demo", "lane": "a", "status": "working",
         "note": "x", "ts": 1000}) + "\n")
    for now, amber in ((1900, "amber=false"), (1901, "amber=true")):
        o = subprocess.run([binp, sjl, sgif, str(now)], check=True,
                           capture_output=True, text=True).stdout
        assert amber in o, (now, o)
    # needs_human renders red
    open(sjl, "a").write(json.dumps(
        {"agent": "demo", "lane": "b", "status": "needs_human",
         "note": "help", "ts": 1000}) + "\n")
    o = subprocess.run([binp, sjl, sgif, "1000"], check=True,
                       capture_output=True, text=True).stdout
    assert "red=true" in o, o
    # scale: 40 lanes -> done collapses to one summary, exceptions stay individual
    rows = ([{"agent":"a","lane":f"done-{i}","status":"done","note":"x","ts":1797523000} for i in range(30)]
        + [{"agent":"a","lane":f"work-{i}","status":"working","note":"x","ts":1797523000} for i in range(5)]
        + [{"agent":"a","lane":f"block-{i}","status":"blocked","note":"x","ts":1797523000} for i in range(3)]
        + [{"agent":"a","lane":f"need-{i}","status":"needs_human","note":"x","ts":1797523000} for i in range(2)])
    open(sjl,"w").write("\n".join(json.dumps(r) for r in rows)+"\n")
    o = subprocess.run([binp, sjl, sgif, "1797523038"], check=True,
                       capture_output=True, text=True).stdout
    assert "cells=40 display=11" in o and "triage=!2 F0 B3 W5 D30" in o, o
    assert "fleet/done done" in o and "x30" in o, o
    print(f"test_grid PASS full {base}B; append delta {delta}B; triage sort/counts/first-frame; "
          "disposal=1 partials; stall; needs_human")
finally:
    shutil.rmtree(d, ignore_errors=True)
