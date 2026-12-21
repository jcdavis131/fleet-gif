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
  python3 arch_fleet.py render --mobile [--width 400] [--reduced-motion] [--alt] [--out board.gif]
  python3 arch_fleet.py export [--mobile] [--out board.png]  # static PNG + .alt.txt/.alt.json
  python3 arch_fleet.py alt                        # print alt text (triage first)
Mobile = vertical, <=480px, large text, full-word triage header. Reduced
motion = one steady frame (no working pulse, no needs_human flash).
Decision banner: a latest check-in may carry "decision" (the plain-words
question) and "cod" (cost of delay, $/hr, number or "$50/hr" string).
The top open decision renders as a steady top banner on frame 0,
"DECIDE FIRST: lane — question ($50/hr self-reported)", desktop and
mobile alike. Cod is a self-reported claim: labelled as such and
capped at COD_CAP_PER_HOUR for ranking/display. Fresh, evidenced
asks outrank stale/future-dated or bare claims whatever cod they
assert; a stale-only ask still banners, prefixed STALE. An expired
decision (expires_ts in the past) never banners.
No decision/cod fields -> no banner, byte-identical board and alt text.
Micro wire is untouched; this is human-board only.
Env: FLEET_MOBILE=1, FLEET_REDUCED_MOTION=1, FLEET_ALT=1 (explicit flags
beat env). Alt sidecars: <out>.alt.txt/.alt.json (board.gif.alt.txt,
so board.gif/board.png never collide). See docs/ACCESSIBILITY.md.

Micro wire (v2, codec.py grammar): <wire> <status> [metric] [next-wire]
  status: working|done|blocked|fail|?   (fail -> failed, ? -> needs_human)
