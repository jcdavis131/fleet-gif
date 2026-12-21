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
  flowchart.py render <spec.json> <out.gif> --mobile [--width 400] [--reduced-motion] [--alt]
  flowchart.py export <spec.json> <out.png> [--mobile] [--width 400]  # PNG + .alt.txt/.alt.json
  flowchart.py alt <spec.json> [out.png]  # print alt text, or write alt sidecars for out
Mobile = vertical, <=480px, large text, full-word triage header. Reduced
motion = single frame forever (updates re-render, never stack/flash).
Env: FLEET_MOBILE=1, FLEET_REDUCED_MOTION=1, FLEET_ALT=1 (env beats state
sidecar; explicit flags beat env). Alt sidecars: <out>.alt.txt/.alt.json
(e.g. board.gif.alt.txt, so board.gif/board.png never collide).
See docs/ACCESSIBILITY.md.
State sidecar: <out.gif>.state.json (latest status/metric per wire).
"""
import json, os, re, struct, sys, time
try:
    import fcntl
except ImportError:  # Windows: no fcntl; msvcrt byte-range lock, flock shape
    import msvcrt as _msvcrt

    class _FcntlShim:
        """flock(fd, op) over msvcrt.locking: locks byte 0 of the lock
        file (overlaps the Rust core's whole-file LockFileEx, so the
        writers still exclude each other). Contention raises
        BlockingIOError, the same signal the POSIX call sites catch;
        a blocking LOCK_EX retries until taken; LOCK_UN never raises
        (closing the handle releases the lock regardless)."""
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

        @staticmethod
        def flock(fd, op):
            raw = fd.fileno() if hasattr(fd, "fileno") else fd
            os.lseek(raw, 0, os.SEEK_SET)
            if op & _FcntlShim.LOCK_UN:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                return
            while True:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_NBLCK, 1)
                    return
                except OSError as exc:
                    if op & _FcntlShim.LOCK_NB:
                        raise BlockingIOError(
                            "lock held by another process") from exc
                    time.sleep(0.02)

    fcntl = _FcntlShim()
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo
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

def _clean_text(value, limit=500):
    """Single-line display text: no newline/control/bidi injection into alt
    text, PNG Description, GIF comments, or the drawn board. Angle brackets
    and double quotes are neutralised so alt text cannot break out of an
    HTML/markdown attribute if a publisher pastes it unescaped."""
    text = str(value)
    text = "".join(ch if ch.isprintable() and ch not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff" else " " for ch in text)
    text = " ".join(text.split())
    text = text.replace("<", "(").replace(">", ")").replace('"', "'")
    return text[:limit].rstrip()


def _scalar_text(value):
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def validate_spec(spec):
    """Fail-visible validation: every malformed shape raises SystemExit
    (render() turns that into a red error board) instead of crashing with
    AttributeError/TypeError or, worse, rendering manufactured green."""
    if not isinstance(spec, dict):
        raise SystemExit(f"error: spec not an object: {spec!r}")
    if "title" in spec and not isinstance(spec["title"], str):
        raise SystemExit(f"error: title not a string: {spec['title']!r}")
    if "_as_of" in spec and spec["_as_of"] is not None:
        v = spec["_as_of"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not v > 0:
            raise SystemExit(f"error: _as_of not a positive epoch: {v!r}")
    if "_errors" in spec:
        v = spec["_errors"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise SystemExit(f"error: _errors not a non-negative int: {v!r}")
    stages = spec.get("stages")
    if not isinstance(stages, list) or not stages:
        raise SystemExit("error: spec has no stages (empty board never renders green)")
    groups = []
    for st in stages:
        if not isinstance(st, dict) or not isinstance(st.get("stage"), str) \
                or not st["stage"].strip() or not isinstance(st.get("cells"), list) \
                or not st["cells"]:
            raise SystemExit(f"error: bad stage {st!r}")
        groups.append((st["stage"], st["cells"]))
    sessions = spec.get("sessions")
    if sessions is not None:
        if not isinstance(sessions, list):
            raise SystemExit(f"error: sessions not a list: {sessions!r}")
        if sessions:
            groups.append(("SESSIONS", sessions))
    seen = set()
    for _, cells in groups:
        for c in cells:
            if not isinstance(c, dict):
                raise SystemExit(f"error: bad cell (not an object): {c!r}")
            for k in ("wire", "component", "status"):
                if not c.get(k):
                    raise SystemExit(f"error: cell missing {k}: {c!r}")
            if not isinstance(c["wire"], str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,64}", c["wire"]):
                raise SystemExit(f"error: bad wire {c['wire']!r}")
            if c["wire"] in seen:
                raise SystemExit(f"error: duplicate wire {c['wire']!r}")
            seen.add(c["wire"])
            if not isinstance(c["component"], str) or not c["component"].strip():
                raise SystemExit(f"error: bad component {c['component']!r}")
            for k in ("metric", "bar"):
                if k in c and c[k] is not None and not _scalar_text(c[k]):
                    raise SystemExit(f"error: cell {k} not text/number: {c[k]!r}")
            if c["status"] not in STATUSES:
                raise SystemExit(f"error: unknown status {c['status']!r} (fail-visible, not green)")
    return spec


STATUSES = {"working", "done", "blocked", "failed", "needs_human", "expired"}
WIRE_STATUS = {"working": "working", "done": "done", "blocked": "blocked",
               "fail": "failed", "failed": "failed", "?": "needs_human",
               "needs_human": "needs_human", "needs-human": "needs_human", "expired": "expired"}


def font(size, bold=False):
    n = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for base in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
                 "/Library/Fonts", "C:/Windows/Fonts"):
        path = os.path.join(base, n)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    try:  # Pillow >= 10.1: sized fallback (macOS has no DejaVu in these paths)
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow: tiny bitmap font, layout still fits
        return ImageFont.load_default()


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


# --- mobile + accessibility -------------------------------------------------
TRIAGE_ORDER = ("needs_human", "failed", "blocked", "working", "done")
TRIAGE_LABELS = {"needs_human": "NEEDS YOU", "failed": "FAILED", "blocked": "BLOCKED",
                 "working": "WORKING", "done": "DONE"}
MOBILE_MIN_W, MOBILE_MAX_W, MOBILE_DEFAULT_W = 280, 480, 400
MOBILE_MARGIN, MOBILE_CELL_H, MOBILE_GAP = 12, 80, 8
MOBILE_STAGE_H, MOBILE_FOOTER_H = 28, 46
# Legibility floor at <=480px: no mobile text under 13px, bar/wire
# bold 14 (v0.4; was bar/wire 13, stamp/legend 12).
MOBILE_FONTS = {"title": 18, "triage": 16, "stage": 15, "component": 17,
                "metric": 15, "bar": 14, "wire": 14, "stamp": 13,
                "legend": 13}


def _check_mobile_width(width):
    if width is None:
        return MOBILE_DEFAULT_W
    if not isinstance(width, int) or isinstance(width, bool) \
            or not MOBILE_MIN_W <= width <= MOBILE_MAX_W:
        raise SystemExit(f"error: mobile width {width!r} outside "
                         f"{MOBILE_MIN_W}..{MOBILE_MAX_W}px (fail-visible, not shrunk text)")
    return width



def _mobile_cell_h(w):
    """Narrow boards (<=340px) get a taller 4-line cell: component /
    metric / bar / wire each full-width, so neither the metric nor
    the gate text truncates to fit the status word (at 280px the
    3-line cell cut "staged" and "license decision" alike)."""
    return 104 if w <= 340 else MOBILE_CELL_H

def _env_flag(name):
    v = os.environ.get(name)
    if v is None:
        return None
    if v.strip().lower() in ("1", "true", "yes", "on"):
        return True
    if v.strip().lower() in ("0", "false", "no", "off", ""):
        return False
    raise SystemExit(f"error: {name}={v!r} not a boolean (1/0)")


def _resolve_flag(value, state_value, env_name, default=False):
    """Precedence: explicit argument > environment > state sidecar > default.
    Env must beat state so FLEET_MOBILE=0 can switch a remembered mobile
    board back without editing its sidecar."""
    if value is not None:
        return bool(value)
    env = _env_flag(env_name)
    if env is not None:
        return env
    if isinstance(state_value, bool):
        return state_value
    return default


def _fit(d, text, fnt, max_w):
    """Truncate to pixel width with ellipsis; text never overlaps its neighbour."""
    text = str(text)
    if max_w <= 0:
        return ""
    if d.textlength(text, font=fnt) <= max_w:
        return text
    while text and d.textlength(text + "…", font=fnt) > max_w:
        text = text[:-1]
    return text + "…" if text else "…"


def _wrap(d, text, fnt, max_w, max_lines=2):
    words = [_fit(d, w, fnt, max_w) if d.textlength(w, font=fnt) > max_w else w
             for w in _clean_text(text).split()]
    lines, cur = [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if cur and d.textlength(trial, font=fnt) > max_w:
            lines.append(cur); cur = word
            if len(lines) == max_lines:
                break
        else:
            cur = trial
    else:
        if cur:
            lines.append(cur)
    if len(lines) == max_lines:  # last line carries the remainder, fitted
        used = len(" ".join(lines).split())
        rest = " ".join(words[used - len(lines[-1].split()):]) if words else lines[-1]
        lines[-1] = _fit(d, rest, fnt, max_w)
    return lines or [""]


def _pack(d, items, fnt, max_w, sep="  "):
    items = [_fit(d, it, fnt, max_w) if d.textlength(str(it), font=fnt) > max_w else it
             for it in items]
    lines, cur = [], ""
    for item in items:
        trial = f"{cur}{sep}{item}" if cur else item
        if cur and d.textlength(trial, font=fnt) > max_w:
            lines.append(cur); cur = item
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def triage_counts(spec):
    """Zero-filled counts in triage order (header/alt always show all five)."""
    counts = {s: 0 for s in TRIAGE_ORDER}
    for _, cells in rows_of(spec):
        for c in cells:
            if c.get("status") in counts:
                counts[c["status"]] += 1
    return counts


def _present_counts(spec):
    counts = {}
    for _, cells in rows_of(spec):
        for c in cells:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
    return counts


def _header_state(spec, counts):
    """(header color, health word, stale) — color is never the only signal."""
    unknown = sum(v for k, v in counts.items() if k not in STATUSES)
    as_of = spec.get("_as_of")
    # unknown age is not fresh: no _as_of (or a future one) is stale/alert
    stale = not as_of or time.time() - as_of > 3600 or as_of > time.time() + 300
    if not counts or unknown or stale or spec.get("_errors") \
            or counts.get("needs_human") or counts.get("failed"):
        return COLORS["header_alert"], "ALERT", stale
    if counts.get("blocked") or counts.get("expired"):
        # Expired is WARN, never OK (parity: triage/arch_fleet header
        # tiers) -- an ended lane is not a healthy fleet.
        return COLORS["header_warn"], "WARN", stale
    return COLORS["header_ok"], "OK", stale


def _stamp(spec, health, stale):
    as_of = spec.get("_as_of")
    when = time.strftime("as of %H:%MZ", time.gmtime(as_of)) if as_of else "as of unknown"
    s = when + f" - {health}"
    if stale or spec.get("_errors"):
        s += " STALE/ERROR"
    return s


def alt_json(spec):
    """Structured alt text: triage first, attention next, reading order last."""
    validate_spec(spec)
    counts = triage_counts(spec)
    _, health, stale = _header_state(spec, _present_counts(spec))
    as_of = spec.get("_as_of")
    stages, attention = [], []
    for stage, cells in rows_of(spec):
        out_cells = []
        for c in cells:
            cell = {"wire": _clean_text(c["wire"], 64),
                    "component": _clean_text(c["component"], 200),
                    "status": c["status"],
                    "metric": _clean_text(c.get("metric", "") or "", 500),
                    "bar": _clean_text(c.get("bar", "") or "", 500)}
            out_cells.append(cell)
            if c["status"] in TRIAGE_ORDER[:3]:
                attention.append({"stage": _clean_text(stage, 200), **cell})
        stages.append({"stage": _clean_text(stage, 200), "cells": out_cells})
    attention.sort(key=lambda c: TRIAGE_ORDER.index(c["status"]))  # stable in-stage
    data = {
        "title": _clean_text(spec.get("title", "NO DATA"), 300),
        "health": health.lower(), "stale": stale,
        "errors": int(spec.get("_errors", 0) or 0),
        "as_of": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(as_of))
                  if as_of else None),
        "triage": [{"status": s, "label": TRIAGE_LABELS[s], "count": counts[s]}
                   for s in TRIAGE_ORDER],
        "counts": counts, "attention": attention, "stages": stages,
        "legend": {s: _clean_text(THEME["glyphs"].get(s, "?"), 8) for s in TRIAGE_ORDER},
        "reading_order": "triage header, then stages top to bottom, "
                         "cells in order, sessions last",
    }
    data["alt_text"] = _alt_text_from(data)
    return data


def _alt_text_from(data):
    triage = ", ".join(f"{t['label']} {t['count']}" for t in data["triage"])
    lines = [str(data["title"]),
             f"Triage: {triage}. Health: {data['health']}"
             + (f". As of {data['as_of']}." if data["as_of"] else ". As of unknown.")
             + (" STALE/ERROR: do not trust as current." if data["stale"] or data["errors"] else "")]
    if data["attention"]:
        lines.append("Needs attention first:")
        for c in data["attention"]:
            lines.append(f"- {c['component']} [{c['wire']}] {c['status']}"
                         + (f": {c['metric']}" if c["metric"] else "")
                         + (f"; {c['bar']}" if c["bar"] else "")
                         + f" (stage {c['stage']})")
    else:
        lines.append("Needs attention first: none.")
    lines.append("Stages in reading order:")
    for st in data["stages"]:
        lines.append(f"{st['stage']}:")
        for c in st["cells"]:
            lines.append(f"- {c['component']} [{c['wire']}] {c['status']}"
                         + (f": {c['metric']}" if c["metric"] else "")
                         + (f"; {c['bar']}" if c["bar"] else ""))
    _words = {"needs_human": "needs you", "failed": "failed",
              "blocked": "blocked", "working": "working", "done": "done",
              "stalled": "stale", "expired": "expired"}
    lines.append("Legend: " + ", ".join(
        f"{g} means {_words.get(s, s)}" for s, g in data["legend"].items())
        + ". Status is also written in words on every cell; color is never the only signal.")
    return "\n".join(lines) + "\n"


def alt_text(spec):
    return alt_json(spec)["alt_text"]


def alt_paths(out):
    """<out>.alt.txt/.alt.json — full image name included, so board.gif and
    board.png sidecars can never overwrite each other."""
    return str(out) + ".alt.txt", str(out) + ".alt.json"


def _legacy_alt_paths(out):
    root, ext = os.path.splitext(str(out))
    if ext.lower() not in (".gif", ".png"):
        return ()
    return root + ".alt.txt", root + ".alt.json"


def _remove_alt(out):
    """Delete alt sidecars (incl. pre-rename root-named ones): a board
    rendered with --no-alt must not leave stale alt describing old state."""
    for path in alt_paths(out) + _legacy_alt_paths(out):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def write_alt(spec, out, data=None):
    """Write <out>.alt.txt + <out>.alt.json atomically; returns both paths.
    `data` lets callers share one snapshot with the PNG Description / GIF
    comment so embedded and sidecar alt can never disagree."""
    data = alt_json(spec) if data is None else data
    txt_path, json_path = alt_paths(out)
    _atomic_write(txt_path, data["alt_text"].encode())
    _atomic_write(json_path, (json.dumps(data, indent=1) + "\n").encode())
    for path in _legacy_alt_paths(out):  # stale root-named sidecar: remove
        if path not in (txt_path, json_path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
    return txt_path, json_path


def _mobile_header(spec, w):
    """Title (wrapped) + full-word triage (packed) + stamp; height from lines,
    so the first frame's header can never overlap or abbreviate triage."""
    d = ImageDraw.Draw(Image.new("RGB", (w, 8)))
    counts = _present_counts(spec)
    col, health, stale = _header_state(spec, counts)
    triage = triage_counts(spec)
    max_w = w - 2 * MOBILE_MARGIN
    title_lines = _wrap(d, spec.get("title", "NO DATA"),
                        font(MOBILE_FONTS["title"], True), max_w, max_lines=3)  # narrow titles wrap, not truncate
    triage_lines = _pack(d, [f"{TRIAGE_LABELS[s]} {triage[s]}" for s in TRIAGE_ORDER],
                         font(MOBILE_FONTS["triage"], True), max_w)
    header_h = 8 + len(title_lines) * 22 + 4 + len(triage_lines) * 20 + 4 + 16 + 8 + 4
    return {"counts": counts, "color": col, "health": health, "stale": stale,
            "title_lines": title_lines, "triage_lines": triage_lines,
            "header_h": header_h}


