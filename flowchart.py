#!/usr/bin/env python3
"""Architecture flowchart baseline + stacked micro-updates (generalizable).

Anybody's architecture -> flowchart base frame -> stacked GIF updates.
Input spec (JSON):
  {"title": str,
   "stages": [{"stage": str, "cells": [{"wire","component","metric","bar","status"}]}],
   "sessions": [{"wire","component","metric","bar","status"}]}   # main + side chats
Status: working|done|blocked|failed|needs_human. Color = health.

Base frame = full flowchart (stages top->bottom, arrows, session strip last).
Update = micro wire "<wire> <status> [metric...]" stacked as 2 partial GIF
frames (header strip + changed cell, disposal=keep) appended before the GIF
trailer. No full redraw. `render` compacts the stack back to a clean base.

Usage:
  flowchart.py render <spec.json> <out.gif>
  flowchart.py update <spec.json> <out.gif> "te done 2100"
  flowchart.py demo            # examples/flowchart.spec.json -> flowchart.gif + 3 stacked updates
State sidecar: <out.gif>.state.json (latest status/metric per wire).
"""
import fcntl, json, os, re, struct, sys, time
from PIL import Image, ImageDraw, ImageFont
import theme as _theme

HERE = os.path.dirname(os.path.abspath(__file__))
THEME = _theme.load()  # bad theme fails loudly, never silently recolors
def apply_theme(spec=None):
    global THEME, COLORS, BG, INK, MUTED, ARROW, CELL_W, CELL_H, GAP, LABEL_W, HEADER_H
    THEME = _theme.load(spec); COLORS = _theme.colors(THEME)
    BG, INK, MUTED, ARROW = COLORS["bg"], COLORS["ink"], COLORS["muted"], COLORS["arrow"]
    lay = THEME["layout"]
    CELL_W, CELL_H, GAP = lay["cell_w"], lay["cell_h"], lay["gap"]
    LABEL_W = lay["label_w"]; HEADER_H = lay["header_h"] if THEME["header"].get("show", True) else 4
    return THEME
apply_theme()

def _atomic_write(path, data):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "wb") as fh: fh.write(data); fh.flush(); os.fsync(fh.fileno())
    os.replace(tmp, path)

def _lock(path, timeout=10):
    fh = open(path + ".lock", "a+")
    deadline = time.time() + timeout
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB); return fh
        except BlockingIOError:
            if time.time() > deadline:
                fh.close(); raise TimeoutError(f"lock timeout: {path}.lock")
            time.sleep(0.05)

def _ink_on(col):
    # a11y: black/white text by relative luminance, never theme ink on status fill
    def lum(c):
        f = lambda v: (v/255/12.92 if v/255 <= 0.03928 else ((v/255+0.055)/1.055)**2.4)
        return 0.2126*f(c[0]) + 0.7152*f(c[1]) + 0.0722*f(c[2])
    L = lum(col)
    return (0,0,0) if (L+0.05)/0.05 >= 1.05/(L+0.05) else (255,255,255)

def reserved_palette():
    # Reserve every theme/status color (incl. alert red) at fixed indices so a
    # later needs_human update can never quantize red away. Rest = gray ramp.
    # fixed order, NO dedup: indices must match base GIF palette exactly
    cols = [COLORS[k] for k in ("bg","ink","muted","arrow","border","working","done","blocked",
              "failed","needs_human","stalled","pulse","header_ok","header_warn","header_alert")]
    cols += [(255,255,255),(0,0,0)]
    ramp = [(i,i,i) for i in range(0,256,2)]
    pal = (cols + ramp)[:256]
    pal += [(0,0,0)] * (256 - len(pal))
    img = Image.new("P", (1,1)); img.putpalette([v for c in pal for v in c])
    return img