Example: ov fail 79 ca   = spec-v3 gate failed at 79, next is cascade.
"""
import json, math, os, re, sys, time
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

HERE = os.path.dirname(os.path.abspath(__file__))
def _clean_text(value, limit=500):
    """Single-line display text: no newline/control/bidi injection into alt
    text, PNG Description, GIF comments, or the drawn board."""
    text = str(value)
    text = "".join(ch if ch.isprintable() and ch not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff" else " " for ch in text)
    text = " ".join(text.split())
    text = text.replace("<", "(").replace(">", ")").replace('"', "'")
    return text[:limit].rstrip()


def _validate_map(m):
    """Explicit shape checks (not assert: -O must not disable them).
    Any bad cell raises; the caller renders a red FAIL-VISIBLE board."""
    if not isinstance(m, dict) or not isinstance(m.get("stages"), list) or not m["stages"]:
        raise ValueError("map has no stages")
    if "title" in m and not isinstance(m["title"], str):
        raise ValueError("map title not a string")
    wires, lanes = set(), set()
    for st in m["stages"]:
        if not isinstance(st, dict) or not isinstance(st.get("stage"), str) \
                or not st["stage"].strip() or not isinstance(st.get("cells"), list) \
                or not st["cells"]:
            raise ValueError(f"bad stage {st!r}")
        for c in st["cells"]:
            if not isinstance(c, dict):
                raise ValueError(f"bad cell (not an object): {c!r}")
            for k in ("wire", "lane", "component", "status"):
                if not c.get(k) or not isinstance(c[k], str):
                    raise ValueError(f"cell missing/not-string {k}: {c!r}")
            if not re.fullmatch(r"[A-Za-z0-9._/-]{1,64}", c["wire"]):
                raise ValueError(f"bad wire {c['wire']!r}")
            if c["wire"] in wires:
                raise ValueError(f"duplicate wire {c['wire']!r}")
            if c["lane"] in lanes:
                raise ValueError(f"duplicate lane {c['lane']!r} (collision)")
            wires.add(c["wire"]); lanes.add(c["lane"])
            for k in ("metric", "bar"):
                v = c.get(k)
                if v is not None and not (isinstance(v, (str, int, float))
                                          and not isinstance(v, bool)):
                    raise ValueError(f"cell {k} not text/number: {c!r}")
            if c["status"] not in ("working", "done", "blocked",
                                   "needs_human", "failed", "stalled", "expired"):
                raise ValueError(f"unknown status {c['status']!r}")
    return m


try:
    MAP = _validate_map(json.load(open(os.environ.get(
        "FLEET_ARCH_MAP", os.path.join(HERE, "examples", "arch-map.json")))))
    MAP_ERROR = 0
except Exception as e:
    MAP_ERROR = 1
    MAP = {"title": "ERROR - BAD MAP", "stages": [{"stage": "ERROR", "cells": [
        {"wire": "err", "lane": "error", "component": "FAIL-VISIBLE",
         "metric": _clean_text(e, 60), "bar": "fix arch map", "status": "failed"}]}]}
CHECKINS = os.environ.get("FLEET_CHECKINS", os.path.join(HERE, "checkins.jsonl"))

import theme as _theme
THEME = _theme.load(); COLORS = _theme.colors(THEME)
BG, INK, MUTED = COLORS["bg"], COLORS["ink"], COLORS["muted"]
_l = THEME["layout"]
CELL_W, CELL_H, GAP, LABEL_W = _l["cell_w"], _l["cell_h"] + 4, _l["gap"], _l["label_w"]
HEADER_H = _l["header_h"] + 2 if THEME["header"].get("show", True) else 4
WIRE_STATUS = {"working": "working", "done": "done", "blocked": "blocked",
               "fail": "failed", "failed": "failed", "?": "needs_human",
               "needs_human": "needs_human", "needs-human": "needs_human", "expired": "expired"}
# Banner anti-gaming (panel K4), mirroring decision.py: self-reported
# cod is capped and labelled; a check-in older than the board's stale
# threshold (or future-dated / undated) is demoted and labelled STALE.
COD_CAP_PER_HOUR = 1000.0
BANNER_STALE_AFTER = 3600


def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for base in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
                 "/Library/Fonts", "C:/Windows/Fonts"):
        path = os.path.join(base, name)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    try:  # Pillow >= 10.1: sized fallback (macOS has no DejaVu in these paths)
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


ERRORS = 0
STALE = 0
LAST_TS = 0
LATEST = {}
def latest_checkins(now=None):
    global ERRORS, STALE, LAST_TS, LATEST
    ERRORS = MAP_ERROR; STALE = 0; LAST_TS = 0; LATEST = {}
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
            assert isinstance(r, dict) and isinstance(r["lane"], str) and r["lane"] \
                and isinstance(r["agent"], str) and r["agent"]
            assert r["status"] in ("working","done","blocked","needs_human","failed","expired")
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
    if latest:
        LAST_TS = max(int(r["ts"]) for r in latest.values())
    if seen == 0 or not latest:
        ERRORS += 1  # empty SSOT never renders doc statuses green
    elif now - LAST_TS > 3600:
        STALE = 1; ERRORS += 1
    LATEST = latest
    return latest


def _parse_cod(value):
    """Cost of delay $/hr: number, or string like "$1,250/hr". Anything
    else (bool, NaN/inf, negative, prose) is no cod, never a crash."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip().lower().removesuffix("/hr").removesuffix("/hour")
        value = value.strip().lstrip("$").replace(",", "").strip()
        if not value:
            return None
    try:
        cod = float(value)
    except (TypeError, ValueError):
        return None
    return cod if math.isfinite(cod) and cod >= 0 else None


def _row_num(row, *fields):
    for f in fields:
        v = row.get(f) if isinstance(row, dict) else None
        if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
            v = float(v)  # check-in ts/seq may arrive as digit strings
        if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and math.isfinite(v):
            return float(v)
    return None


def _has_evidence(*values):
    for v in values:
        if isinstance(v, str) and v.strip():
            return True
        if isinstance(v, list) and any(
                isinstance(e, str) and e.strip() for e in v):
            return True
    return False