def layout_mobile(spec, width=None):
    """Vertical layout: one full-width cell per row, stage band above its cells."""
    w = _check_mobile_width(width)
    header_h = _mobile_header(spec, w)["header_h"]
    pos, y = {}, header_h
    for _, cells in rows_of(spec):
        y += MOBILE_STAGE_H
        for c in cells:
            pos[c["wire"]] = (MOBILE_MARGIN, y)
            y += _mobile_cell_h(w) + MOBILE_GAP
    return w, y + MOBILE_FOOTER_H, pos


def _geometry(spec, mobile, width):
    if mobile:
        w, h, pos = layout_mobile(spec, width)
        return {"w": w, "h": h, "pos": pos, "cell_w": w - 2 * MOBILE_MARGIN,
                "cell_h": _mobile_cell_h(w),
                "header_h": _mobile_header(spec, w)["header_h"]}
    w, h, pos = layout(spec)
    return {"w": w, "h": h, "pos": pos, "cell_w": CELL_W, "cell_h": CELL_H,
            "header_h": HEADER_H}


def apply_state(spec, state):
    for _, cells in rows_of(spec):
        for c in cells:
            if c["wire"] in state:
                c.update(state[c["wire"]])
    return spec


def _fit_wire(d, glyph, wire, label, fnt, max_w):
    """Glyph + wire + status word fitted to max_w: a 64-char wire truncates
    with an ellipsis, the status word (the triage signal) always survives."""
    full = f"{glyph} {wire} {label}"
    if d.textlength(full, font=fnt) <= max_w:
        return full
    suffix = f" {label}"
    room = max_w - d.textlength(f"{glyph} …{suffix}", font=fnt)
    if room <= 0:
        return _fit(d, full, fnt, max_w)
    w = str(wire)
    while w and d.textlength(w, font=fnt) > room:
        w = w[:-1]
    return f"{glyph} {w}…{suffix}"