def validate_spec(spec):
    if not isinstance(spec, dict) or not spec.get("stages"):
        raise SystemExit("error: spec has no stages (empty board never renders green)")
    seen = set()
    if not isinstance(spec["stages"], list): raise SystemExit("error: stages not a list")
    for st in spec["stages"]:
        if not isinstance(st, dict) or not st.get("stage") or not isinstance(st.get("cells"), list):
            raise SystemExit(f"error: bad stage {st!r}")
    for _, cells in rows_of(spec):
        if not cells: raise SystemExit("error: stage with no cells")
        for c in cells:
            for k in ("wire","component","status"):
                if not c.get(k): raise SystemExit(f"error: cell missing {k}: {c!r}")
            if not isinstance(c, dict): raise SystemExit(f"error: bad cell {c!r}")
            if not isinstance(c["wire"], str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,64}", c["wire"]):
                raise SystemExit(f"error: bad wire {c['wire']!r}")
            if c["wire"] in seen: raise SystemExit(f"error: duplicate wire {c['wire']!r}")
            seen.add(c["wire"])
            if c["status"] not in STATUSES:
                raise SystemExit(f"error: unknown status {c['status']!r} (fail-visible, not green)")
    return spec
STATUSES = {"working", "done", "blocked", "failed", "needs_human"}
WIRE_STATUS = {"working": "working", "done": "done", "blocked": "blocked",
               "fail": "failed", "failed": "failed", "?": "needs_human",
               "needs_human": "needs_human"}


def font(size, bold=False):
    n = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for base in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
                 "/Library/Fonts", "C:/Windows/Fonts"):
        path = os.path.join(base, n)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()  # portable fallback; layout tuned for DejaVu


def rows_of(spec):
    rows = [(s["stage"], s["cells"]) for s in spec["stages"]]
    if spec.get("sessions"):
        rows.append(("SESSIONS", spec["sessions"]))
    return rows


def layout(spec):
    rows = rows_of(spec)
    cols = max(len(c) for _, c in rows)
    w = LABEL_W + cols * (CELL_W + GAP) + GAP
    h = HEADER_H + len(rows) * (CELL_H + GAP) + GAP + 20
    pos = {}
    for r, (_, cells) in enumerate(rows):
        for i, c in enumerate(cells):
            pos[c["wire"]] = (LABEL_W + i * (CELL_W + GAP), HEADER_H + r * (CELL_H + GAP))
    return w, h, pos


def apply_state(spec, state):
    for _, cells in rows_of(spec):
        for c in cells:
            if c["wire"] in state:
                c.update(state[c["wire"]])
    return spec


def draw_cell(d, x, y, c):
    col = COLORS.get(c["status"], COLORS["failed"])
    ink = _ink_on(col)
    d.rounded_rectangle([x, y, x + CELL_W, y + CELL_H], 7, fill=col)
    # shape language: needs=thick double frame+!! (you), blocked=pause bars
    # (someone else), failed=X. Color never the only signal.
    if c["status"] == "needs_human":
        d.rounded_rectangle([x+1, y+1, x+CELL_W-1, y+CELL_H-1], 7, outline=ink, width=3)
        d.rounded_rectangle([x+5, y+5, x+CELL_W-5, y+CELL_H-5], 5, outline=ink, width=1)
        d.text((x+CELL_W-24, y+3), "!!", font=font(14, True), fill=ink)
    elif c["status"] == "blocked":
        for bx in (x+CELL_W-22, x+CELL_W-14):
            d.rectangle([bx, y+5, bx+4, y+19], fill=ink)
    elif c["status"] == "failed":
        d.line([x+CELL_W-22, y+5, x+CELL_W-8, y+19], fill=ink, width=3)
        d.line([x+CELL_W-8, y+5, x+CELL_W-22, y+19], fill=ink, width=3)
    d.text((x + 8, y + 4), c["component"][:24], font=font(13, True), fill=ink)
    d.text((x + 8, y + 21), str(c.get("metric", ""))[:24], font=font(12, True), fill=ink)
    d.text((x + 8, y + 38), str(c.get("bar", ""))[:26], font=font(10), fill=ink)
    wire = f"{THEME['glyphs'].get(c['status'],'?')} {c['wire']} {c['status'][:4]}"
    d.text((x + CELL_W - 8 - d.textlength(wire, font=font(10)), y + 38),
           wire, font=font(10, True), fill=ink)