def _decision_of(row, now=None):
    """One check-in's open decision, or None. "decision" is the question
    in plain words (or {"question": ..., "cod": ..., "evidence": [...],
    "expires_ts": ...}); "cod" alone falls back to the note. A done
    lane's decision is closed, and an expired decision never banners.
    Cod is self-reported: capped at COD_CAP_PER_HOUR and labelled.
    A stale/future-dated/undated check-in is demoted and its banner
    is prefixed STALE, so an old claim cannot silently hold the top
    slot while other lanes move on (panel K4)."""
    if not isinstance(row, dict) or row.get("status") == "done":
        return None
    now = int(time.time()) if now is None else int(now)
    raw, cod_reported = row.get("decision"), _parse_cod(row.get("cod"))
    question, evidence, expires = "", _has_evidence(row.get("evidence")), \
        _row_num(row, "expires_ts")
    if isinstance(raw, dict):
        question = raw.get("question") or raw.get("text") or raw.get("ask") or ""
        if cod_reported is None:
            cod_reported = _parse_cod(raw.get("cod"))
        evidence = evidence or _has_evidence(raw.get("evidence"))
        if expires is None:
            expires = _row_num(raw, "expires_ts")
    elif isinstance(raw, str):
        question = raw
    if expires is not None and now >= expires:
        return None  # expired ask: re-propose, never banner stale
    question = _clean_text(question, 200) if isinstance(question, str) else ""
    if not question and cod_reported is None:
        return None
    if not question:
        question = _clean_text(row.get("note") or "", 200) or "decision needed"
    lane = _clean_text(row.get("lane", ""), 64)
    ts = _row_num(row, "ts")
    stale = ts is None or ts <= 0 or now - ts > BANNER_STALE_AFTER \
        or ts > now + 300
    cod = min(cod_reported, COD_CAP_PER_HOUR) \
        if cod_reported is not None else None
    cod_capped = cod_reported is not None and cod_reported > COD_CAP_PER_HOUR
    text = f"{'STALE ' if stale else ''}DECIDE FIRST: {lane} — {question}"
    if cod is not None:
        label = f"${cod:,.0f}" if cod == int(cod) else f"${cod:,.2f}"
        text += f" ({label}{'+' if cod_capped else ''}/hr self-reported" \
                + (", capped)" if cod_capped else ")")
    seq = _row_num(row, "seq")
    return {"lane": lane, "question": question,
            "cod": (int(cod) if cod is not None and cod == int(cod) else cod),
            "cod_reported": (int(cod_reported) if cod_reported is not None
                             and cod_reported == int(cod_reported)
                             else cod_reported),
            "cod_capped": cod_capped,
            "cod_source": "self-reported" if cod is not None else None,
            "evidence_present": evidence,
            "expires_ts": int(expires) if expires else None,
            "stale": stale,
            "age_seconds": int(now - ts) if ts and ts <= now else None,
            "status": row.get("status"), "text": text,
            # Fresh beats stale, evidenced beats bare, then capped cod,
            # then needs_human, then newest. An inflated bare/stale
            # claim cannot leapfrog a fresh evidenced ask.
            "_rank": (not stale, evidence, cod is not None, cod or 0.0,
                      {"needs_human": 3, "blocked": 2, "failed": 1}.get(
                          row.get("status"), 0),
                      int(ts or 0), int(seq or 0))}


def top_decision(rows=None, now=None):
    """Top open decision among latest check-ins: fresh before stale,
    evidenced before bare, then capped self-reported cod, then
    needs_human, then newest; lane A-Z breaks exact ties.
    Latest-per-lane input means a newer check-in without
    decision/cod clears the banner."""
    rows = LATEST.values() if rows is None else rows
    cands = [d for d in (_decision_of(r, now) for r in sorted(
        rows, key=lambda r: str(r.get("lane", ""))
        if isinstance(r, dict) else "")) if d]
    if not cands:
        return None
    best = max(cands, key=lambda d: d["_rank"])
    return {k: v for k, v in best.items() if k != "_rank"}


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


# --- mobile + accessibility (mirrors flowchart.py; kept local so this file
# stays standalone when copied without flowchart.py) -------------------------
TRIAGE_ORDER = ("needs_human", "failed", "blocked", "stalled", "expired", "working", "done")
TRIAGE_LABELS = {"needs_human": "NEEDS YOU", "failed": "FAILED", "blocked": "BLOCKED",
                 "stalled": "STALLED", "expired": "EXPIRED", "working": "WORKING", "done": "DONE"}
MOBILE_MIN_W, MOBILE_MAX_W, MOBILE_DEFAULT_W = 280, 480, 400
MOBILE_MARGIN, MOBILE_CELL_H, MOBILE_GAP = 12, 80, 8
MOBILE_STAGE_H, MOBILE_FOOTER_H = 28, 46
# Legibility floor at <=480px: no mobile text under 13px, bar/wire
# bold 14 (v0.4; was bar/wire 13, stamp/legend 12).
MOBILE_FONTS = {"title": 18, "triage": 16, "stage": 15, "component": 17,
                "metric": 15, "bar": 14, "wire": 14, "stamp": 13,
                "legend": 13}


def _ink_on(col):
    def lum(c):
        f = lambda v: (v/255/12.92 if v/255 <= 0.03928 else ((v/255+0.055)/1.055)**2.4)
        return 0.2126*f(c[0]) + 0.7152*f(c[1]) + 0.0722*f(c[2])
    L = lum(col)
    return (0, 0, 0) if (L + 0.05) / 0.05 >= 1.05 / (L + 0.05) else (255, 255, 255)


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