def draw_cell(d, x, y, c, cell_w=None, cell_h=None, large=False):
    cw = CELL_W if cell_w is None else cell_w
    ch = CELL_H if cell_h is None else cell_h
    col = COLORS.get(c["status"], COLORS["failed"])
    ink = _ink_on(col)
    d.rounded_rectangle([x, y, x + cw, y + ch], 7, fill=col)
    # shape language: needs=thick double frame+!! (you), blocked=pause bars
    # (someone else), failed=X. Color never the only signal.
    mark = 0
    if c["status"] == "needs_human":
        d.rounded_rectangle([x+1, y+1, x+cw-1, y+ch-1], 7, outline=ink, width=3)
        d.rounded_rectangle([x+5, y+5, x+cw-5, y+ch-5], 5, outline=ink, width=1)
        d.text((x+cw-28, y+4), "!!", font=font(17 if large else 14, True), fill=ink)
        mark = 34
    elif c["status"] == "blocked":
        for bx in (x+cw-24, x+cw-15):
            d.rectangle([bx, y+6, bx+5, y+22], fill=ink)
        mark = 32
    elif c["status"] == "failed":
        d.line([x+cw-24, y+6, x+cw-9, y+21], fill=ink, width=3)
        d.line([x+cw-9, y+6, x+cw-24, y+21], fill=ink, width=3)
        mark = 32
    if large:  # mobile: large text, full status word, pixel-fitted (no overlap)
        f_comp, f_met = font(MOBILE_FONTS["component"], True), font(MOBILE_FONTS["metric"], True)
        f_bar, f_wire = font(MOBILE_FONTS["bar"], True), font(MOBILE_FONTS["wire"], True)
        wire = _fit_wire(d, THEME['glyphs'].get(c['status'], '?'), c['wire'],
                         c['status'].upper(), f_wire, cw - 20)
        wire_w = d.textlength(wire, font=f_wire)
        d.text((x + 10, y + 6), _fit(d, _clean_text(c["component"]), f_comp, cw - 20 - mark),
               font=f_comp, fill=ink)
        if ch >= 100:  # narrow board: 4 full-width lines, no truncation
            d.text((x + 10, y + 31), _fit(d, _clean_text(c.get("metric", "") or ""), f_met, cw - 20),
                   font=f_met, fill=ink)
            d.text((x + 10, y + 54), _fit(d, _clean_text(c.get("bar", "") or ""), f_bar, cw - 20),
                   font=f_bar, fill=ink)
            d.text((x + 10, y + 78), wire, font=f_wire, fill=ink)
        else:
            # Wire/status rides the metric line so the bar (the gate
            # text) gets the full cell width.
            d.text((x + 10, y + 31), _fit(d, _clean_text(c.get("metric", "") or ""), f_met, cw - 28 - wire_w),
                   font=f_met, fill=ink)
            d.text((x + cw - 10 - wire_w, y + 33), wire, font=f_wire, fill=ink)
            d.text((x + 10, y + 56), _fit(d, _clean_text(c.get("bar", "") or ""), f_bar, cw - 20),
                   font=f_bar, fill=ink)
    else:
        f_wire = font(10, True)
        wire = _fit_wire(d, THEME['glyphs'].get(c['status'], '?'), c['wire'],
                         c['status'][:4], f_wire, cw - 16)
        wire_w = d.textlength(wire, font=f_wire)
        d.text((x + 8, y + 4), _fit(d, _clean_text(c["component"]), font(13, True),
                                    cw - 16 - mark), font=font(13, True), fill=ink)
        d.text((x + 8, y + 21), _fit(d, _clean_text(c.get("metric", "") or ""),
                                     font(12, True), cw - 16),
               font=font(12, True), fill=ink)
        d.text((x + 8, y + 38), _fit(d, _clean_text(c.get("bar", "") or ""), font(10),
                                     cw - 24 - wire_w), font=font(10), fill=ink)
        d.text((x + cw - 8 - wire_w, y + 38), wire, font=f_wire, fill=ink)


