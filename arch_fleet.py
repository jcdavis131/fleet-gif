#!/usr/bin/env python3
"""Architecture x fleet GIF: pipeline board renderer (example map).

One cell per architecture component, arranged in pipeline order
(stages come from the map file; example: SOURCE -> ... -> FLEET).
Cell color = component HEALTH, not lane completion: a finished lane whose
gate failed renders magenta. Cell text = component / metric / bar / wire code.

Status is live from checkins.jsonl (latest per lane wins) unless the map
carries health_override (gate failure) or the lane has never checked in
(doc-sourced cell, metric from the doc named in the map file).

Usage:
  python3 arch_fleet.py render [--out fleet.gif]   # render board (default fleet.gif + arch-fleet.gif)
  python3 arch_fleet.py update "ov fail 79 ca"     # micro-wire update: append check-in, re-render
  python3 arch_fleet.py update "te working 500" --dry-run
  python3 arch_fleet.py legend                     # text legend / rollup

Micro wire (v2, codec.py grammar): <wire> <status> [metric] [next-wire]
  status: working|done|blocked|fail|?   (fail -> failed, ? -> needs_human)
Example: ov fail 79 ca   = spec-v3 gate failed at 79, next is cascade.
"""
import fcntl, json, os, re, sys, time
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    MAP = json.load(open(os.environ.get("FLEET_ARCH_MAP",
                         os.path.join(HERE, "examples", "arch-map.json"))))
    _wires = [c["wire"] for st in MAP["stages"] for c in st["cells"]]
    _lanes = [c["lane"] for st in MAP["stages"] for c in st["cells"]]
    assert MAP["stages"] and len(_wires) == len(set(_wires)), "duplicate/empty wires"
    assert len(_lanes) == len(set(_lanes)), "duplicate lanes (collision)"
    for st in MAP["stages"]:
        assert st["stage"] and st["cells"]
        for c in st["cells"]:
            assert c["component"] and c["metric"] is not None and c["bar"] is not None
            assert c["status"] in ("working","done","blocked","needs_human","failed","stalled"), c
    MAP_ERROR = 0
except Exception as e:
    MAP_ERROR = 1
    MAP = {"title": "ERROR - BAD MAP", "stages": [{"stage": "ERROR", "cells": [
        {"wire": "err", "lane": "error", "component": "FAIL-VISIBLE",
         "metric": str(e)[:24], "bar": "fix arch map", "status": "failed"}]}]}
CHECKINS = os.environ.get("FLEET_CHECKINS", os.path.join(HERE, "checkins.jsonl"))

import theme as _theme
THEME = _theme.load(); COLORS = _theme.colors(THEME)
BG, INK, MUTED = COLORS["bg"], COLORS["ink"], COLORS["muted"]
_l = THEME["layout"]
CELL_W, CELL_H, GAP, LABEL_W = _l["cell_w"], _l["cell_h"] + 4, _l["gap"], _l["label_w"]
HEADER_H = _l["header_h"] + 2 if THEME["header"].get("show", True) else 4
WIRE_STATUS = {"working": "working", "done": "done", "blocked": "blocked",
               "fail": "failed", "failed": "failed", "?": "needs_human",
               "needs_human": "needs_human"}


def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for base in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
                 "/Library/Fonts", "C:/Windows/Fonts"):
        path = os.path.join(base, name)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


ERRORS = 0
STALE = 0
def latest_checkins(now=None):
    global ERRORS, STALE; ERRORS = MAP_ERROR; STALE = 0
    now = int(time.time()) if now is None else now
    latest = {}
    if not os.path.exists(CHECKINS):
        ERRORS += 1; return latest
    try:
        lines = open(CHECKINS, encoding="utf-8").readlines()
    except Exception:
        ERRORS += 1; return latest
    seen = 0
    for line in lines:
        line = line.strip()
        if not line: continue
        seen += 1
        try:
            r = json.loads(line)
            assert isinstance(r, dict) and r["lane"] and r["agent"]
            assert r["status"] in ("working","done","blocked","needs_human","failed")
            assert int(r["ts"]) > 0 and int(r["ts"]) <= now + 300, "future ts"
            r.setdefault("seq", 0); assert int(r["seq"]) >= 0
        except Exception:
            ERRORS += 1; continue
        old = latest.get(r["lane"])
        if old is None or (int(r["seq"]), int(r["ts"])) >= (int(old.get("seq",0)), int(old["ts"])) \
           and not (int(r["seq"]) == 0 and int(old.get("seq",0)) > 0):
            if old is None or int(r["seq"]) > int(old.get("seq",0)) or \
               (int(r["seq"]) == int(old.get("seq",0)) and int(r["ts"]) >= int(old["ts"])):
                latest[r["lane"]] = r
    if seen == 0 or not latest:
        ERRORS += 1  # empty SSOT never renders doc statuses green
    elif now - max(int(r["ts"]) for r in latest.values()) > 3600:
        STALE = 1; ERRORS += 1
    return latest