def draw_header(d, spec, w):
    counts = {}
    for _, cells in rows_of(spec):
        for c in cells:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
    unknown = sum(v for k, v in counts.items() if k not in STATUSES)
    stale = spec.get("_as_of") and time.time() - spec["_as_of"] > 3600
    col = (COLORS["header_alert"] if not counts or unknown or stale or spec.get("_errors") or counts.get("needs_human") or counts.get("failed")
           else COLORS["header_warn"] if counts.get("blocked") else COLORS["header_ok"])
    d.rectangle([0, 0, w, HEADER_H - 4], fill=col)
    d.text((10, 8), spec.get("title", "NO DATA")[:64], font=font(16, True), fill=_ink_on(col))
    stamp = time.strftime("as of %H:%MZ", time.gmtime(spec.get("_as_of", time.time()))) + (" STALE/ERROR" if stale or spec.get("_errors") else "")
    d.text((10, HEADER_H - 16), stamp, font=font(9), fill=_ink_on(col))
    # triage order, words not just glyphs: who needs me, blocked, moving, done
    _labs = (("needs_human","!NEEDS"),("failed","FAILED"),("blocked","BLOCKED"),
             ("working","WORKING"),("done","DONE")) if w >= 720 else \
            (("needs_human","!"),("failed","F"),("blocked","B"),("working","W"),("done","D"))
    roll = "  ".join(f"{lab}{counts.get(s,0)}" if len(lab)==1 else f"{lab} {counts.get(s,0)}"
                     for s, lab in _labs)
    d.text((w - 10 - d.textlength(roll, font=font(14, True)), 9), roll,
           font=font(14, True), fill=_ink_on(col))
    return counts


def _load_state(path):
    if not os.path.exists(path): return {}, 0
    try:
        st = json.load(open(path))
        if not isinstance(st, dict): raise ValueError("state not object")
        return st, 0
    except Exception:
        return {}, 1  # corrupt state: red header, never manufactured green

def render_error(out, msg):
    spec = {"title": "ERROR - NO TRUSTED STATE", "_errors": 1, "_as_of": int(time.time()),
            "stages": [{"stage": "ERROR", "cells": [
                {"wire": "err", "component": "FAIL-VISIBLE", "metric": str(msg)[:24],
                 "bar": "fix input, re-render", "status": "failed"}]}]}
    img, counts = render_base(spec)
    q = img.quantize(palette=reserved_palette(), dither=Image.NONE)
    tmp = f"{out}.tmp{os.getpid()}.gif"
    q.save(tmp, save_all=True, duration=600, loop=0, optimize=False)
    os.replace(tmp, out)
    return counts