def draw_header(d, spec, w, mobile=False):
    """Triage header = first-frame story. Mobile: wrapped title, full-word
    triage lines, health word. Desktop: title pixel-fitted so it can never
    run under the rollup counts."""
    counts = _present_counts(spec)
    col, health, stale = _header_state(spec, counts)
    ink = _ink_on(col)
    if mobile:
        hdr = _mobile_header(spec, w)
        d.rectangle([0, 0, w, hdr["header_h"] - 4], fill=col)
        y = 8
        for line in hdr["title_lines"]:
            d.text((MOBILE_MARGIN, y), line,
                   font=font(MOBILE_FONTS["title"], True), fill=ink)
            y += 22
        y += 4
        for line in hdr["triage_lines"]:
            d.text((MOBILE_MARGIN, y), line,
                   font=font(MOBILE_FONTS["triage"], True), fill=ink)
            y += 20
        d.text((MOBILE_MARGIN, y + 4), _stamp(spec, health, stale),
               font=font(MOBILE_FONTS["stamp"], True), fill=ink)
        return counts
    d.rectangle([0, 0, w, HEADER_H - 4], fill=col)
    # triage order, words not just glyphs: who needs me, blocked, moving, done
    _labs = (("needs_human","NEEDS YOU"),("failed","FAILED"),("blocked","BLOCKED"),
             ("working","WORKING"),("done","DONE")) if w >= 720 else \
            (("needs_human","!"),("failed","F"),("blocked","B"),("working","W"),("done","D"))
    roll = "  ".join(f"{lab}{counts.get(s,0)}" if len(lab)==1 else f"{lab} {counts.get(s,0)}"
                     for s, lab in _labs)
    f_roll = font(14, True)
    for _sz in (14, 13, 12, 11, 10, 9):
        f_roll = font(_sz, True)
        if d.textlength(roll, font=f_roll) <= w - 20:
            break
    roll = _fit(d, roll, f_roll, w - 20)
    roll_w = d.textlength(roll, font=f_roll)
    d.text((w - 10 - roll_w, 7), roll, font=f_roll, fill=ink)
    title = _clean_text(spec.get("title", "NO DATA"))
    f_title = font(16, True)
    for size in (16, 15, 14, 13):  # shrink before truncating: full title wins
        f_title = font(size, True)
        if d.textlength(title, font=f_title) <= w - 30 - roll_w:
            break
    d.text((10, 4), _fit(d, title, f_title, w - 30 - roll_w),
           font=f_title, fill=ink)
    d.text((10, HEADER_H - 15), _stamp(spec, health, stale),
           font=font(10, True), fill=ink)
    return counts