def resolved_cells():
    """Map cells with live status applied. Returns (stages, counts)."""
    latest, counts = latest_checkins(), {}
    stages = []
    for st in MAP["stages"]:
        cells = []
        for c in st["cells"]:
            c = dict(c)
            live = latest.get(c["lane"])
            if live and not c.get("health_override"):
                c["status"] = live["status"]
                c["live"] = True
            elif not live:
                c["doc_only"] = True  # map status is not live truth
            counts[c["status"]] = counts.get(c["status"], 0) + 1
            cells.append(c)
        stages.append((st["stage"], cells))
    return stages, counts


def render(out_paths):
    stages, counts = resolved_cells()
    cols = max(len(c) for _, c in stages)
    width = LABEL_W + cols * (CELL_W + GAP) + GAP
    height = HEADER_H + len(stages) * (CELL_H + GAP) + GAP + 22
    header = (COLORS["header_alert"] if ERRORS or not counts or counts.get("needs_human") or counts.get("failed")
              else COLORS["header_warn"] if counts.get("blocked") or counts.get("stalled")
              or any(c.get("doc_only") for _, cs in stages for c in cs) else COLORS["header_ok"])
    frames = []
    for frame in range(2):
        img = Image.new("RGB", (width, height), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, width, HEADER_H - 4], fill=header)
        _labs = (("needs_human","!NEEDS"),("failed","FAILED"),("blocked","BLOCKED"),
                 ("working","WORKING"),("done","DONE")) if width >= 720 else \
                (("needs_human","!"),("failed","F"),("blocked","B"),("working","W"),("done","D"))
        rollup = "  ".join(f"{lab}{counts.get(s,0)}" if len(lab)==1 else f"{lab} {counts.get(s,0)}"
                           for s, lab in _labs)
        d.text((10, 8), MAP.get("title", "PIPELINE BOARD"),
               font=font(17, True), fill=(255, 255, 255))
        d.text((width - 10 - d.textlength(rollup, font=font(13, True)), 10), rollup, font=font(13, True), fill=(255,255,255))
        d.text((10, HEADER_H - 16), time.strftime("as of %H:%MZ", time.gmtime())
               + (f" ERRORS={ERRORS}" if ERRORS else ""), font=font(9), fill=(255,255,255))
        y = HEADER_H
        for stage, cells in stages:
            d.text((8, y + CELL_H // 2 - 8), stage, font=font(13, True), fill=MUTED)
            for i, c in enumerate(cells):
                x = LABEL_W + i * (CELL_W + GAP)
                col = COLORS.get(c["status"], COLORS["failed"])
                if c["status"] == "working":  # pulse
                    f = 0.82 + 0.18 * (frame % 2)
                    col = tuple(int(v * f) for v in col)
                if c["status"] == "needs_human" and frame % 2:  # flash
                    col = (245, 245, 245)
                d.rounded_rectangle([x, y, x + CELL_W, y + CELL_H], 7, fill=col)
                _ink0 = (0,0,0) if sum(col) > 380 else (255,255,255)
                if c["status"] == "needs_human":  # double frame + !! = waiting on YOU
                    d.rounded_rectangle([x+1,y+1,x+CELL_W-1,y+CELL_H-1],7,outline=_ink0,width=3)
                    d.rounded_rectangle([x+5,y+5,x+CELL_W-5,y+CELL_H-5],5,outline=_ink0,width=1)
                    d.text((x+CELL_W-24,y+3),"!!",font=font(14,True),fill=_ink0)
                elif c["status"] == "blocked":  # pause bars = waiting on someone else
                    for bx in (x+CELL_W-22, x+CELL_W-14):
                        d.rectangle([bx,y+5,bx+4,y+19],fill=_ink0)
                elif c["status"] == "failed":
                    d.line([x+CELL_W-22,y+5,x+CELL_W-8,y+19],fill=_ink0,width=3)
                    d.line([x+CELL_W-8,y+5,x+CELL_W-22,y+19],fill=_ink0,width=3)
                _f = lambda v: (v/255/12.92 if v/255 <= 0.03928 else ((v/255+0.055)/1.055)**2.4)
                _L = 0.2126*_f(col[0]) + 0.7152*_f(col[1]) + 0.0722*_f(col[2])
                ink = (0,0,0) if (_L+0.05)/0.05 >= 1.05/(_L+0.05) else (255,255,255)
                d.text((x + 8, y + 4), c["component"], font=font(13, True), fill=ink)
                d.text((x + 8, y + 22), c["metric"], font=font(13, True), fill=ink)
                d.text((x + 8, y + 40), c["bar"], font=font(10), fill=ink)
                wire = f"{THEME['glyphs'].get(c['status'],'?')} {c['wire']} {c['status'][:4]}"
                d.text((x + CELL_W - 8 - d.textlength(wire, font=font(10)), y + 40),
                       wire, font=font(10, True), fill=ink)
            y += CELL_H + GAP
        d.text((10, y + 2), " ".join(f"{g}={k}" for k, g in THEME["glyphs"].items()) + "  cell=health/metric",
               font=font(11), fill=MUTED)
        # reserve status colors (incl. alert red) in palette: never quantized away
        pal_cols = []
        for k in ("bg","ink","muted","arrow","border","working","done","blocked","failed","needs_human","stalled","pulse",
                  "header_ok","header_warn","header_alert"):
            if COLORS[k] not in pal_cols: pal_cols.append(COLORS[k])
        pal = (pal_cols + [(i,i,i) for i in range(0,256,2)])[:256]
        pal += [(0,0,0)] * (256 - len(pal))
        pimg = Image.new("P", (1,1)); pimg.putpalette([v for c in pal for v in c])
        frames.append(img.quantize(palette=pimg, dither=Image.NONE))
    for out in out_paths:  # atomic: tmp + rename
        tmp = f"{out}.tmp{os.getpid()}.gif"
        frames[0].save(tmp, save_all=True, append_images=frames[1:],
                       duration=600, loop=0, optimize=False)
        os.replace(tmp, out)
    return width, height, counts


def legend():
    stages, counts = resolved_cells()
    for stage, cells in stages:
        for c in cells:
            src = "live" if c.get("live") else c.get("source", "map")
            print(f"{stage:8} {c['wire']} {c['component']:20} {c['status']:14} "
                  f"{c['metric']:16} bar:{c['bar']:24} lane:{c['lane']} [{src}]")
    print("rollup", counts)


def update(msg, dry=False):
    parts = msg.strip().split()
    if len(parts) < 2 or len(parts) > 8 or parts[1] not in WIRE_STATUS:
        raise SystemExit(f"bad wire update {msg!r}: <wire> <working|done|blocked|fail|?> [metric] [next]")
    by_wire = {c["wire"]: c for st in MAP["stages"] for c in st["cells"]}
    cell = by_wire.get(parts[0])
    if not cell:
        raise SystemExit(f"unknown wire code {parts[0]!r}; known: {' '.join(sorted(by_wire))}")
    status = WIRE_STATUS[parts[1]]
    note = " ".join(parts[2:]) or "arch-fleet wire update"
    row = {"agent": os.environ.get("FLEET_AGENT", "agent"), "lane": cell["lane"], "status": status,
           "note": f"wire {msg} | {note}", "ts": int(time.time())}
    print(json.dumps(row))
    if dry:
        print("dry-run: not appended, not rendered")
        return
    lock_fh = open(CHECKINS + ".lock", "a+")
    deadline = time.time() + float(os.environ.get("FLEET_LOCK_TIMEOUT", "10"))
    while True:
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB); break
        except BlockingIOError:
            if time.time() > deadline:
                with open(CHECKINS + ".spool.jsonl", "a") as fh:
                    fh.write(json.dumps({**row, "spooled": True}) + "\n")
                    fh.flush(); os.fsync(fh.fileno())
                raise SystemExit("lock timeout: update spooled, not dropped")
            time.sleep(0.05)
    try:
        seq = 0
        if os.path.exists(CHECKINS):
            for line in open(CHECKINS, errors="replace"):
                try: seq = max(seq, int(json.loads(line).get("seq", 0)))
                except Exception: pass
        row["seq"] = seq + 1
        with open(CHECKINS, "a") as fh:
            fh.write(json.dumps(row) + "\n"); fh.flush(); os.fsync(fh.fileno())
        w, h, counts = render([os.path.join(HERE, "fleet.gif"),
                               os.path.join(HERE, "arch-fleet.gif")])
    finally:
        lock_fh.close()
    print(f"rendered {w}x{h} counts={counts}")


if __name__ == "__main__":
    if "--theme" in sys.argv:
        _i = sys.argv.index("--theme")
        THEME = _theme.load(sys.argv[_i + 1]); COLORS = _theme.colors(THEME)
        BG, INK, MUTED = COLORS["bg"], COLORS["ink"], COLORS["muted"]
        del sys.argv[_i:_i + 2]
    cmd = sys.argv[1] if len(sys.argv) > 1 else "render"
    if cmd == "render":
        outs = [os.path.join(HERE, "fleet.gif"), os.path.join(HERE, "arch-fleet.gif")]
        if "--out" in sys.argv:
            outs = [sys.argv[sys.argv.index("--out") + 1]]
        w, h, counts = render(outs)
        sizes = {os.path.basename(o): os.path.getsize(o) for o in outs}
        print(f"pipeline board {w}x{h} frames=2 counts={counts} bytes={sizes}")
    elif cmd == "legend":
        legend()
    elif cmd == "update":
        update(sys.argv[2], dry="--dry-run" in sys.argv)
    else:
        raise SystemExit(__doc__)
