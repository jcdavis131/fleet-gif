#!/usr/bin/env python3
"""Clickable companions for the human fleet GIF (pure stdlib).

A GIF cannot carry hyperlinks. This module generates, from the *same*
check-in data the GIF renderer consumes, three companions that can:

  * a JSON hotspot manifest  (x, y, w, h, url/session per row),
  * an HTML page with an image-map over the GIF (+ link list + QR codes),
  * an SVG overlay (GIF as <image>, one <a><rect> per linked row;
    scales responsively via viewBox, unlike image-map coords).

Tap a lane row -> opens that lane's ``url`` (or its ``session:`` URI).
Rows are laid out with the human renderer's geometry constants and
row-selection rules copied from main.rs (see GEOMETRY / docs/HOTSPOTS.md),
so hotspot rectangles land on the rows the GIF actually drew.

Check-in rows may carry two optional fields (ignored by the GIF itself):

    {"agent": "scout", "lane": "ossie", "status": "working",
     "note": "...", "ts": 1797523038,
     "url": "https://example.com/session/abc", "session": "abc123"}

``url`` wins when valid; otherwise ``session`` becomes ``session:<id>``.
Only http/https/session schemes are allowlisted. A rejected link never
removes the row (the GIF still drew it) -- the row simply is not linked
and the rejection is recorded in the manifest.

QR fallback: a static QR code per distinct href (pure-stdlib encoder,
byte mode, error-correction level M, versions 1-10, <=213 bytes), so a
printed/screenshotted board can still be scanned. Longer hrefs are
labelled as too long for QR instead of emitting a fake code.

Usage:
    python3 hotspots.py checkins.jsonl --gif fleet.gif [--now EPOCH]
        # writes fleet.hotspots.json / .html / .svg next to the GIF
    python3 hotspots.py checkins.jsonl --stdout json|html|svg
    python3 hotspots.py --qr https://example.com [--qr-format svg|text]

Header parity: if the GIF theme hides the header band, pass
--no-header-show (or FLEET_HEADER_SHOW=0) so hotspot rectangles do
not shift by the header height; --header-show / FLEET_HEADER_SHOW=1
forces it back on. Explicit flag beats env beats default (shown).
"""
import argparse
import html
import json
import os
import re
import sys
import time
from urllib.parse import quote, urlsplit

# --------------------------------------------------------------------------
# Human-renderer geometry, copied from main.rs (human_layout / human_rows).
# If main.rs changes these, change them here too -- tests/test_hotspots.py
# pins the derived coordinates, docs/HOTSPOTS.md documents the contract.
# --------------------------------------------------------------------------
HUMAN_W = 400            # canvas width floor; widens only for header text
HUMAN_NAMED_CAP = 18     # max individually named exception/working rows
ROW_H = 20               # row height px
ROW_PITCH = 22           # row top-to-top px (20 row + 2 gap)
ROW_MARGIN = 8           # row x; row w = width - 2*ROW_MARGIN
HUMAN_HEADER_H = 72      # header band height (0 if theme hides header)
LEGEND_H = 68            # legend footer height
ROWS_TOP_GAP = 8         # rows_top = header_h + 8
LEGEND_GAP = 8           # legend_y = rows_top + rows_h + 8
STALE_AFTER = 900        # working >15m = STALE band

GEOMETRY = {
    "human_w": HUMAN_W, "named_cap": HUMAN_NAMED_CAP,
    "row_h": ROW_H, "row_pitch": ROW_PITCH, "row_margin": ROW_MARGIN,
    "header_h": HUMAN_HEADER_H, "legend_h": LEGEND_H,
    "rows_top_gap": ROWS_TOP_GAP, "legend_gap": LEGEND_GAP,
    "stale_after_s": STALE_AFTER,
    "source": "main.rs human_layout/human_rows constants",
}

STATUSES = ("working", "done", "blocked", "needs_human", "failed", "expired")
BAND_WORD = {0: "NEEDS YOU", 1: "FAILED", 2: "BLOCKED",
             3: "STALE", 4: "EXPIRED", 5: "WORKING", 6: "DONE"}
BAND_NAME = {0: "needs", 1: "failed", 2: "blocked",
             3: "stale", 4: "expired", 5: "working", 6: "done"}
ALLOWED_SCHEMES = ("http", "https", "session")
MAX_URL_LEN = 2048
MAX_SESSION_LEN = 128
_ID_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]*$")
_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):(.*)$", re.S)
_HOST_RE = re.compile(r"^[A-Za-z0-9._~-]+$|^\[[0-9A-Fa-f:]+\]$")