def _load_state(path):
    if not os.path.exists(path): return {}, 0
    try:
        st = json.load(open(path))
        if not isinstance(st, dict): raise ValueError("state not object")
        for k in ("_mobile", "_reduced_motion", "_alt"):
            if k in st and not isinstance(st[k], bool):
                raise ValueError(f"state {k} not bool")
        if "_width" in st and st["_width"] is not None and \
                (isinstance(st["_width"], bool) or not isinstance(st["_width"], int)):
            raise ValueError("state _width not int")
        if "_as_of" in st and (isinstance(st["_as_of"], bool)
                               or not isinstance(st["_as_of"], (int, float))):
            raise ValueError("state _as_of not epoch")
        for k in ("_stack", "_seq"):
            if k in st and (isinstance(st[k], bool) or not isinstance(st[k], int)):
                raise ValueError(f"state {k} not int")
        for k, v in st.items():
            if k.startswith("_"):
                continue
            if not isinstance(v, dict):
                raise ValueError(f"state cell {k!r} not object")
            if "status" in v and v["status"] not in STATUSES:
                raise ValueError(f"state cell {k!r} bad status")
            if "metric" in v and not _scalar_text(v["metric"]):
                raise ValueError(f"state cell {k!r} bad metric")
        return st, 0
    except Exception:
        return {}, 1  # corrupt state: red header, never manufactured green


