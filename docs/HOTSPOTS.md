# Hotspots — tap a lane row to open its session (v2.0.0)

A GIF cannot carry hyperlinks. `hotspots.py` (pure stdlib) generates
clickable companions from the **same check-in data** the human GIF
renderer consumes, with rectangles on the rows the GIF actually drew
— including the ask/note row under each needs-you/failed lane (and
under a blocked lane whose note names a `TAP:` ask), which taps to
the same target as its lane:

| Companion | File | Use |
|---|---|---|
| JSON manifest | `fleet.hotspots.json` | machine-readable `x, y, w, h, url/session` per row (`fleet-gif/hotspots@2`) |
| HTML page | `fleet.hotspots.html` | scalable SVG board (primary, ≥44px tap rows) + image-map fallback + member link lists + QR fallback; auto-refreshes (default 60s) instead of posing as live |
| SVG overlay | `fleet.hotspots.svg` | GIF as `<image>`, one `<a><rect>` per linked row/segment; scales via `viewBox` |

```sh
python3 hotspots.py checkins.jsonl --gif fleet.gif [--now EPOCH]
# writes fleet.hotspots.{json,html,svg} next to the GIF
python3 hotspots.py checkins.jsonl --stdout json|html|svg
python3 hotspots.py checkins.jsonl --refresh-seconds 30   # 0 disables
python3 hotspots.py --qr https://example.com/session/1 [--qr-format text]
```

`checkin.sh` regenerates the companions by default after each render
(best-effort: a companion failure never loses the check-in;
`FLEET_NO_COMPANIONS=1` opts out). They are regenerated snapshots,
not live-push.

`--now` must match the timestamp the GIF was rendered with, or a
working lane near the 15-minute stale boundary can land in a different
band (STALE vs WORKING) than the picture shows. Same input + same
`now` ⇒ same rows, same order, same pixels.

## Input: optional `url` / `session` fields

Check-ins may carry two extra fields (the GIF renderer ignores them):

```json
{"agent":"scout","lane":"ossie","status":"working","note":"curating",
 "ts":1797523440,"url":"https://example.com/session/abc","session":"abc123"}
```

- `url` wins when valid; otherwise `session` becomes the tap target
  `session:<id>`. A rejected field falls back to the other valid field,
  and every rejection is recorded in the manifest (`rejected_links`)
  and listed on the HTML page — never silently dropped. Softer
  action-shaped links that pass carry a recorded warning
  (`link_warnings`, see below).
- The winning (latest) check-in per `agent/lane` supplies the link,
  exactly like status/note. If a later check-in omits `url`/`session`,
  the link expires with the row it replaced. Repeat the field on each
  check-in for a lane that should stay tappable. (`checkin.sh` itself
  takes only agent/lane/status/note — writers that want a tap target
  append the JSONL row with `url`/`session` themselves; there is no
  `--url` flag to invent.)
- A bad link never removes the row: the GIF drew it, so the manifest
  keeps it, unlinked.

### Allowlist (everything else is rejected)

| Form | Rule |
|---|---|
| `https://host[:port]/…` | **https only** — plain `http://` is rejected (a tap target must not be downgradeable/sniffable); host required; no userinfo (`https://trusted@evil/` is rejected); port 1–65535 |
| `session:<id>` or bare `session` field | id `[A-Za-z0-9][A-Za-z0-9._~-]*`, ≤128 chars, no `..`; `session://<id>` normalizes to `session:<id>` |

Rejected outright: other schemes (`javascript:`, `data:`, `file:`, …),
relative and protocol-relative URLs, whitespace/control characters
anywhere (tab/newline scheme smuggling), backslashes, URLs over 2048
chars.

**A tap is a GET, so opening the board must never be the approval.**
Mutate-looking URLs are blocked outright: a path ending in an action
verb (`/approve`, `/reject`, `/delete`, `/merge`, `/deploy`, `/pay`,
…), an action endpoint (`/merge/<id>`), `?action=delete`-style query
actions, webhook endpoints, and signed one-click links (action verb
in the path + token/signature in the query). Link the session page
instead, and let the human act there. Softer shapes — a path ending
`/confirm` or `/cancel`, an action verb mid-path, a token in the
query — are allowed only with a warning recorded in the manifest
(`link_warnings`) and shown on the HTML page. External https taps
carry `rel="noopener noreferrer" referrerpolicy="no-referrer"`.

Accepted URLs are escaped for their output context
(`html.escape(..., quote=True)` for HTML/SVG attributes, JSON encoding
for the manifest); the manifest `href` itself is the verbatim URL with
only the scheme lower-cased.

## Layout contract (mirrors `main.rs` human renderer)