def render_base(spec):
    validate_spec(spec)
    w, h, pos = layout(spec)
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    counts = draw_header(d, spec, w)
    rows = rows_of(spec)
    for r, (stage, cells) in enumerate(rows):
        y = HEADER_H + r * (CELL_H + GAP)
        d.text((8, y + CELL_H // 2 - 8), stage[:12], font=font(12, True), fill=MUTED)
        for i, c in enumerate(cells):
            x, _ = pos[c["wire"]]
            draw_cell(d, x, y, c)
            if i + 1 < len(cells):  # flow arrow to next cell
                ax = x + CELL_W + 1
                d.polygon([(ax, y + CELL_H // 2 - 4), (ax, y + CELL_H // 2 + 4),
                           (ax + GAP - 2, y + CELL_H // 2)], fill=ARROW)
        if r + 1 < len(rows):  # stage down-arrow in label gutter
            cx, ay = LABEL_W // 2, y + CELL_H + 1
            d.polygon([(cx - 5, ay), (cx + 5, ay), (cx, ay + GAP - 1)], fill=ARROW)
    d.text((10, h - 18), "flowchart base: stages top->bottom, sessions last | "
           " ".join(f"{g}={k}" for k, g in THEME["glyphs"].items()),
           font=font(11), fill=MUTED)
    return img, counts


# --- GIF LZW partial-frame stacking ---------------------------------------
def _lzw(indices, min_code=8):
    clear, eoi = 1 << min_code, (1 << min_code) + 1
    table = {bytes([i]): i for i in range(clear)}
    nxt, size, out, cur, bits = eoi + 1, min_code + 1, bytearray(), 0, 0

    def emit(code):
        nonlocal cur, bits
        cur |= code << bits; bits += size
        while bits >= 8:
            out.append(cur & 0xFF); cur >>= 8; bits -= 8

    emit(clear)
    buf = bytes([indices[0]])
    for px in indices[1:]:
        cand = buf + bytes([px])
        if cand in table:
            buf = cand; continue
        emit(table[buf])
        if nxt < 4096:
            table[cand] = nxt; nxt += 1
            if nxt - 1 >= (1 << size) and size < 12:
                size += 1
        else:
            emit(clear)
            table = {bytes([i]): i for i in range(clear)}
            nxt, size = eoi + 1, min_code + 1
        buf = bytes([px])
    emit(table[buf]); emit(eoi)
    if bits:
        out.append(cur & 0xFF)
    return bytes(out)


def _partial_frame(qimg, left, top, delay_cs=60):
    """One GIF frame: GCE(disposal=keep) + image descriptor + LZW sub-blocks."""
    w, h = qimg.size
    data = _lzw(list(qimg.getdata()))
    blocks = b"".join(bytes([len(data[i:i + 255])]) + data[i:i + 255]
                      for i in range(0, len(data), 255)) + b"\x00"
    return (b"\x21\xf9\x04\x04" + struct.pack("<H", delay_cs) + b"\x00\x00"
            + b"\x2c" + struct.pack("<HHHH", left, top, w, h) + b"\x00\x08" + blocks)


def stack_update(spec, gif_path, wire, status, metric=None, seq=None):
    """Append header+cell partial frames; returns bytes added. Auto-compacts
    past FLEET_COMPACT_FRAMES (default 64) / FLEET_COMPACT_BYTES (default 1MB)."""
    validate_spec(spec)
    if status not in STATUSES: raise SystemExit(f"error: unknown status {status!r}")
    if metric and (len(metric) > 128 or any(ord(ch) < 32 for ch in metric)):
        raise SystemExit("error: metric too long / control chars")
    try:
        lock = _lock(gif_path, timeout=float(os.environ.get("FLEET_LOCK_TIMEOUT", "10")))
    except TimeoutError:
        with open(gif_path + ".spool.jsonl", "a") as fh:
            fh.write(json.dumps({"wire": wire, "status": status, "metric": metric,
                                 "seq": seq, "ts": int(time.time())}) + "\n")
            fh.flush(); os.fsync(fh.fileno())
        raise SystemExit(f"lock timeout: update spooled to {gif_path}.spool.jsonl, not dropped")
    try:
        state_path = gif_path + ".state.json"
        state, state_errors = _load_state(state_path)
        if seq is not None and seq <= state.get("_seq", 0):
            raise SystemExit(f"stale seq {seq} <= {state.get('_seq')}: replay rejected")
        if seq is not None: state["_seq"] = seq
        if "_theme" in state and "--theme" not in sys.argv and not os.environ.get("FLEET_THEME"):
            apply_theme(state["_theme"])
        elif "_theme" in state and state["_theme"].get("colors") != THEME.get("colors"):
            state["_stack"] = 10**9  # palette identity changed: force compaction below
        state["_theme"] = THEME
        state[wire] = {"status": status, **({"metric": metric} if metric else {})}
        state["_as_of"] = int(time.time()); state["_stack"] = state.get("_stack", 0) + 1
        spec2 = apply_state(json.loads(json.dumps(spec)), state)
        validate_spec(spec2)
        spec2["_as_of"] = state["_as_of"]; spec2["_errors"] = state_errors
        w, h, pos = layout(spec2)
        if wire not in pos:
            raise SystemExit(f"unknown wire {wire!r}; known: {' '.join(sorted(pos))}")
        max_frames = int(os.environ.get("FLEET_COMPACT_FRAMES", "64"))
        max_bytes = int(os.environ.get("FLEET_COMPACT_BYTES", "1048576"))
        raw = open(gif_path, "rb").read() if os.path.exists(gif_path) else b""
        if (not raw or raw[-1:] != b";" or state["_stack"] > max_frames
                or len(raw) > max_bytes):
            # auto-compact (also recovers missing/corrupt base): clean base frame
            state["_stack"] = 0
            _atomic_write(state_path, json.dumps(state).encode())
            render(spec, gif_path, _locked=True)
            print(f"auto-compact: stack reset (>{max_frames} frames or >{max_bytes}B or bad base)")
            return os.path.getsize(gif_path)
        cell = next(c for _, cells in rows_of(spec2) for c in cells if c["wire"] == wire)
        palette_img = reserved_palette()  # base was rendered with same reserved palette
        strip = Image.new("RGB", (w, max(1, HEADER_H - 4)), BG)
        draw_header(ImageDraw.Draw(strip), spec2, w)
        patch_w = min(w, 380)
        patch = strip.crop((w - patch_w, 0, w, max(1, HEADER_H - 4)))
        cell_img = Image.new("RGB", (CELL_W + 1, CELL_H + 1), BG)
        draw_cell(ImageDraw.Draw(cell_img), 0, 0, cell)
        frames = _partial_frame(patch.quantize(palette=palette_img, dither=Image.NONE), w - patch_w, 0) \
            + _partial_frame(cell_img.quantize(palette=palette_img, dither=Image.NONE), *pos[wire])
        _atomic_write(gif_path, raw[:-1] + frames + b";")
        _atomic_write(state_path, json.dumps(state).encode())
        return len(frames)
    finally:
        lock.close()


def render(spec, out, _locked=False):
    try:
        validate_spec(spec)
    except SystemExit as e:
        render_error(out, e); raise
    lock = None if _locked else _lock(out)
    try:
        state_path = out + ".state.json"
        st, state_errors = _load_state(state_path)
        if "_theme" in st and "--theme" not in sys.argv and not os.environ.get("FLEET_THEME") and not spec.get("theme"):
            apply_theme(st["_theme"])
        spec = apply_state(json.loads(json.dumps(spec)), st)
        try: validate_spec(spec)
        except SystemExit as e: render_error(out, e); raise
        spec["_as_of"] = st.get("_as_of", int(time.time())); spec["_errors"] = state_errors
        img, counts = render_base(spec)
        q = img.quantize(palette=reserved_palette(), dither=Image.NONE)
        tmp = f"{out}.tmp{os.getpid()}.gif"
        q.save(tmp, save_all=True, duration=600, loop=0, optimize=False)
        os.replace(tmp, out)
        st["_theme"] = THEME; st.setdefault("_stack", 0)
        _atomic_write(state_path, json.dumps(st).encode())
        return img.size, counts, os.path.getsize(out)
    finally:
        if lock: lock.close()


def parse_wire(msg):
    p = msg.strip().split()
    if len(p) < 2 or len(p) > 8 or p[1] not in WIRE_STATUS or not re.fullmatch(r"[A-Za-z0-9._/-]{1,64}", p[0]):
        raise SystemExit(f"bad wire {msg!r}: <wire> <working|done|blocked|fail|?> [metric]")
    return p[0], WIRE_STATUS[p[1]], " ".join(p[2:]) or None


def demo():
    spec = json.load(open(os.path.join(HERE, "examples", "flowchart.spec.json")))
    out = os.path.join(HERE, "flowchart.gif")
    if os.path.exists(out + ".state.json"):
        os.remove(out + ".state.json")
    (w, h), counts, base_bytes = render(spec, out)
    print(f"base {w}x{h} counts={counts} bytes={base_bytes}")
    for msg in ("ing done 2100 labels", "cur working student", "pub done spine 6/6"):
        wire, status, metric = parse_wire(msg)
        added = stack_update(spec, out, wire, status, metric)
        print(f"stack {msg!r}: +{added}B (full rewrite would be ~{base_bytes}B)")
    print(f"final {out} bytes={os.path.getsize(out)} frames={Image.open(out).n_frames}")


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--theme" in argv:
        i = argv.index("--theme"); apply_theme(argv[i + 1]); del argv[i:i + 2]
    cmd = argv[0] if argv else "demo"
    if cmd == "demo":
        demo()
    elif cmd == "render":
        spec = json.load(open(argv[1])); apply_theme(spec.get("theme")) if "--theme" not in sys.argv and spec.get("theme") else None
        print(render(spec, argv[2]))
    elif cmd == "update":
        spec = json.load(open(argv[1])); apply_theme(spec.get("theme")) if "--theme" not in sys.argv and spec.get("theme") else None
        wire, status, metric = parse_wire(argv[3])
        print(f"+{stack_update(spec, argv[2], wire, status, metric)}B")
    else:
        raise SystemExit(__doc__)