def _write_image(img, out, spec=None, alt=False, reduced=False):
    """GIF (reserved palette) or PNG by extension. Embedded alt (PNG
    Description / reduced-motion GIF comment) and alt sidecars come from
    ONE alt_json snapshot, so they can never disagree. alt=False deletes
    any existing sidecars and embeds nothing: --no-alt never leaves stale
    alt describing a previous state."""
    tmp = f"{out}.tmp{os.getpid()}"
    data = alt_json(spec) if (spec is not None and alt) else None
    if not alt:
        _remove_alt(out)
    if str(out).lower().endswith(".png"):
        info = PngInfo()
        if spec is not None:
            info.add_text("Title", _clean_text(spec.get("title", "NO DATA"), 300))
            if data is not None:
                info.add_text("Description", data["alt_text"])
        img.save(tmp, format="PNG", pnginfo=info)
    else:
        q = img.quantize(palette=reserved_palette(), dither=Image.NONE)
        kw = {}
        if reduced and data is not None:
            kw["comment"] = data["alt_text"].encode()
        q.save(tmp, format="GIF", save_all=True, duration=600, loop=0,
               optimize=False, **kw)
    os.replace(tmp, out)
    if data is not None:
        write_alt(spec, out, data=data)
    return os.path.getsize(out)


def render_error(out, msg, mobile=False, width=None, alt=False):
    spec = {"title": "ERROR - NO TRUSTED STATE", "_errors": 1, "_as_of": int(time.time()),
            "stages": [{"stage": "ERROR", "cells": [
                {"wire": "err", "component": "FAIL-VISIBLE", "metric": str(msg)[:24],
                 "bar": "fix input, re-render", "status": "failed"}]}]}
    img, counts = render_base(spec, mobile=mobile, width=width)
    _write_image(img, out, spec=spec, alt=alt, reduced=True)
    return counts