# --------------------------------------------------------------------------
# Link validation: allowlist http/https/session, reject smuggling shapes.
# Returns (href_or_None, reason_or_None). Never raises on bad input.
# --------------------------------------------------------------------------
def validate_url(url):
    """Validate a check-in ``url`` field. -> (href, None) | (None, reason)."""
    if not isinstance(url, str) or not url:
        return None, "url is not a non-empty string"
    if len(url) > MAX_URL_LEN:
        return None, "url longer than %d chars" % MAX_URL_LEN
    # Browsers strip tabs/newlines and treat backslashes as slashes in
    # special schemes; both are scheme-smuggling vectors. Reject outright
    # instead of trying to sanitize into a different URL than authored.
    # isspace() also catches U+2028/U+2029/U+00A0 line/paragraph
    # separators, which some parsers treat as line breaks (K6).
    if any(ord(c) <= 0x20 or ord(c) == 0x7F or c.isspace()
           or c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068"
                   "\u2069\ufeff" for c in url):
        return None, "url contains whitespace/control characters"
    if "\\" in url:
        return None, "url contains backslash"
    m = _SCHEME_RE.match(url)
    if not m:
        return None, "url has no scheme (relative/protocol-relative rejected)"
    scheme, rest = m.group(1).lower(), m.group(2)
    if scheme not in ALLOWED_SCHEMES:
        return None, "scheme %r not in allowlist %s" % (scheme, ALLOWED_SCHEMES)
    if scheme == "session":
        return _validate_session_uri(rest)
    # http/https: require //authority with a real host, no userinfo
    # (https://trusted@evil/ is a phishing shape, never a session link).
    if not rest.startswith("//"):
        return None, "%s url must start %s://" % (scheme, scheme)
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port  # .port raises if invalid
    except ValueError as e:
        return None, "unparsable url: %s" % e
    if not host:
        return None, "url has no host"
    if "@" in parts.netloc:
        return None, "url contains userinfo (rejected)"
    if port is not None and not 1 <= port <= 65535:
        return None, "url port out of range"
    authority_host = parts.netloc.rsplit(":", 1)[0] if port else parts.netloc
    if not _HOST_RE.match(authority_host):
        return None, "url host has invalid characters"
    # Normalize only the scheme's case; path/query/fragment stay verbatim
    # (escaping for HTML/SVG happens at render time, not here).
    return scheme + url[len(m.group(1)):], None


def _validate_session_uri(rest):
    """``session:<id>`` -- id only, no authority/path/query/fragment."""
    sid = rest[2:] if rest.startswith("//") else rest
    if not sid or len(sid) > MAX_SESSION_LEN or not _SESSION_RE.match(sid):
        return None, "session id must match [A-Za-z0-9][A-Za-z0-9._~-]* (<=%d)" \
            % MAX_SESSION_LEN
    if ".." in sid:
        return None, "session id contains '..'"
    return "session:" + sid, None


def validate_session(session):
    """Validate a bare ``session`` field -> (``session:<id>``, None)|..."""
    if not isinstance(session, str) or not session:
        return None, "session is not a non-empty string"
    if session.lower().startswith("session:"):
        return validate_url(session)
    if len(session) > MAX_SESSION_LEN or not _SESSION_RE.match(session) \
            or ".." in session:
        return None, "session id must match [A-Za-z0-9][A-Za-z0-9._~-]* (<=%d)" \
            % MAX_SESSION_LEN
    return "session:" + quote(session, safe="-._~"), None


def resolve_link(cell):
    """(href, url, session, rejected) for one check-in dict.

    ``url`` wins when valid; a rejected url falls back to a valid
    ``session`` (and vice versa) so one bad field cannot kill the tap
    target. Every rejection is reported, never silently dropped.
    """
    url = cell.get("url")
    session = cell.get("session")
    rejected = []
    href = None
    if url is not None:
        href, why = validate_url(url)
        if why:
            rejected.append({"field": "url", "value": _clip(url), "reason": why})
    if href is None and session is not None:
        href, why = validate_session(session)
        if why:
            rejected.append({"field": "session", "value": _clip(session),
                             "reason": why})
    return href, (url if isinstance(url, str) else None), \
        (session if isinstance(session, str) else None), rejected


def _clip(v, n=200):
    s = v if isinstance(v, str) else repr(v)
    return s if len(s) <= n else s[:n] + "..."


