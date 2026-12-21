#!/usr/bin/env python3
"""Hermetic GIF test: synthetic check-ins, scratch dir, no real state.
Default render is human-first (400px plain-word rows, done collapsed);
the old cryptic grid is asserted only under FLEET_MICRO=1 at the end.
Builds main.rs with rustc if FLEET_GIF_BIN unset. Requires Pillow."""
import json, os, shutil, subprocess, tempfile
os.environ["FLEET_VERBOSE"]="1"  # legend assertions
os.environ.pop("FLEET_MICRO", None)  # default = human-first
os.environ.pop("FLEET_GIF_MICRO", None)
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
    # human default: 9 named rows + done collapsed to one = 10 rows, 400px
    assert "cells=12 display=10 400x374 frames=4" in out, out
    assert "triage=!2 F2 B2 W3 D3 S0" in out, out  # header counts, triage order
    # urgency sort: needs first, done last, regardless of input order
    lines=[l for l in out.splitlines() if l.startswith("demo/")]
    assert lines[0].split()[1]=="needs_human" and lines[-1].split()[1]=="working", lines
    assert "fleet/done done" in out and "x3" in out, out  # done collapsed last
    # first frame alone = whole story: red 72px header band + first
    # (needs-human) row directly under it, full width
    with Image.open(gif) as _im:
        _im.seek(0); _rgb=_im.convert("RGB")
        assert _im.size==(400,374), _im.size
    assert _rgb.getpixel((1,12))==(210,35,35)
    assert _rgb.getpixel((399,71))==(210,35,35)  # header band is 72 tall
    assert _rgb.getpixel((388,82))==(210,35,35), _rgb.getpixel((388,82))  # needs row fill
    base = os.path.getsize(gif)

    def checkin(lane, status, ts):
        open(jl, "a").write(json.dumps(
            {"agent": "demo", "lane": lane, "status": status,
             "note": "synthetic update", "ts": ts}) + "\n")
        o = subprocess.run([binp, "append", jl, gif, "demo", lane, str(ts)],
                           check=True, capture_output=True, text=True).stdout
        return int(o.split("bytes_added=")[1].split()[0])

    # same-triage update stays a partial append (order unchanged):
    # header band (400x72) + one row (400x20) -- larger than a micro
    # append by design, still bounded and far under a full re-render
    delta = checkin("lane-1", "working", 1797523100)
    assert 650 < delta < 2500, delta
    # same-triage micro-append: frame 0 triage (red, counts) still current
    with Image.open(gif) as _im:
        _im.seek(0)
        assert _im.convert("RGB").getpixel((1,12))==(210,35,35)
    with Image.open(gif) as im:
        assert im.n_frames == 6, im.n_frames  # 4 full + header+cell
        for i in range(4, 6):
            im.seek(i)
            assert im.disposal_method == 1, (i, im.disposal_method)
            x0, y0, x1, y1 = im.tile[0][1]
            assert x1 - x0 <= 400 and y1 - y0 <= 72, im.tile[0][1]  # header/row
    # urgency move (needs_human -> done) re-sorts: compaction, never wrong-cell paint
    open(jl, "a").write(json.dumps(
        {"agent": "demo", "lane": "lane-4", "status": "done",
         "note": "resolved", "ts": 1797523160}) + "\n")
    o = subprocess.run([binp, "append", jl, gif, "demo", "lane-4", "1797523160"],
                       check=True, capture_output=True, text=True)
    assert "triage=!1" in o.stdout, o.stdout
    with Image.open(gif) as im:
        assert im.n_frames == 4, im.n_frames  # compacted
        im.seek(0); rgb = im.convert("RGB")
    assert rgb.getpixel((388, 82)) == (210, 35, 35)  # remaining needs still first row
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
    # --- K1 counterexample: frame 0 must be CURRENT triage in the normal
    # append path. Single lane, identity/order never moves, so only the
    # triage signature can catch green->amber->red. Triage change must
    # compact (frames back to 4, frame 0 recolored); same-triage append
    # stays micro with frame 0 still accurate.
    T=1797523038
    def head0(g):
        with Image.open(g) as im:
            im.seek(0)
            return im.n_frames, im.convert("RGB").getpixel((1,12))
    def app(lane,status,ts):
        open(sjl,"a").write(json.dumps(
            {"agent":"demo","lane":lane,"status":status,
             "note":"synthetic","ts":ts})+"\n")
        return subprocess.run([binp,"append",sjl,sgif,"demo",lane,str(ts)],
                              check=True,capture_output=True,text=True)
    open(sjl,"w").write(json.dumps(
        {"agent":"demo","lane":"a","status":"working","note":"x","ts":T})+"\n")
    subprocess.run([binp,sjl,sgif,str(T)],check=True,capture_output=True)
    assert head0(sgif)==(4,(34,160,70)), head0(sgif)          # green
    o=app("a","blocked",T+60)                                  # green->amber
    assert o.stdout.startswith("cells="), o.stdout             # compaction
    assert head0(sgif)==(4,(240,210,40)), head0(sgif)
    o=app("a","needs_human",T+120)                             # amber->red
    assert o.stdout.startswith("cells=") and "triage=!1" in o.stdout, o.stdout
    assert head0(sgif)==(4,(210,35,35)), head0(sgif)
    o=app("a","needs_human",T+180)                             # same triage
    assert o.stdout.startswith("append "), o.stdout            # micro-stack
    assert head0(sgif)==(6,(210,35,35)), head0(sgif)           # frame0 current
    o=app("a","done",T+240)                                    # red->green
    assert o.stdout.startswith("cells="), o.stdout
    assert head0(sgif)==(4,(34,160,70)), head0(sgif)
    # stale crossing, identity order unchanged (working before done):
    # appending the done lane 1000s later makes the other lane stale S1;
    # frame 0 must turn amber via compaction, not stay green.
    open(sjl,"w").write("\n".join(json.dumps(r) for r in [
        {"agent":"demo","lane":"a","status":"working","note":"x","ts":T},
        {"agent":"demo","lane":"b","status":"done","note":"x","ts":T}])+"\n")
    subprocess.run([binp,sjl,sgif,str(T)],check=True,capture_output=True)
    assert head0(sgif)==(4,(34,160,70)), head0(sgif)
    o=app("b","done",T+1000)
    assert o.stdout.startswith("cells=") and "S1" in o.stdout, o.stdout
    assert head0(sgif)==(4,(240,210,40)), head0(sgif)

    # --- K9: duplicate-key rows render red, never first-wins green ------
    for raw in (
        '{"agent":"demo","lane":"a","status":"done","status":"needs_human",'
        '"note":"x","ts":%d}' % T,
        r'{"agent":"demo","lane":"a","status":"done","stat\u0075s":"needs_human",'
        '"note":"x","ts":%d}' % T,
        '{"meta":{"status":"done"},"agent":"demo","lane":"a",'
        '"status":"needs_human","note":"x","ts":%d}' % T):
        open(sjl,"w").write(raw+"\n")
        o=subprocess.run([binp,sjl,sgif,str(T)],check=True,
                         capture_output=True,text=True).stdout
        assert "errors=1" in o and "red=true" in o, o
        assert "error/row1 failed" in o, o
        assert head0(sgif)[1]==(210,35,35), head0(sgif)
    # a note merely quoting JSON (escaped quotes) is NOT a duplicate key
    open(sjl,"w").write(json.dumps(
        {"agent":"demo","lane":"a","status":"working",
         "note":'x", "status": "done',"ts":T})+"\n")
    o=subprocess.run([binp,sjl,sgif,str(T)],check=True,
                     capture_output=True,text=True).stdout
    assert "errors=0" in o and "red=false" in o, o
    assert head0(sgif)[1]==(34,160,70), head0(sgif)

    # --- micro opt-in: old cryptic grid exactly, only via env ---------
    mjl, mgif = os.path.join(d, "m.jsonl"), os.path.join(d, "m.gif")
    mrows = [{"agent": "demo", "lane": f"lane-{i+1}",
              "status": ["working", "done", "blocked", "needs_human",
                         "failed"][i % 5],
              "note": "synthetic", "ts": 1797523000} for i in range(12)]
    open(mjl, "w").write(
        "\n".join(json.dumps(r) for r in mrows) + "\n")
    menv = {**os.environ, "FLEET_MICRO": "1"}
    o = subprocess.run([binp, mjl, mgif, "1797523038"], check=True,
                       capture_output=True, text=True, env=menv).stdout
    assert "cells=12 display=12 170x94 frames=4" in o, o  # no done collapse
    with Image.open(mgif) as im:
        assert im.size == (170, 94), im.size
    open(mjl, "a").write(json.dumps(
        {"agent": "demo", "lane": "lane-1", "status": "working",
         "note": "synthetic update", "ts": 1797523100}) + "\n")
    o = subprocess.run([binp, "append", mjl, mgif, "demo", "lane-1",
                        "1797523100"], check=True, capture_output=True,
                       text=True, env=menv).stdout
    mdelta = int(o.split("bytes_added=")[1].split()[0])
    assert 0 < mdelta < 400, mdelta  # micro append stays tiny

    print(f"test_grid PASS human full {base}B append +{delta}B; "
          f"micro opt-in 170x94 append +{mdelta}B; triage sort/counts/first-frame; "
          "disposal=1 partials; stall; needs_human; K1 frame0-current; K9 dup-key red")
finally:
    shutil.rmtree(d, ignore_errors=True)