def render_base(spec, mobile=False, width=None):
    validate_spec(spec)
    if width is not None and not mobile:
        raise SystemExit("error: width only applies to mobile mode (--mobile)")
    if mobile:
        width = _check_mobile_width(width)
        w, h, pos = layout_mobile(spec, width)
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        counts = draw_header(d, spec, w, mobile=True)
        cell_w = w - 2 * MOBILE_MARGIN
        rows = rows_of(spec)
        y = _mobile_header(spec, w)["header_h"]
        for stage, cells in rows:
            d.text((MOBILE_MARGIN, y + 4), _fit(d, _clean_text(stage), font(MOBILE_FONTS["stage"], True),
                                                cell_w), font=font(MOBILE_FONTS["stage"], True),
                   fill=INK)  # stage words at ink contrast, not muted
            d.line([MOBILE_MARGIN, y + MOBILE_STAGE_H - 3, w - MOBILE_MARGIN,
                    y + MOBILE_STAGE_H - 3], fill=ARROW, width=2)
            y += MOBILE_STAGE_H
            for i, c in enumerate(cells):
                draw_cell(d, MOBILE_MARGIN, y, c, cell_w, _mobile_cell_h(w), large=True)
                if i + 1 < len(cells):  # vertical flow arrow in the gap
                    cx, ay = w // 2, y + _mobile_cell_h(w) + 1
                    d.polygon([(cx - 5, ay), (cx + 5, ay),
                               (cx, ay + MOBILE_GAP - 1)], fill=ARROW)
                y += _mobile_cell_h(w) + MOBILE_GAP
        legend = " ".join(f"{THEME['glyphs'].get(s,'?')}={s}" for s in TRIAGE_ORDER)
        for j, line in enumerate(_pack(d, legend.split(), font(MOBILE_FONTS["legend"], True), cell_w)):
            d.text((MOBILE_MARGIN, y + 2 + j * 18), line, font=font(MOBILE_FONTS["legend"], True), fill=INK)
        return img, counts
    w, h, pos = layout(spec)
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    counts = draw_header(d, spec, w)
    rows = rows_of(spec)
    for r, (stage, cells) in enumerate(rows):
        y = HEADER_H + r * (CELL_H + GAP)
        d.text((8, y + CELL_H // 2 - 8),
               _fit(d, _clean_text(stage), font(12, True), LABEL_W - 12),
               font=font(12, True), fill=MUTED)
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
    footer = ("flowchart base: stages top->bottom, sessions last | "
              + " ".join(f"{g}={k}" for k, g in THEME["glyphs"].items()))
    d.text((10, h - 18), _fit(d, footer, font(11), w - 20),
           font=font(11), fill=MUTED)
    return img, counts


def export_static(spec, out, mobile=None, width=None):
    """Static PNG (or single-frame GIF by extension) + alt sidecars.
    Pure snapshot of the spec as given; no state sidecar read or written.
    No _as_of in the spec means the stamp says "unknown" and health is
    alert — export never fabricates freshness with the current time.
    mobile=None resolves FLEET_MOBILE; width implies mobile."""
    if width is not None and mobile is None:
        mobile = True
    mobile = _resolve_flag(mobile, None, "FLEET_MOBILE")
    if mobile:
        width = _check_mobile_width(width)
    spec = json.loads(json.dumps(spec))
    img, counts = render_base(spec, mobile=mobile, width=width)
    nbytes = _write_image(img, out, spec=spec, alt=True, reduced=True)
    txt_path, json_path = alt_paths(out)
    return {"path": out, "size": img.size, "counts": counts, "bytes": nbytes,
            "frames": 1, "mobile": bool(mobile), "alt_txt": txt_path,
            "alt_json": json_path}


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


def stack_update(spec, gif_path, wire, status, metric=None, seq=None,
                 mobile=None, width=None, reduced_motion=None, alt=None):
    """Append header+cell partial frames; returns bytes added. Auto-compacts
    past FLEET_COMPACT_FRAMES (default 64) / FLEET_COMPACT_BYTES (default 1MB).
    Mobile/reduced-motion/alt mode is inherited from the state sidecar (or
    FLEET_MOBILE/FLEET_REDUCED_MOTION) unless overridden here. Reduced-motion
    and PNG boards never stack: the update re-renders one static frame."""
    try:
        validate_spec(spec)
    except SystemExit as e:  # bad cell/spec: red error board, never stale green
        render_error(gif_path, e, mobile=bool(mobile) or bool(_env_flag("FLEET_MOBILE")),
                     width=width if mobile else None, alt=bool(alt))
        raise
    if status not in STATUSES: raise SystemExit(f"error: unknown status {status!r}")
    if wire not in {c["wire"] for _, cells in rows_of(spec) for c in cells}:
        raise SystemExit(f"unknown wire {wire!r}; known: "
                         f"{' '.join(sorted(c['wire'] for _, cs in rows_of(spec) for c in cs))}")
    if metric and (len(metric) > 128 or any(ord(ch) < 32 for ch in metric)):
        raise SystemExit("error: metric too long / control chars")
    if width is not None and mobile is None:
        mobile = True
    if mobile:
        width = _check_mobile_width(width)
    try:
        lock = _lock(gif_path, timeout=float(os.environ.get("FLEET_LOCK_TIMEOUT", "10")))
    except TimeoutError:
        # Spool flock serializes concurrent spool appends (D1 pattern,
        # docs/STRESS.md); this spool has no drainer yet, so the row
        # waits in the file for manual replay -- never dropped.
        lfd = os.open(gif_path + ".spool.lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            try: fcntl.flock(lfd, fcntl.LOCK_EX)
            except OSError: pass
            with open(gif_path + ".spool.jsonl", "a") as fh:
                fh.write(json.dumps({"wire": wire, "status": status, "metric": metric,
                                     "seq": seq, "ts": int(time.time())}) + "\n")
                fh.flush(); os.fsync(fh.fileno())
        finally:
            os.close(lfd)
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
        mobile = _resolve_flag(mobile, state.get("_mobile"), "FLEET_MOBILE")
        reduced = _resolve_flag(reduced_motion, state.get("_reduced_motion"),
                                "FLEET_REDUCED_MOTION")
        alt = _resolve_flag(alt, state.get("_alt"), "FLEET_ALT",
                            default=str(gif_path).lower().endswith(".png"))
        if mobile and width is None:
            width = state.get("_width")
        if mobile:
            width = _check_mobile_width(width)
        # mode switch vs the board on disk: partial frames would land wrong
        if bool(state.get("_mobile")) != mobile or \
                (mobile and state.get("_width") not in (None, width)):
            state["_stack"] = 10**9
        state["_mobile"], state["_reduced_motion"], state["_alt"] = mobile, reduced, alt
        state["_width"] = width if mobile else None
        state[wire] = {"status": status, **({"metric": metric} if metric else {})}
        state["_as_of"] = int(time.time()); state["_stack"] = state.get("_stack", 0) + 1
        spec2 = apply_state(json.loads(json.dumps(spec)), state)
        validate_spec(spec2)
        spec2["_as_of"] = state["_as_of"]; spec2["_errors"] = state_errors
        geo = _geometry(spec2, mobile, width)
        w, pos = geo["w"], geo["pos"]
        if wire not in pos:
            raise SystemExit(f"unknown wire {wire!r}; known: {' '.join(sorted(pos))}")
        max_frames = int(os.environ.get("FLEET_COMPACT_FRAMES", "64"))
        max_bytes = int(os.environ.get("FLEET_COMPACT_BYTES", "1048576"))
        raw = open(gif_path, "rb").read() if os.path.exists(gif_path) else b""
        if reduced or str(gif_path).lower().endswith(".png"):
            state["_stack"] = 0
            _atomic_write(state_path, json.dumps(state).encode())
            render(spec, gif_path, _locked=True, mobile=mobile, width=width,
                   reduced_motion=reduced, alt=alt)
            print("reduced-motion: single-frame re-render (no stacked frames)")
            return os.path.getsize(gif_path)
        if (not raw or raw[-1:] != b";" or state["_stack"] > max_frames
                or len(raw) > max_bytes):
            # auto-compact (also recovers missing/corrupt base): clean base frame
            state["_stack"] = 0
            _atomic_write(state_path, json.dumps(state).encode())
            render(spec, gif_path, _locked=True, mobile=mobile, width=width,
                   reduced_motion=reduced, alt=alt)
            print(f"auto-compact: stack reset (>{max_frames} frames or >{max_bytes}B or bad base)")
            return os.path.getsize(gif_path)
        cell = next(c for _, cells in rows_of(spec2) for c in cells if c["wire"] == wire)
        palette_img = reserved_palette()  # base was rendered with same reserved palette
        strip_h = max(1, geo["header_h"] - 4)
        strip = Image.new("RGB", (w, strip_h), BG)
        draw_header(ImageDraw.Draw(strip), spec2, w, mobile=mobile)
        # mobile header is full-width triage: patch all of it, never a slice
        patch_w = w if mobile else min(w, 380)
        patch = strip.crop((w - patch_w, 0, w, strip_h))
        cell_img = Image.new("RGB", (geo["cell_w"] + 1, geo["cell_h"] + 1), BG)
        draw_cell(ImageDraw.Draw(cell_img), 0, 0, cell,
                  geo["cell_w"], geo["cell_h"], large=mobile)
        frames = _partial_frame(patch.quantize(palette=palette_img, dither=Image.NONE), w - patch_w, 0) \
            + _partial_frame(cell_img.quantize(palette=palette_img, dither=Image.NONE), *pos[wire])
        _atomic_write(gif_path, raw[:-1] + frames + b";")
        _atomic_write(state_path, json.dumps(state).encode())
        if alt:  # alt sidecars must never describe the previous state
            write_alt(spec2, gif_path)
        else:  # --no-alt: delete, never leave stale alt behind
            _remove_alt(gif_path)
        return len(frames)
    finally:
        lock.close()


def render(spec, out, _locked=False, mobile=None, width=None,
           reduced_motion=None, alt=None):
    """Render the base frame. mobile/reduced_motion/alt=None resolves
    environment first, then the state sidecar, then desktop/animated/
    no-alt (explicit arguments beat both). A .png out defaults to alt
    sidecars; explicit alt=False deletes sidecars and embeds no alt.
    Returns ((w, h), counts, bytes) as before."""
    if width is not None and mobile is None:
        mobile = True
    if mobile:
        width = _check_mobile_width(width)  # bad arg: never clobber the board
    lock = None if _locked else _lock(out)
    try:
        state_path = out + ".state.json"
        st, state_errors = _load_state(state_path)
        mobile = _resolve_flag(mobile, st.get("_mobile"), "FLEET_MOBILE")
        reduced = _resolve_flag(reduced_motion, st.get("_reduced_motion"),
                                "FLEET_REDUCED_MOTION")
        alt = _resolve_flag(alt, st.get("_alt"), "FLEET_ALT",
                            default=str(out).lower().endswith(".png"))
        if mobile and width is None:
            width = st.get("_width")
        if mobile:
            width = _check_mobile_width(width)
        try:
            validate_spec(spec)
        except SystemExit as e:
            render_error(out, e, mobile=mobile, width=width, alt=alt); raise
        if "_theme" in st and "--theme" not in sys.argv and not os.environ.get("FLEET_THEME") and not spec.get("theme"):
            apply_theme(st["_theme"])
        spec = apply_state(json.loads(json.dumps(spec)), st)
        try: validate_spec(spec)
        except SystemExit as e:
            render_error(out, e, mobile=mobile, width=width, alt=alt); raise
        spec["_as_of"] = st.get("_as_of", int(time.time())); spec["_errors"] = state_errors
        img, counts = render_base(spec, mobile=mobile, width=width)
        nbytes = _write_image(img, out, spec=spec, alt=alt, reduced=reduced)
        st["_theme"] = THEME; st.setdefault("_stack", 0)
        st["_mobile"], st["_reduced_motion"], st["_alt"] = mobile, reduced, alt
        st["_width"] = width if mobile else None
        _atomic_write(state_path, json.dumps(st).encode())
        return img.size, counts, nbytes
    finally:
        if lock: lock.close()


def render_reduced_motion(spec, out, mobile=None, width=None):
    """Single-frame GIF/PNG board + alt sidecars; updates stay single-frame."""
    return render(spec, out, mobile=mobile, width=width,
                  reduced_motion=True, alt=True)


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


def _pop_flags(argv):
    """--mobile/--desktop --width N --reduced-motion/--motion --alt/--no-alt
    --static (= reduced-motion + alt). Returns (kwargs, remaining argv)."""
    kw, rest, i = {}, [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--mobile": kw["mobile"] = True
        elif a == "--desktop": kw["mobile"] = False
        elif a == "--reduced-motion": kw["reduced_motion"] = True
        elif a == "--motion": kw["reduced_motion"] = False
        elif a == "--alt": kw["alt"] = True
        elif a == "--no-alt": kw["alt"] = False
        elif a == "--static": kw["reduced_motion"] = True; kw["alt"] = True
        elif a == "--width":
            i += 1
            if i >= len(argv): raise SystemExit("error: --width needs a value")
            try: kw["width"] = int(argv[i])
            except ValueError: raise SystemExit(f"error: --width {argv[i]!r} not an integer")
        else: rest.append(a)
        i += 1
    return kw, rest


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--theme" in argv:
        i = argv.index("--theme"); apply_theme(argv[i + 1]); del argv[i:i + 2]
    cmd = argv[0] if argv else "demo"
    kw, argv = _pop_flags(argv[1:])
    if cmd == "demo":
        demo()
    elif cmd == "render":
        spec = json.load(open(argv[0])); apply_theme(spec.get("theme")) if "--theme" not in sys.argv and spec.get("theme") else None
        print(render(spec, argv[1], **kw))
    elif cmd == "update":
        spec = json.load(open(argv[0])); apply_theme(spec.get("theme")) if "--theme" not in sys.argv and spec.get("theme") else None
        wire, status, metric = parse_wire(argv[2])
        print(f"+{stack_update(spec, argv[1], wire, status, metric, **kw)}B")
    elif cmd == "export":  # static PNG + alt sidecars, no state sidecar
        spec = json.load(open(argv[0])); apply_theme(spec.get("theme")) if "--theme" not in sys.argv and spec.get("theme") else None
        kw.pop("reduced_motion", None); kw.pop("alt", None)
        print(export_static(spec, argv[1], mobile=kw.get("mobile"),
                            width=kw.get("width")))
    elif cmd == "alt":
        spec = json.load(open(argv[0])); apply_theme(spec.get("theme")) if "--theme" not in sys.argv and spec.get("theme") else None
        if len(argv) > 1:
            print(write_alt(spec, argv[1]))
        else:
            print(alt_text(spec), end="")
    else:
        raise SystemExit(__doc__)