def _resolve_flag(value, env_name, default=False):
    if value is not None:
        return bool(value)
    env = _env_flag(env_name)
    return default if env is None else env


def _fit(d, text, fnt, max_w):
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
    if len(lines) == max_lines:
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


def _atomic_write(path, data):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "wb") as fh:
        fh.write(data); fh.flush(); os.fsync(fh.fileno())
    os.replace(tmp, path)


def _decision_banner(snap, width, mobile=False):
    """(lines, height, font size, margin, line height) for the top banner.
    No decision -> height 0 and every existing pixel stays put. Mobile
    text is 16px bold (triage size), wrapped, never shrunk to fit."""
    dec = snap.get("decision") if isinstance(snap, dict) else None
    size, margin = (16, MOBILE_MARGIN) if mobile else (15, 10)
    line_h = 21 if mobile else 20
    if not dec:
        return [], 0, size, margin, line_h
    d = ImageDraw.Draw(Image.new("RGB", (width, 8)))
    lines = _wrap(d, dec["text"], font(size, True), width - 2 * margin,
                  max_lines=5 if mobile else 3)
    return lines, 8 + len(lines) * line_h + 6 + 4, size, margin, line_h


def _draw_decision_banner(d, snap, width, mobile=False):
    """Steady banner (same on frame 0 and the pulse frame; decisions do
    not flash). Returns its height so the board below shifts by that."""
    lines, height, size, margin, line_h = _decision_banner(snap, width, mobile)
    if not lines:
        return 0
    fill = COLORS["needs_human"]
    d.rectangle([0, 0, width, height - 4], fill=fill)
    for j, line in enumerate(lines):
        d.text((margin, 8 + j * line_h), line,
               font=font(size, True), fill=_ink_on(fill))
    return height


def _snapshot():
    """One consistent board state: stages/counts/errors/stale captured together
    so image, header and alt text can never describe different moments."""
    stages, counts = resolved_cells()  # also refreshes LATEST
    return {"title": MAP.get("title", "PIPELINE BOARD"), "stages": stages,
            "decision": top_decision(),
            "counts": counts, "errors": ERRORS, "stale": bool(STALE),
            "as_of": LAST_TS or None,  # unknown, never fabricated as now
            "doc_only": any(c.get("doc_only") for _, cs in stages for c in cs)}


def _health(snap):
    counts = snap["counts"]
    if snap["errors"] or not counts or counts.get("needs_human") or counts.get("failed"):
        return COLORS["header_alert"], "ALERT"
    if counts.get("blocked") or counts.get("stalled") or counts.get("expired") or snap["doc_only"]:
        return COLORS["header_warn"], "WARN"
    return COLORS["header_ok"], "OK"


def _stamp(snap, health):
    when = (time.strftime("as of %H:%MZ", time.gmtime(snap["as_of"]))
            if snap["as_of"] else "as of unknown")
    s = when + f" - {health}"
    if snap["errors"]:
        s += f" ERRORS={snap['errors']}" + (" STALE" if snap["stale"] else "")
    return s