# --------------------------------------------------------------------------
# Check-in loading: mirrors main.rs load_cells_err as closely as Python
# allows. Latest row per (agent, lane) wins (seq authority, else ts).
# Invalid rows become visible error/rowN failed rows -- the GIF drew a
# row for them, so the hotspot layout must too. Divergence: main.rs
# scrapes fields from malformed JSON with a string search, so a row that
# is field-complete but not valid JSON may render as a lane there and as
# an error row here; row *count* and band still match.
# --------------------------------------------------------------------------
def _no_dupes(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate key %r" % k)
        obj[k] = v
    return obj


def _as_int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and re.fullmatch(r"-?\d+", v.strip()):
        return int(v)  # main.rs field() parses digit strings the same way
    return None


def _valid_id(v):
    return isinstance(v, str) and 0 < len(v) <= 128 and bool(_ID_RE.match(v))


def parse_checkins(lines):
    """Iterable of JSONL strings (or dicts) -> (cells, error_count)."""
    order, latest, errors = [], {}, 0
    for line in lines:
        if isinstance(line, dict):
            row = line
        else:
            if not line.strip():
                continue
            if len(line.encode("utf-8", "replace")) > 8192 \
                    or not line.rstrip().endswith("}"):
                # Torn append: main.rs counts the error but draws no row
                # for it (unlike a parseable-but-invalid row, below).
                errors += 1
                continue
            else:
                try:
                    row = json.loads(line, object_pairs_hook=_no_dupes)
                except Exception:
                    row = None
        cell = _cell_from_row(row)
        if cell is None:
            errors += 1
            key = "error/row%d" % errors
            ts = _as_int(row.get("ts")) if isinstance(row, dict) else None
            seq = _as_int(row.get("seq")) if isinstance(row, dict) else None
            if key not in latest:
                order.append(key)
            latest[key] = {"agent": "error", "lane": "row%d" % errors,
                           "status": "failed", "note": "bad row",
                           "ts": max(ts or 1, 1), "seq": seq or 0}
            continue
        key = "%d:%s/%d:%s" % (len(cell["agent"]), cell["agent"],
                               len(cell["lane"]), cell["lane"])
        if key not in latest:
            order.append(key)
            latest[key] = cell
        else:
            old = latest[key]
            replace = cell["seq"] > old["seq"] \
                if (cell["seq"] > 0 or old["seq"] > 0) \
                else cell["ts"] >= old["ts"]
            if replace:
                latest[key] = cell
    if not order:
        return [{"agent": "error", "lane": "no-data", "status": "failed",
                 "note": "no data", "ts": 1, "seq": 0}], errors + 1
    return [latest[k] for k in order], errors


def _cell_from_row(row):
    if not isinstance(row, dict):
        return None
    status = row.get("status")
    if status == "needs-human":
        status = "needs_human"
    ts, seq = _as_int(row.get("ts")), _as_int(row.get("seq", 0))
    if not _valid_id(row.get("agent")) or not _valid_id(row.get("lane")) \
            or status not in STATUSES or ts is None or ts <= 0 \
            or seq is None or seq < 0:
        return None
    cell = {"agent": row["agent"], "lane": row["lane"], "status": status,
            "note": row.get("note") if isinstance(row.get("note"), str) else "",
            "ts": ts, "seq": seq}
    for f in ("url", "session"):
        if f in row:
            cell[f] = row[f]
    return cell


def load_checkins(path):
    """(cells, errors) from a JSONL file; missing file mirrors main.rs
    (no-data row, errors=2: unreadable + empty)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            # Split on \n only, like main.rs lines(): Python's
            # splitlines() also breaks on U+2028/U+2029 (and \v/\f/
            # \x1c...), tearing a JSON string that legitimately
            # contains a line separator into two bad rows (K6).
            return parse_checkins(fh.read().split("\n"))
    except OSError:
        cells, errors = parse_checkins([])
        return cells, errors + 1


# --------------------------------------------------------------------------
# Human row selection + layout (main.rs rank/sorted_cells/human_rows/
# human_header_lines/human_layout, transcribed).
# --------------------------------------------------------------------------
def rank(cell, now):
    s = cell["status"]
    if s == "needs_human":
        return 0
    if s == "failed":
        return 1
    if s == "blocked":
        return 2
    if s == "working":
        return 3 if now - cell["ts"] > STALE_AFTER else 5
    if s == "expired":
        return 4
    if s == "done":
        return 6
    return 1


def _sorted_cells(cells, now):
    return sorted(cells, key=lambda c: (rank(c, now), c["agent"], c["lane"]))


def _counts(cells, now):
    k = {"needs": 0, "failed": 0, "blocked": 0,
         "working": 0, "done": 0, "stale": 0, "expired": 0}
    for c in cells:
        s = c["status"]
        if s == "needs_human":
            k["needs"] += 1
        elif s == "blocked":
            k["blocked"] += 1
        elif s == "working":
            k["working"] += 1
            if now - c["ts"] > STALE_AFTER:
                k["stale"] += 1
        elif s == "expired":
            k["expired"] += 1
        elif s == "done":
            k["done"] += 1
        else:
            k["failed"] += 1
    return k


def header_lines(cells, now, errors):
    k = _counts(cells, now)
    newest = max((c["ts"] for c in cells), default=0)
    no_data = not cells or (errors > 0 and all(
        c["agent"] == "error" and c["lane"] == "no-data" for c in cells))
    if no_data:
        line1 = "NO DATA"
    elif k["needs"] > 0:
        line1 = "%d NEED%s YOU" % (k["needs"], "S" if k["needs"] == 1 else "")
    elif k["failed"] > 0:
        line1 = "%d FAILED" % k["failed"]
    elif k["blocked"] > 0:
        line1 = "%d BLOCKED" % k["blocked"]
    elif k["stale"] > 0:
        line1 = "%d STALE" % k["stale"]
    elif k["expired"] > 0:
        line1 = "%d EXPIRED" % k["expired"]
    elif k["working"] > 0:
        line1 = "%d WORKING" % k["working"]
    elif k["done"] > 0:
        line1 = "ALL DONE"
    else:
        line1 = "NO DATA"
    t2 = (["%d FAILED" % k["failed"]] if k["failed"] > 0 else []) + \
        ["%d BLOCKED" % k["blocked"], "%d WORKING" % k["working"]]
    t3 = ["%d DONE" % k["done"]]
    if k["stale"] > 0:
        t3.append("%d STALE" % k["stale"])
    if k["expired"] > 0:
        t3.append("%d EXPIRED" % k["expired"])
    if errors > 0:
        t3.append("ERRORS %d" % errors)
    if not no_data and newest > now + 300:
        t3.append("FUTURE DATA")
    elif not no_data and newest > 0 and now - newest > 3600:
        t3.append("DATA OLD")
    t3.append("%02d:%02dZ" % ((now // 3600) % 24, (now // 60) % 60))
    return line1, "  ".join(t2), "  ".join(t3)


def _text_w(text, scale):
    return 0 if not text else len(text) * 6 * scale - scale


def _lane_label(cell, width):
    full = ("%s/%s" % (cell["agent"], cell["lane"])).upper()
    avail = max(0, (width - ROW_MARGIN - 162) // 12)  # LANE_X=162, scale2
    if len(full) <= avail:
        return full
    return full[:max(0, avail - 2)].rstrip("-/._") + ".."


def human_rows(cells, now, width):
    """Row dicts in GIF order: named rows, per-band '+N MORE' summaries,
    one DONE summary row. Each row: band, word, label, count, summary,
    members (full check-in dicts)."""
    bands = [[] for _ in range(7)]
    for c in _sorted_cells(cells, now):
        bands[rank(c, now)].append(c)
    candidates = sum(len(b) for b in bands[:6])
    quota = [0] * 6
    if candidates <= HUMAN_NAMED_CAP:
        quota = [len(b) for b in bands[:6]]
    else:
        budget = HUMAN_NAMED_CAP
        for cycle in ([0, 0, 0, 1, 1, 2, 2], [3, 4], [5]):
            while budget > 0:
                progressed = False
                for b in cycle:
                    if budget == 0:
                        break
                    if quota[b] < len(bands[b]):
                        quota[b] += 1
                        budget -= 1
                        progressed = True
                if not progressed:
                    break
    out = []
    for b in range(6):
        if not bands[b]:
            continue
        by_age = sorted(bands[b],
                        key=lambda c: (c["ts"], c["agent"], c["lane"]))
        q = min(quota[b], len(by_age))
        if b <= 2 and 0 < q < len(by_age):
            # Newest exception is always named, then oldest waiting.
            idx = [len(by_age) - 1]
            i = 0
            while len(idx) < q:
                idx.append(i)
                i += 1
            idx.sort()
            vis = [by_age[i] for i in idx]
            fold = [by_age[i] for i in range(len(by_age)) if i not in idx]
        else:
            vis, fold = by_age[:q], by_age[q:]
        vis.sort(key=lambda c: (c["agent"], c["lane"]))
        for c in vis:
            out.append({"band": b, "word": BAND_WORD[b],
                        "label": _lane_label(c, width), "count": 1,
                        "summary": False, "members": [c]})
        if fold:
            more_word = "NEED YOU" if b == 0 else BAND_WORD[b]
            out.append({"band": b, "word": "",
                        "label": "+%d MORE %s" % (len(fold), more_word),
                        "count": len(fold), "summary": True,
                        "members": fold})
    if bands[6]:
        n = len(bands[6])
        out.append({"band": 6, "word": "",
                    "label": "DONE %d %s" % (n, "LANE" if n == 1 else "LANES"),
                    "count": n, "summary": True, "members": bands[6]})
    return out


def resolve_header_show(header_show=None, environ=None):
    """Header-band parity resolution (panel K6): explicit value beats
    $FLEET_HEADER_SHOW beats the default (shown). An unparsable env
    value is an operator error, raised loudly instead of silently
    misaligning every rectangle by the header height."""
    if header_show is not None:
        return bool(header_show)
    env = os.environ if environ is None else environ
    v = env.get("FLEET_HEADER_SHOW")
    if v is None:
        return True
    if v.strip().lower() in ("1", "true", "yes", "on"):
        return True
    if v.strip().lower() in ("0", "false", "no", "off", ""):
        return False
    raise ValueError("FLEET_HEADER_SHOW=%r not a boolean (1/0)" % v)


def build_manifest(cells, now=None, errors=0, image_src="fleet.gif",
                   header_show=None):
    """Hotspot manifest dict for already-parsed cells (see parse_checkins).

    ``now`` must match the GIF render's timestamp for stale-band parity;
    defaults to wall clock. Coordinates are GIF pixels, origin top-left.
    ``header_show=None`` resolves $FLEET_HEADER_SHOW (default shown);
    pass False when the GIF theme hides the header band.
    """
    header_show = resolve_header_show(header_show)
    now = int(time.time()) if now is None else int(now)
    lines = header_lines(cells, now, errors)
    width = max(HUMAN_W, 24 + _text_w(lines[0], 3),
                24 + _text_w(lines[1], 2), 24 + _text_w(lines[2], 2))
    header_h = HUMAN_HEADER_H if header_show else 0
    rows_top = header_h + ROWS_TOP_GAP
    rows = human_rows(cells, now, width)
    rows_h = 0 if not rows else len(rows) * ROW_PITCH - ROW_PITCH + ROW_H
    legend_y = rows_top + rows_h + LEGEND_GAP
    height = legend_y + LEGEND_H

    out_rows, hotspots, rejected_all = [], [], []
    for i, r in enumerate(rows):
        x, y = ROW_MARGIN, rows_top + i * ROW_PITCH
        w, h = width - 2 * ROW_MARGIN, ROW_H
        members = []
        for c in r["members"]:
            href, url, session, rejected = resolve_link(c)
            for rej in rejected:
                rejected_all.append({"agent": c["agent"], "lane": c["lane"],
                                     **rej})
            members.append({"agent": c["agent"], "lane": c["lane"],
                            "status": c["status"], "url": url,
                            "session": session, "href": href})
        # A row is tappable iff it names exactly one lane. A multi-lane
        # summary has no single honest target: members carry their own
        # links (listed under the board / in the manifest), the summary
        # rectangle itself stays inert rather than guessing a lane.
        single = members[0] if len(members) == 1 else None
        href = single["href"] if single else None
        row = {
            "index": i, "x": x, "y": y, "w": w, "h": h,
            "band": BAND_NAME[r["band"]], "word": r["word"],
            "label": r["label"], "count": r["count"],
            "summary": r["summary"],
            "agent": single["agent"] if single else None,
            "lane": single["lane"] if single else None,
            "status": single["status"] if single else None,
            "url": single["url"] if single else None,
            "session": single["session"] if single else None,
            "href": href, "members": members,
        }
        out_rows.append(row)
        if href:
            hotspots.append({
                "index": i, "x": x, "y": y, "w": w, "h": h,
                "agent": row["agent"], "lane": row["lane"],
                "status": row["status"], "label": r["label"],
                "word": r["word"], "url": row["url"],
                "session": row["session"], "href": href,
            })
    return {
        "schema": "fleet-gif/hotspots@1",
        "image": {"src": image_src, "width": width, "height": height},
        "now": now, "errors": errors,
        "header_lines": list(lines),
        "counts": _counts(cells, now),
        "geometry": {**GEOMETRY, "header_show": header_show,
                     "header_h": header_h,
                     "rows_top": rows_top, "legend_y": legend_y},
        "rows": out_rows,
        "hotspots": hotspots,
        "rejected_links": rejected_all,
    }


def manifest_for_file(checkins_path, now=None, image_src="fleet.gif",
                      header_show=None):
    cells, errors = load_checkins(checkins_path)
    return build_manifest(cells, now=now, errors=errors,
                          image_src=image_src, header_show=header_show)


# --------------------------------------------------------------------------
# Renderers. Every interpolated value is escaped for its context
# (html.escape quote=True covers HTML and SVG attribute values).
# --------------------------------------------------------------------------
def _esc(v):
    return html.escape("" if v is None else str(v), quote=True)


def _row_title(row):
    who = "%s/%s" % (row["agent"], row["lane"]) if row["agent"] \
        else row["label"]
    return ("%s %s" % (row["word"], who)).strip()


def render_svg(manifest, image_src=None):
    """Standalone SVG overlay: GIF underneath, transparent linked rects
    on top. viewBox = GIF pixels, so it scales without coord drift."""
    img = manifest["image"]
    src = image_src if image_src is not None else img["src"]
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'viewBox="0 0 %d %d" width="%d" height="%d" role="img" '
        'aria-label="%s">' % (
            img["width"], img["height"], img["width"], img["height"],
            _esc("Fleet board: " + " / ".join(manifest["header_lines"]))),
        "<title>%s</title>" % _esc(" / ".join(manifest["header_lines"])),
        '<image href="%s" xlink:href="%s" x="0" y="0" width="%d" '
        'height="%d"/>' % (_esc(src), _esc(src), img["width"], img["height"]),
    ]
    for hs in manifest["hotspots"]:
        parts.append(
            '<a href="%s" xlink:href="%s"><title>%s</title>'
            '<rect x="%d" y="%d" width="%d" height="%d" fill="transparent">'
            "<title>%s</title></rect></a>" % (
                _esc(hs["href"]), _esc(hs["href"]), _esc(_row_title(hs)),
                hs["x"], hs["y"], hs["w"], hs["h"], _esc(_row_title(hs))))
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def render_html(manifest, image_src=None, include_qr=True):
    """Standalone companion page: image-map board (natural size -- map
    coords are pixels and do not scale), fluid SVG overlay in a details
    block, plain link list (incl. folded summary members), QR fallback."""
    img = manifest["image"]
    src = image_src if image_src is not None else img["src"]
    title = "Fleet board — " + " / ".join(manifest["header_lines"])
    areas = []
    for hs in manifest["hotspots"]:
        areas.append(
            '<area shape="rect" coords="%d,%d,%d,%d" href="%s" '
            'alt="%s" title="%s">' % (
                hs["x"], hs["y"], hs["x"] + hs["w"], hs["y"] + hs["h"],
                _esc(hs["href"]), _esc(_row_title(hs)),
                _esc(_row_title(hs))))
    # Link list: every member with a link, including lanes folded into
    # summary rows (their rectangle is inert; this list is their tap path).
    links, seen_href = [], []
    for row in manifest["rows"]:
        for m in row["members"]:
            if m["href"]:
                links.append(
                    '<li><a href="%s">%s %s/%s</a> <code>%s</code></li>' % (
                        _esc(m["href"]), _esc(BAND_WORD[
                            [k for k, v in BAND_NAME.items()
                             if v == row["band"]][0]] if not row["summary"]
                            else row["label"]),
                        _esc(m["agent"]), _esc(m["lane"]), _esc(m["href"])))
                if m["href"] not in seen_href:
                    seen_href.append(m["href"])
    qr_block = ""
    if include_qr and seen_href:
        figs = []
        for href in seen_href:
            try:
                svg = qr_svg(href, scale=4)
                figs.append(
                    '<figure>%s<figcaption><a href="%s">%s</a>'
                    "</figcaption></figure>" % (svg, _esc(href), _esc(href)))
            except ValueError as e:
                figs.append(
                    '<figure><figcaption>No QR code for '
                    '<a href="%s">%s</a>: %s</figcaption></figure>'
                    % (_esc(href), _esc(href), _esc(str(e))))
        qr_block = ("<h2>QR fallback (static, for print/screenshots)</h2>\n"
                    + "\n".join(figs))
    rejected = ""
    if manifest["rejected_links"]:
        items = "".join(
            "<li>%s/%s %s rejected: %s (<code>%s</code>)</li>" % (
                _esc(r["agent"]), _esc(r["lane"]), _esc(r["field"]),
                _esc(r["reason"]), _esc(r["value"]))
            for r in manifest["rejected_links"])
        rejected = "<h2>Rejected links</h2><ul>%s</ul>" % items
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<style>body{font-family:system-ui,sans-serif;margin:1rem}
.board{overflow-x:auto}img{image-rendering:pixelated}
figure{display:inline-block;margin:.5rem;text-align:center;max-width:220px}
figcaption{font-size:.75rem;word-break:break-all}</style></head>
<body><h1>%s</h1>
<p>Tap a lane row to open its session. GIFs cannot carry links, so this
page overlays them; coordinates match the GIF pixels exactly.</p>
<div class="board"><img src="%s" width="%d" height="%d" usemap="#fleet-map"
alt="%s"><map name="fleet-map">%s</map></div>
<details><summary>Scalable SVG overlay (same hotspots)</summary>%s</details>
<h2>Lane links</h2><ul>%s</ul>
%s%s
</body></html>
""" % (_esc(title), _esc(title), _esc(src), img["width"], img["height"],
       _esc(title), "".join(areas), render_svg(manifest, src),
       "".join(links) or "<li>No lane links in this board.</li>",
       qr_block, rejected)


# --------------------------------------------------------------------------
# QR encoder: byte mode, ECC level M, versions 1-10, pure stdlib.
# Written from the QR specification (ISO/IEC 18004): Reed-Solomon over
# GF(256)/0x11D, block interleaving, mask penalty selection.
# --------------------------------------------------------------------------
_QR_EC_PER_BLOCK_M = (10, 16, 26, 18, 24, 16, 18, 22, 22, 26)   # v1..v10
_QR_NUM_BLOCKS_M = (1, 1, 1, 2, 2, 4, 4, 4, 5, 5)
_QR_ALIGN = ((), (6, 18), (6, 22), (6, 26), (6, 30), (6, 34),
             (6, 22, 38), (6, 24, 42), (6, 26, 46), (6, 28, 50))
QR_MAX_BYTES = 213  # version 10-M byte-mode capacity


def _qr_raw_data_modules(ver):
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        num_align = ver // 7 + 2
        result -= (25 * num_align - 10) * num_align - 55
        if ver >= 7:
            result -= 36
    return result


def _qr_data_codewords(ver):
    return _qr_raw_data_modules(ver) // 8 \
        - _QR_EC_PER_BLOCK_M[ver - 1] * _QR_NUM_BLOCKS_M[ver - 1]


def _qr_capacity_bytes(ver):
    count_bits = 8 if ver <= 9 else 16
    return (_qr_data_codewords(ver) * 8 - 4 - count_bits) // 8


def _gf_mul(x, y):
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        if (y >> i) & 1:
            z ^= x
    return z


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(len(result)):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < len(result):
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for (i, coef) in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _qr_data_codeword_bytes(payload, ver):
    """Mode + length + payload + terminator + pad bytes = data codewords."""
    capacity_bits = _qr_data_codewords(ver) * 8
    bits = []

    def append(value, length):
        for i in reversed(range(length)):
            bits.append((value >> i) & 1)

    append(0b0100, 4)                       # byte mode
    append(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        append(b, 8)
    append(0, min(4, capacity_bits - len(bits)))       # terminator
    append(0, (-len(bits)) % 8)                        # byte align
    pad = 0xEC
    while len(bits) < capacity_bits:
        append(pad, 8)
        pad ^= 0xEC ^ 0x11
    out = bytearray()
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        out.append(byte)
    return bytes(out)


def _qr_interleaved_codewords(payload, ver):
    data = _qr_data_codeword_bytes(payload, ver)
    ec_len = _QR_EC_PER_BLOCK_M[ver - 1]
    num_blocks = _QR_NUM_BLOCKS_M[ver - 1]
    short_len = len(data) // num_blocks
    num_short = num_blocks - len(data) % num_blocks
    blocks, k = [], 0
    for i in range(num_blocks):
        block_len = short_len + (0 if i < num_short else 1)
        block = data[k:k + block_len]
        k += block_len
        blocks.append((block, bytes(_rs_remainder(block, _rs_divisor(ec_len)))))
    out = bytearray()
    for i in range(max(len(b[0]) for b in blocks)):
        for block, _ in blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(ec_len):
        for _, ecc in blocks:
            out.append(ecc[i])
    return bytes(out)


def _qr_format_bits(mask):
    data = (0b00 << 3) | mask  # ECC level M format indicator = 00
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _qr_version_bits(ver):
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (ver << 12) | rem


def _qr_mask_bit(mask, r, c):
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return (r * c) % 2 + (r * c) % 3 == 0
    if mask == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


class _QrCanvas:
    def __init__(self, ver):
        self.ver = ver
        self.size = ver * 4 + 17
        self.modules = [[False] * self.size for _ in range(self.size)]
        self.function = [[False] * self.size for _ in range(self.size)]

    def set(self, x, y, dark):
        if 0 <= x < self.size and 0 <= y < self.size:
            self.modules[y][x] = bool(dark)
            self.function[y][x] = True

    def draw_function_patterns(self):
        size = self.size
        for i in range(size):  # timing
            self.set(6, i, i % 2 == 0)
            self.set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):  # finders
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    dist = max(abs(dx), abs(dy))
                    self.set(cx + dx, cy + dy, dist != 2 and dist != 4)
        pos = _QR_ALIGN[self.ver - 1]  # alignment
        for cy in pos:
            for cx in pos:
                if (cx, cy) in ((pos[0], pos[0]), (pos[0], pos[-1]),
                                (pos[-1], pos[0])):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set(cx + dx, cy + dy,
                                 max(abs(dx), abs(dy)) != 1)
        self.draw_format_bits(0)  # reserve format areas
        if self.ver >= 7:
            bits = _qr_version_bits(self.ver)
            for i in range(18):
                bit = (bits >> i) & 1
                self.set(size - 11 + i % 3, i // 3, bit)
                self.set(i // 3, size - 11 + i % 3, bit)

    def draw_format_bits(self, mask):
        size, data = self.size, _qr_format_bits(mask)

        def bit(i):
            return (data >> i) & 1

        for i in range(6):
            self.set(8, i, bit(i))
        self.set(8, 7, bit(6))
        self.set(8, 8, bit(7))
        self.set(7, 8, bit(8))
        for i in range(9, 15):
            self.set(14 - i, 8, bit(i))
        for i in range(8):
            self.set(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set(8, size - 15 + i, bit(i))
        self.set(8, size - 8, True)  # dark module

    def draw_codewords(self, data, mask):
        size, i = self.size, 0
        total_bits = len(data) * 8
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            upward = ((right + 1) & 2) == 0
            for vert in range(size):
                y = size - 1 - vert if upward else vert
                for j in range(2):
                    x = right - j
                    if not self.function[y][x]:
                        bit = (data[i >> 3] >> (7 - (i & 7))) & 1 \
                            if i < total_bits else 0
                        if _qr_mask_bit(mask, y, x):
                            bit ^= 1
                        self.modules[y][x] = bool(bit)
                        i += 1
            right -= 2


def _qr_penalty(modules):
    size = len(modules)
    penalty = 0
    lines = [row[:] for row in modules] + \
        [[modules[y][x] for y in range(size)] for x in range(size)]
    for line in lines:  # rule 1: runs of >=5
        run_color, run_len = line[0], 1
        for cell in line[1:]:
            if cell == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    penalty += 3 + (run_len - 5)
                run_color, run_len = cell, 1
        if run_len >= 5:
            penalty += 3 + (run_len - 5)
        # rule 3: finder-like pattern with 4-module light surround
        s = "".join("1" if c else "0" for c in line)
        for pat in ("10111010000", "00001011101"):
            start = 0
            while True:
                idx = s.find(pat, start)
                if idx < 0:
                    break
                penalty += 40
                start = idx + 1
    for y in range(size - 1):  # rule 2: 2x2 blocks
        for x in range(size - 1):
            if modules[y][x] == modules[y][x + 1] == \
                    modules[y + 1][x] == modules[y + 1][x + 1]:
                penalty += 3
    dark = sum(sum(row) for row in modules)  # rule 4: balance
    total = size * size
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    return penalty + max(k, 0) * 10


def qr_matrix(text):
    """QR module matrix (list of rows of bool, True=dark, no quiet zone)
    for ``text`` in byte mode / ECC M. Raises ValueError if >213 bytes."""
    payload = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    if not payload:
        raise ValueError("QR payload is empty")
    ver = next((v for v in range(1, 11)
                if len(payload) <= _qr_capacity_bytes(v)), None)
    if ver is None:
        raise ValueError(
            "payload is %d bytes; QR byte-mode ECC-M here caps at %d bytes "
            "(version 10) -- use the link list instead"
            % (len(payload), QR_MAX_BYTES))
    codewords = _qr_interleaved_codewords(payload, ver)
    best, best_penalty = None, None
    for mask in range(8):
        canvas = _QrCanvas(ver)
        canvas.draw_function_patterns()
        canvas.draw_codewords(codewords, mask)
        canvas.draw_format_bits(mask)
        penalty = _qr_penalty(canvas.modules)
        if best_penalty is None or penalty < best_penalty:
            best, best_penalty = canvas.modules, penalty
    return best


def qr_svg(text, scale=4, border=4):
    """Static inline SVG QR code with quiet zone. Raises ValueError if
    the payload exceeds QR_MAX_BYTES (caller labels the fallback)."""
    modules = qr_matrix(text)
    size = len(modules)
    dim = (size + 2 * border) * scale
    rects = "".join(
        '<rect x="%d" y="%d" width="%d" height="%d"/>'
        % ((x + border) * scale, (y + border) * scale, scale, scale)
        for y, row in enumerate(modules) for x, dark in enumerate(row) if dark)
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
            'viewBox="0 0 %d %d" role="img" aria-label="QR code for %s">'
            '<rect width="%d" height="%d" fill="#fff"/>'
            '<g fill="#000">%s</g></svg>'
            % (dim, dim, dim, dim, _esc(text), dim, dim, rects))


def qr_text(text, border=2):
    """Terminal QR (two modules per character cell via half blocks)."""
    modules = qr_matrix(text)
    size = len(modules)
    padded = [[False] * (size + 2 * border) for _ in range(border)] + \
        [[False] * border + row[:] + [False] * border for row in modules] + \
        [[False] * (size + 2 * border) for _ in range(border)]
    if len(padded) % 2:
        padded.append([False] * len(padded[0]))
    glyphs = {(False, False): " ", (True, False): "▀",
              (False, True): "▄", (True, True): "█"}
    return "\n".join(
        "".join(glyphs[(padded[y][x], padded[y + 1][x])]
                for x in range(len(padded[0])))
        for y in range(0, len(padded), 2))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Clickable HTML/SVG/JSON companions for the fleet GIF")
    ap.add_argument("checkins", nargs="?", help="checkins.jsonl path")
    ap.add_argument("--gif", default="fleet.gif",
                    help="GIF the companions overlay (default fleet.gif)")
    ap.add_argument("--now", type=int, default=None,
                    help="epoch seconds; must match the GIF render for "
                         "stale-band parity (default: wall clock)")
    ap.add_argument("--out-prefix", default=None,
                    help="write <prefix>.hotspots.json/.html/.svg "
                         "(default: GIF path without extension)")
    ap.add_argument("--stdout", choices=("json", "html", "svg"),
                    help="print one companion instead of writing files")
    ap.add_argument("--no-qr", action="store_true",
                    help="omit QR fallback codes from the HTML page")
    ap.add_argument("--header-show", "--show-header",
                    action=argparse.BooleanOptionalAction, default=None,
                    help="GIF header band is shown (default) or hidden "
                         "(--no-header-show); must match the GIF theme "
                         "or rectangles shift by the header height. "
                         "Beats $FLEET_HEADER_SHOW")
    ap.add_argument("--hide-header", dest="header_show",
                    action="store_false", default=argparse.SUPPRESS,
                    help="alias for --no-header-show")
    ap.add_argument("--qr", metavar="TEXT",
                    help="print a QR code for TEXT and exit")
    ap.add_argument("--qr-format", choices=("svg", "text"), default="svg")
    args = ap.parse_args(argv)

    if args.qr is not None:
        try:
            print(qr_svg(args.qr) if args.qr_format == "svg"
                  else qr_text(args.qr))
        except ValueError as e:
            print("error: %s" % e, file=sys.stderr)
            return 2
        return 0
    if not args.checkins:
        ap.error("checkins path required (or --qr TEXT)")
    try:
        header_show = resolve_header_show(args.header_show)
    except ValueError as e:
        ap.error(str(e))

    manifest = manifest_for_file(args.checkins, now=args.now,
                                 image_src=os.path.basename(args.gif),
                                 header_show=header_show)
    rendered = {
        "json": json.dumps(manifest, indent=2) + "\n",
        "html": render_html(manifest, include_qr=not args.no_qr),
        "svg": render_svg(manifest),
    }
    if args.stdout:
        sys.stdout.write(rendered[args.stdout])
        return 0
    prefix = args.out_prefix or os.path.splitext(args.gif)[0]
    for kind, text in rendered.items():
        path = "%s.hotspots.%s" % (prefix, kind)
        tmp = "%s.tmp%d" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    print("hotspots rows=%d linked=%d rejected=%d size=%dx%d -> "
          "%s.hotspots.{json,html,svg}" % (
              len(manifest["rows"]), len(manifest["hotspots"]),
              len(manifest["rejected_links"]),
              manifest["image"]["width"], manifest["image"]["height"],
              prefix))
    return 0


if __name__ == "__main__":
    sys.exit(main())