Geometry constants are copied from `human_layout`/`human_rows` in
`main.rs` and exposed in the manifest under `geometry`. If `main.rs`
changes them, `hotspots.py` must change too —
`tests/test_v2_hotspots.py` pins parity against a GIF freshly rendered
from `main.rs`, never a shipped demo asset.

| Constant | Value | Meaning |
|---|---|---|
| `HUMAN_W` | 400 | canvas width floor; widens only if a header line needs it: `width = max(400, 24+text_w(line1,3), 24+text_w(line2,2), 24+text_w(line3,2))`, `text_w(s,scale) = len(s)*6*scale - scale` |
| `HUMAN_HEADER_H` | 72 | header band (0 when the theme hides the header; pass `header_show=False` / see API) |
| `ROWS_TOP_GAP` | 8 | `rows_top = header_h + 8` |
| `ROW_MARGIN` | 8 | row `x = 8`, row `w = width - 16` |
| `ROW_H` / `ROW_PITCH` | 20 / 22 | row `y = rows_top + i*22`, row `h = 20` (2px gap) |
| `LEGEND_H` / `LEGEND_GAP` | 56 / 8 | `legend_y = rows_top + rows_h + 8`, `height = legend_y + 56` |
| `WORD_X` | 42 | shape zone, then lane/ask text (no status-word column) |
| `HUMAN_NAMED_CAP` | 18 | max individually named rows (ask rows are cap-exempt) |
| `STALE_AFTER` | 900s | working older than 15m is the STALE band |
| `TAP_MIN_PX` | 44 | min displayed tap-target height in the HTML/SVG board |

Header lines count every lane exactly once across the three lines
(the headline band is not repeated below), `WORKING` is fresh-only
with `STALE` apart, `EXPIRED` is its own band, and the freshness
stamp is dated (`DEC 17 16:05Z`). Ages freeze at the stamp.