def alt_json(snap=None):
    snap = _snapshot() if snap is None else snap
    _, health = _health(snap)
    counts = {s: snap["counts"].get(s, 0) for s in TRIAGE_ORDER}
    stages, attention = [], []
    for stage, cells in snap["stages"]:
        out_cells = []
        for c in cells:
            cell = {"wire": _clean_text(c["wire"], 64),
                    "lane": _clean_text(c.get("lane", ""), 64),
                    "component": _clean_text(c["component"], 200),
                    "status": c["status"],
                    "metric": _clean_text(c.get("metric", "") or "", 500),
                    "bar": _clean_text(c.get("bar", "") or "", 500),
                    "source": "live" if c.get("live")
                              else _clean_text(c.get("source", "map"), 64),
                    "doc_only": bool(c.get("doc_only"))}
            out_cells.append(cell)
            if c["status"] in TRIAGE_ORDER[:4]:
                attention.append({"stage": _clean_text(stage, 200), **cell})
        stages.append({"stage": _clean_text(stage, 200), "cells": out_cells})
    attention.sort(key=lambda c: TRIAGE_ORDER.index(c["status"]))
    data = {"title": _clean_text(snap["title"], 300), "health": health.lower(),
            "stale": snap["stale"] or not snap["as_of"], "errors": snap["errors"],
            "as_of": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(snap["as_of"]))
                      if snap["as_of"] else None),
            "triage": [{"status": s, "label": TRIAGE_LABELS[s], "count": counts[s]}
                       for s in TRIAGE_ORDER],
            "counts": counts, "attention": attention, "stages": stages,
            "legend": {s: _clean_text(THEME["glyphs"].get(s, "?"), 8)
                       for s in TRIAGE_ORDER},
            "reading_order": "triage header, then stages top to bottom, cells in order"}
    if snap.get("decision"):  # absent decision: alt bytes unchanged
        data["decision"] = snap["decision"]
        data["reading_order"] = ("decision banner, " + data["reading_order"])
    triage = ", ".join(f"{t['label']} {t['count']}" for t in data["triage"])
    lines = [str(data["title"])]
    if snap.get("decision"):
        lines.append(snap["decision"]["text"])
    lines += [
             f"Triage: {triage}. Health: {data['health']}. "
             + (f"As of {data['as_of']}." if data["as_of"] else "As of unknown.")
             + (" STALE/ERROR: do not trust as current."
                if data["stale"] or data["errors"] else "")]
    if attention:
        lines.append("Needs attention first:")
        for c in attention:
            lines.append(f"- {c['component']} [{c['wire']}] {c['status']}"
                         + (f": {c['metric']}" if c["metric"] else "")
                         + (f"; {c['bar']}" if c["bar"] else "")
                         + f" (stage {c['stage']}, lane {c['lane']}, {c['source']})")
    else:
        lines.append("Needs attention first: none.")
    lines.append("Stages in reading order:")
    for st in stages:
        lines.append(f"{st['stage']}:")
        for c in st["cells"]:
            lines.append(f"- {c['component']} [{c['wire']}] {c['status']}"
                         + (f": {c['metric']}" if c["metric"] else "")
                         + (f"; {c['bar']}" if c["bar"] else "")
                         + f" (lane {c['lane']}, {c['source']}"
                         + (", doc-only, not live" if c["doc_only"] else "") + ")")
    _words = {"needs_human": "needs you", "failed": "failed",
              "blocked": "blocked", "working": "working", "done": "done",
              "stalled": "stale", "expired": "expired"}
    lines.append("Legend: " + ", ".join(
        f"{g} means {_words.get(s, s)}" for s, g in data["legend"].items())
        + ". Status is also written in words on every cell; color is never the only signal.")
    data["alt_text"] = "\n".join(lines) + "\n"
    return data


