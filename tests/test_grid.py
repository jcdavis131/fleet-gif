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
    assert "cells=12 138x90 frames=4" in out, out
    base = os.path.getsize(gif)

    def checkin(lane, status, ts):
        open(jl, "a").write(json.dumps(
            {"agent": "demo", "lane": lane, "status": status,
             "note": "synthetic update", "ts": ts}) + "\n")
        o = subprocess.run([binp, "append", jl, gif, "demo", lane, str(ts)],
                           check=True, capture_output=True, text=True).stdout
        return int(o.split("bytes_added=")[1].split()[0])

    deltas = [checkin("lane-4", "done", 1797523100),   # was needs_human (red)
              checkin("lane-5", "done", 1797523160)]   # was failed (magenta)
    assert all(0 < x < 300 for x in deltas), deltas  # micro vs full rewrite
    im = Image.open(gif)
    assert im.n_frames == 8, im.n_frames  # 4 full + 2x(header+cell)
    for i in range(4, 8):
        im.seek(i)
        assert im.disposal_method == 1, (i, im.disposal_method)
        x0, y0, x1, y1 = im.tile[0][1]
        assert x1 - x0 <= 138 and y1 - y0 <= 24, im.tile[0][1]
    im.seek(7); rgb = im.convert("RGB")
    # lane-4 cell (col3,row0: x=104..136,y=12..36) now done-blue; other red lanes remain
    assert rgb.getpixel((120, 24)) == (45, 95, 180), rgb.getpixel((120, 24))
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
    print(f"test_grid PASS full {base}B; append deltas {deltas}B; "
          "disposal=1 partials; stall; needs_human")
finally:
    shutil.rmtree(d, ignore_errors=True)