Row selection is the renderer's, transcribed: bands in triage order
(needs-human, failed, blocked, stale, expired, working, done);
exceptions (needs/failed/blocked) oldest-waiting first, other bands
identity order; past 18 named candidates an exception-first weighted
round-robin (needs ×3, failed/blocked ×2, then stale/expired, then
working) picks named rows, the newest exception is always named (then
oldest waiting), and each band's remainder folds into one
`+N MORE <WORD>` summary row. Needs/failed lanes get an ask row from
their note (`TAP: <ask>` preferred, negation-guarded: "do not tap:
merge" shows the whole note, never bare "MERGE"); blocked lanes get
one only for a named `TAP:` ask. Done is always one `DONE N LANES`
summary row. Invalid check-in rows become `error/rowN` failed rows
(with their `BAD ROW` ask row) and torn lines count as errors without
a row, matching `load_cells_err` (see caveats).

**Tappability:** a named or ask row is a hotspot iff its lane has a
valid link (a one-lane summary, e.g. `DONE 1 LANE`, inherits its
lane's link). A multi-lane summary row has no single honest target,
so its row `href` stays `null` and every linked member is exposed in
`rows[].targets`: in the standalone SVG / image-map the summary
rectangle is split into per-member segments when each segment stays
tappable (≥20 GIF px, i.e. ≥44px at minimum display scale), and in
the HTML page the summary row anchors to its member-lane list
(44px rows). Folded members also keep their links in
`rows[].members` and the QR section.

## Manifest schema (`fleet-gif/hotspots@2`)

```json
{
  "schema": "fleet-gif/hotspots@2",
  "image": {"src": "fleet.gif", "width": 400, "height": 472},
  "now": 1797523500, "errors": 0, "refresh_s": 60,
  "header_lines": ["2 NEED YOU", "1 FAILED  2 BLOCKED  6 WORKING",
                   "25 DONE  DEC 17 16:05Z"],
  "counts": {"needs": 2, "failed": 1, "blocked": 2, "working": 6,
             "done": 25, "stale": 0, "expired": 0, "working_fresh": 6},
  "geometry": {"human_w": 400, "named_cap": 18, "row_h": 20, "row_pitch": 22,
               "row_margin": 8, "header_h": 72, "legend_h": 56,
               "rows_top": 80, "legend_y": 416, "tap_min_px": 44,
               "min_display_width": 880, "…": "…"},
  "rows": [
    {"index": 0, "x": 8, "y": 80, "w": 384, "h": 20, "band": "needs",
     "word": "NEEDS YOU", "label": "SCOUT/GATE", "count": 1,
     "summary": false, "note_row": false, "age": "1M",
     "agent": "scout", "lane": "gate", "status": "needs_human",
     "url": null, "session": "gate-1", "href": "session:gate-1",
     "warning": null,
     "members": [{"agent": "scout", "lane": "gate", "status": "needs_human",
                  "url": null, "session": "gate-1", "href": "session:gate-1",
                  "warning": null}],
     "targets": []}
  ],
  "hotspots": [
    {"index": 0, "x": 8, "y": 80, "w": 384, "h": 20, "agent": "scout",
     "lane": "gate", "status": "needs_human", "label": "SCOUT/GATE",
     "word": "NEEDS YOU", "url": null, "session": "gate-1",
     "href": "session:gate-1", "summary": false, "note_row": false,
     "warning": null}
  ],
  "rejected_links": [], "link_warnings": []
}
```

Coordinates are GIF pixels, origin top-left. Every linked named/ask
row appears in `hotspots` with its exact row rectangle; summary
segment hotspots carry `"summary": true` + `member_index` and
partition their row rectangle. Rectangles are always inside the
image and never overlap (asserted in tests across fleet sizes 0–200
and against a freshly rendered Rust GIF).

## HTML board vs image-map vs SVG overlay

- **HTML board (primary):** the scalable SVG overlay, scaled so tap
  rows are ≥44px tall (`min_display_width = ceil(width × 44 / 20)`;
  narrow screens scroll sideways rather than shrinking tap targets).
  A meta-refresh (default 60s, `--refresh-seconds 0` disables) keeps
  the snapshot from posing as live. Summary rows anchor to their
  member-lane lists below the board.
- **Image-map** (`<area shape="rect" coords="x,y,x+w,y+h">`): works
  everywhere, but map coordinates are image pixels and do **not**
  scale when CSS resizes the image. Kept as a natural-size fallback
  in a `<details>` block, labelled as sub-44px tap rows.
- **SVG overlay**: `viewBox` is the GIF pixel space, so the whole
  board (image + linked rects) scales responsively with no coordinate
  drift. Prefer this when embedding at arbitrary sizes; the standalone
  `.svg` can be embedded directly (keep the GIF beside it, or pass a
  different `image_src`).
- All carry `alt`/`title`/`<title>` text (`NEEDS YOU scout/gate`), and
  the HTML page also lists every lane link as plain text, including
  lanes folded into summary rows.

## QR fallback (static)

For print, screenshots, and chat surfaces that strip links, the HTML
page ends with one QR code per distinct `href`. The encoder is pure
stdlib, written from the QR specification: byte mode, error-correction
level M, versions 1–10 (≤213 bytes), mask chosen by the standard
penalty rules. During development its matrices were verified
bit-for-bit against the reference `qrcode` library across 50 payload
lengths spanning all ten versions; `tests/test_hotspots.py` pins two
matrix hashes, the format-bit table, capacity boundaries, and the
Reed–Solomon zero-syndrome property. An `href` longer than 213 bytes
gets an honest "No QR code for …" label instead of a fake code; the
link list still carries it. `--no-qr` omits the section.

## Python API

```python
import hotspots
cells, errors = hotspots.load_checkins("checkins.jsonl")
m = hotspots.build_manifest(cells, now=1797523500, errors=errors,
                           image_src="fleet.gif", header_show=True,
                           refresh_s=60)
html_page = hotspots.render_html(m)          # include_qr=True
svg = hotspots.render_svg(m)                 # summary_links="segments"
href, why = hotspots.validate_url("https://example.com/s/1")
warn = hotspots.link_warning(href)           # soft action shape, or None
matrix = hotspots.qr_matrix("session:gate-1")  # rows of bool, no quiet zone
```

## Caveats

- **Human mode only.** Rectangles match the default human-first GIF.
  The micro grid (`FLEET_MICRO=1`) has different geometry and is not
  covered.
- **Same `now`, same header setting.** Stale banding and the header
  stamp depend on `now`; a theme with the header hidden needs
  `header_show=False` or every rectangle shifts by 72px.
- **Malformed JSON divergence.** `main.rs` scrapes fields from
  malformed rows with a string search; `hotspots.py` parses real JSON.
  A field-complete but invalid-JSON row may render as a lane in the
  GIF and as an `error/rowN` row here. Row count and band still match,
  so rectangles stay aligned; only that row's identity/link differ.
- **Snapshot, not live.** Companions regenerate on check-in (or when
  you run `hotspots.py`); between regenerations the HTML page
  auto-refreshes itself but the underlying GIF/manifest only move
  when regenerated.

## Tests

```sh
python3 tests/test_hotspots.py      # stdlib only; demo parity + contract
python3 tests/test_v2_hotspots.py   # fresh-render parity vs main.rs
```

Covers demo-GIF dimension parity, band order/cap/summary behaviour,
ask rows, dedup and link expiry, torn vs invalid rows, the
https-only + mutate-GET allowlist accept/reject/warn table, HTML/SVG
escaping round-trips through real parsers, coordinate
bounds/no-overlap, summary segments/targets, QR vectors, refresh
meta, and the CLI.