def alt_text(snap=None):
    return alt_json(snap)["alt_text"]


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
    """Delete alt sidecars (incl. pre-rename root-named ones): --no-alt
    must not leave stale alt describing a previous state."""
    for path in alt_paths(out) + _legacy_alt_paths(out):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def write_alt(out, snap=None, data=None):
    data = alt_json(snap) if data is None else data
    txt_path, json_path = alt_paths(out)
    _atomic_write(txt_path, data["alt_text"].encode())
    _atomic_write(json_path, (json.dumps(data, indent=1) + "\n").encode())
    for path in _legacy_alt_paths(out):
        if path not in (txt_path, json_path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
    return txt_path, json_path


def _mobile_header(snap, w):
    d = ImageDraw.Draw(Image.new("RGB", (w, 8)))
    col, health = _health(snap)
    max_w = w - 2 * MOBILE_MARGIN
    title_lines = _wrap(d, snap["title"], font(MOBILE_FONTS["title"], True),
                        max_w, max_lines=3)  # narrow titles wrap, not truncate
    triage_lines = _pack(d, [f"{TRIAGE_LABELS[s]} {snap['counts'].get(s, 0)}"
                             for s in TRIAGE_ORDER],
                         font(MOBILE_FONTS["triage"], True), max_w)
    header_h = 8 + len(title_lines) * 22 + 4 + len(triage_lines) * 20 + 4 + 16 + 8 + 4
    return {"color": col, "health": health, "title_lines": title_lines,
            "triage_lines": triage_lines, "header_h": header_h}


def layout_mobile(snap=None, width=None):
    """Vertical layout: one full-width cell per row, stage band above its cells.
    Returns (w, h, pos-by-wire)."""
    snap = _snapshot() if snap is None else snap
    w = _check_mobile_width(width)
    y = _decision_banner(snap, w, mobile=True)[1] \
        + _mobile_header(snap, w)["header_h"]
    pos = {}
    for _, cells in snap["stages"]:
        y += MOBILE_STAGE_H
        for c in cells:
            pos[c["wire"]] = (MOBILE_MARGIN, y)
            y += _mobile_cell_h(w) + MOBILE_GAP
    return w, y + MOBILE_FOOTER_H, pos


def _fit_wire(d, glyph, wire, label, fnt, max_w):
    """Glyph + wire + status word fitted to max_w: a 64-char wire truncates
    with an ellipsis, the status word always survives."""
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


def _draw_cell(d, x, y, c, cw, ch, large=False, frame=0):
    col = COLORS.get(c["status"], COLORS["failed"])
    if frame:  # animated frame only; frame 0 / reduced-motion is steady
        if c["status"] == "working":
            col = tuple(int(v * 0.82) for v in col)
        if c["status"] == "needs_human":
            col = (245, 245, 245)
    ink = _ink_on(col)
    d.rounded_rectangle([x, y, x + cw, y + ch], 7, fill=col)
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
    if large:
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
        d.text((x + 8, y + 22), _fit(d, _clean_text(c.get("metric", "") or ""),
                                     font(13, True), cw - 16),
               font=font(13, True), fill=ink)
        d.text((x + 8, y + 40), _fit(d, _clean_text(c.get("bar", "") or ""), font(10),
                                     cw - 24 - wire_w), font=font(10), fill=ink)
        d.text((x + cw - 8 - wire_w, y + 40), wire, font=f_wire, fill=ink)


def _palette_img():
    pal_cols = []
    for k in ("bg","ink","muted","arrow","border","working","done","blocked","failed","needs_human","stalled","pulse",
              "header_ok","header_warn","header_alert"):
        if COLORS[k] not in pal_cols: pal_cols.append(COLORS[k])
    pal = (pal_cols + [(i, i, i) for i in range(0, 256, 2)])[:256]
    pal += [(0, 0, 0)] * (256 - len(pal))
    pimg = Image.new("P", (1, 1)); pimg.putpalette([v for c in pal for v in c])
    return pimg


def render(out_paths, mobile=None, width=None, reduced_motion=None, alt=None):
    """Render the board. Default: desktop 2-frame GIF (steady frame 0, pulse/
    flash frame 1). mobile/reduced_motion/alt=None resolves from
    FLEET_MOBILE/FLEET_REDUCED_MOTION/FLEET_ALT. A .png out is static PNG +
    alt sidecars. Returns (width, height, counts) as before."""
    if width is not None and mobile is None:
        mobile = True
    mobile = _resolve_flag(mobile, "FLEET_MOBILE")
    reduced = _resolve_flag(reduced_motion, "FLEET_REDUCED_MOTION")
    # alt stays None here: default is per-output (.png -> alt, .gif -> env/off),
    # explicit alt=False must win even for PNG (delete sidecars, embed none)
    alt_env = _env_flag("FLEET_ALT")
    if mobile:
        width = _check_mobile_width(width)
    elif width is not None:
        raise SystemExit("error: width only applies to mobile mode (--mobile)")
    snap = _snapshot()
    stages, counts = snap["stages"], snap["counts"]
    header, health = _health(snap)
    ink = _ink_on(header)  # never white-on-yellow: ink follows header luminance
    if mobile:
        width, height, pos = layout_mobile(snap, width)  # incl. banner
        header_h = _mobile_header(snap, width)["header_h"]
    else:
        cols = max(len(c) for _, c in stages)
        width = LABEL_W + cols * (CELL_W + GAP) + GAP
        height = _decision_banner(snap, width)[1] + HEADER_H \
            + len(stages) * (CELL_H + GAP) + GAP + 22
        header_h = HEADER_H
    frames = []
    for frame in range(1 if reduced else 2):
        img = Image.new("RGB", (width, height), BG)
        d = ImageDraw.Draw(img)
        top = _draw_decision_banner(d, snap, width, mobile=mobile)
        if mobile:
            hdr = _mobile_header(snap, width)
            d.rectangle([0, top, width, top + header_h - 4], fill=header)
            y = 8 + top
            for line in hdr["title_lines"]:
                d.text((MOBILE_MARGIN, y), line,
                       font=font(MOBILE_FONTS["title"], True), fill=ink)
                y += 22
            y += 4
            for line in hdr["triage_lines"]:
                d.text((MOBILE_MARGIN, y), line,
                       font=font(MOBILE_FONTS["triage"], True), fill=ink)
                y += 20
            d.text((MOBILE_MARGIN, y + 4), _stamp(snap, health),
                   font=font(MOBILE_FONTS["stamp"], True), fill=ink)
            y = header_h + top
            cell_w = width - 2 * MOBILE_MARGIN
            for stage, cells in stages:
                d.text((MOBILE_MARGIN, y + 4),
                       _fit(d, _clean_text(stage), font(MOBILE_FONTS["stage"], True), cell_w),
                       font=font(MOBILE_FONTS["stage"], True), fill=INK)
                d.line([MOBILE_MARGIN, y + MOBILE_STAGE_H - 3, width - MOBILE_MARGIN,
                        y + MOBILE_STAGE_H - 3], fill=COLORS["arrow"], width=2)
                y += MOBILE_STAGE_H
                for c in cells:
                    _draw_cell(d, MOBILE_MARGIN, y, c, cell_w, _mobile_cell_h(width),
                               large=True, frame=frame)
                    y += _mobile_cell_h(width) + MOBILE_GAP
            legend = " ".join(f"{THEME['glyphs'].get(s,'?')}={s}" for s in TRIAGE_ORDER)
            for j, line in enumerate(_pack(d, legend.split(), font(MOBILE_FONTS["legend"], True), cell_w)):
                d.text((MOBILE_MARGIN, y + 2 + j * 18), line, font=font(MOBILE_FONTS["legend"], True), fill=INK)
        else:
            d.rectangle([0, top, width, top + HEADER_H - 4], fill=header)
            _labs = (("needs_human","NEEDS YOU"),("failed","FAILED"),("blocked","BLOCKED"),
                     ("working","WORKING"),("done","DONE")) if width >= 720 else \
                    (("needs_human","!"),("failed","F"),("blocked","B"),("working","W"),("done","D"))
            rollup = "  ".join(f"{lab}{counts.get(s,0)}" if len(lab)==1 else f"{lab} {counts.get(s,0)}"
                               for s, lab in _labs)
            f_roll = font(13, True)
            for _sz in (13, 12, 11, 10, 9):
                f_roll = font(_sz, True)
                if d.textlength(rollup, font=f_roll) <= width - 20:
                    break
            rollup = _fit(d, rollup, f_roll, width - 20)
            roll_w = d.textlength(rollup, font=f_roll)
            d.text((width - 10 - roll_w, 8 + top), rollup, font=f_roll, fill=ink)
            title = _clean_text(snap["title"])
            f_title = font(17, True)
            for size in (17, 16, 15, 14, 13):
                f_title = font(size, True)
                if d.textlength(title, font=f_title) <= width - 30 - roll_w:
                    break
            d.text((10, 5 + top), _fit(d, title, f_title, width - 30 - roll_w),
                   font=f_title, fill=ink)
            d.text((10, top + HEADER_H - 15), _stamp(snap, health),
                   font=font(10, True), fill=ink)
            y = HEADER_H + top
            for stage, cells in stages:
                d.text((8, y + CELL_H // 2 - 8),
                       _fit(d, _clean_text(stage), font(13, True), LABEL_W - 12),
                       font=font(13, True), fill=MUTED)
                for i, c in enumerate(cells):
                    x = LABEL_W + i * (CELL_W + GAP)
                    _draw_cell(d, x, y, c, CELL_W, CELL_H, frame=frame)
                y += CELL_H + GAP
            footer = (" ".join(f"{g}={k}" for k, g in THEME["glyphs"].items())
                      + "  cell=health/metric")
            d.text((10, y + 2), _fit(d, footer, font(11), width - 20),
                   font=font(11), fill=MUTED)
        frames.append(img)
    data = alt_json(snap)  # one snapshot: embedded alt == sidecar alt
    for out in out_paths:  # atomic: tmp + rename
        is_png = str(out).lower().endswith(".png")
        out_alt = alt if alt is not None else (
            alt_env if alt_env is not None else is_png)
        if not out_alt:
            _remove_alt(out)  # --no-alt never leaves stale alt behind
        tmp = f"{out}.tmp{os.getpid()}"
        if is_png:
            info = PngInfo()
            info.add_text("Title", _clean_text(snap["title"], 300))
            if out_alt:
                info.add_text("Description", data["alt_text"])
            frames[0].save(tmp, format="PNG", pnginfo=info)
        else:
            q = [f.quantize(palette=_palette_img(), dither=Image.NONE) for f in frames]
            kw = {"comment": data["alt_text"].encode()} if (reduced and out_alt) else {}
            q[0].save(tmp, format="GIF", save_all=True, append_images=q[1:],
                      duration=600, loop=0, optimize=False, **kw)
        os.replace(tmp, out)
        if out_alt:
            write_alt(out, snap, data=data)
    return width, height, counts


def export_static(out, mobile=None, width=None):
    """Static PNG (or single-frame GIF) + alt sidecars; returns a summary
    dict. mobile=None resolves FLEET_MOBILE; width implies mobile."""
    if width is not None and mobile is None:
        mobile = True
    w, h, counts = render([out], mobile=mobile, width=width,
                          reduced_motion=True, alt=True)
    mobile = _resolve_flag(mobile, "FLEET_MOBILE")
    txt_path, json_path = alt_paths(out)
    return {"path": out, "size": (w, h), "counts": counts,
            "bytes": os.path.getsize(out), "frames": 1, "mobile": bool(mobile),
            "alt_txt": txt_path, "alt_json": json_path}



def legend():
    stages, counts = resolved_cells()
    for stage, cells in stages:
        for c in cells:
            src = "live" if c.get("live") else c.get("source", "map")
            print(f"{_clean_text(stage, 8):8} {c['wire']} "
                  f"{_clean_text(c['component'], 20):20} {c['status']:14} "
                  f"{_clean_text(c.get('metric', '') or '', 16):16} "
                  f"bar:{_clean_text(c.get('bar', '') or '', 24):24} "
                  f"lane:{c['lane']} [{src}]")
    print("rollup", counts)


def update(msg, dry=False, render_kw=None):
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
                # Spool flock vs concurrent spool appends (D1 pattern).
                lfd = os.open(CHECKINS + ".spool.lock",
                              os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    try: fcntl.flock(lfd, fcntl.LOCK_EX)
                    except OSError: pass
                    with open(CHECKINS + ".spool.jsonl", "a") as fh:
                        fh.write(json.dumps({**row, "spooled": True}) + "\n")
                        fh.flush(); os.fsync(fh.fileno())
                finally:
                    os.close(lfd)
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
                               os.path.join(HERE, "arch-fleet.gif")],
                              **(render_kw or {}))
    finally:
        lock_fh.close()
    print(f"rendered {w}x{h} counts={counts}")


def _pop_flags(argv):
    """--mobile/--desktop --width N --reduced-motion/--motion --alt/--no-alt
    --static --out PATH. Returns (render kwargs, out or None, remaining)."""
    kw, out, rest, i = {}, None, [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--mobile": kw["mobile"] = True
        elif a == "--desktop": kw["mobile"] = False
        elif a == "--reduced-motion": kw["reduced_motion"] = True
        elif a == "--motion": kw["reduced_motion"] = False
        elif a == "--alt": kw["alt"] = True
        elif a == "--no-alt": kw["alt"] = False
        elif a == "--static": kw["reduced_motion"] = True; kw["alt"] = True
        elif a in ("--width", "--out"):
            i += 1
            if i >= len(argv): raise SystemExit(f"error: {a} needs a value")
            if a == "--out": out = argv[i]
            else:
                try: kw["width"] = int(argv[i])
                except ValueError: raise SystemExit(f"error: --width {argv[i]!r} not an integer")
        else: rest.append(a)
        i += 1
    return kw, out, rest


if __name__ == "__main__":
    if "--theme" in sys.argv:
        _i = sys.argv.index("--theme")
        THEME = _theme.load(sys.argv[_i + 1]); COLORS = _theme.colors(THEME)
        BG, INK, MUTED = COLORS["bg"], COLORS["ink"], COLORS["muted"]
        del sys.argv[_i:_i + 2]
    cmd = sys.argv[1] if len(sys.argv) > 1 else "render"
    kw, out, rest = _pop_flags(sys.argv[2:])
    if cmd == "render":
        outs = [out] if out else [os.path.join(HERE, "arch-fleet.gif")]
        w, h, counts = render(outs, **kw)
        sizes = {os.path.basename(o): os.path.getsize(o) for o in outs}
        frames = Image.open(outs[0]).n_frames if outs[0].lower().endswith(".gif") else 1
        print(f"pipeline board {w}x{h} frames={frames} counts={counts} bytes={sizes}")
    elif cmd == "export":  # static PNG + alt sidecars
        print(export_static(out or os.path.join(HERE, "arch-fleet.png"),
                            mobile=kw.get("mobile"), width=kw.get("width")))
    elif cmd == "alt":
        if out:
            print(write_alt(out))
        else:
            print(alt_text(), end="")
    elif cmd == "legend":
        legend()
    elif cmd == "update":
        update(rest[0], dry="--dry-run" in rest, render_kw=kw)
    else:
        raise SystemExit(__doc__)
