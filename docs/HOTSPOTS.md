# Hotspots — tap a lane row to open its session

A GIF cannot carry hyperlinks. `hotspots.py` (pure stdlib) generates
clickable companions from the **same check-in data** the human GIF
renderer consumes, with rectangles on the rows the GIF actually drew:

| Companion | File | Use |
|---|---|---|
| JSON manifest | `fleet.hotspots.json` | machine-readable `x, y, w, h, url/session` per row |
| HTML page | `fleet.hotspots.html` | image-map over the GIF + link list + QR fallback |
| SVG overlay | `fleet.hotspots.svg` | GIF as `<image>`, one `<a><rect>` per linked row; scales via `viewBox` |

```sh
python3 hotspots.py checkins.jsonl --gif fleet.gif [--now EPOCH]
# writes fleet.hotspots.{json,html,svg} next to the GIF
python3 hotspots.py checkins.jsonl --stdout json|html|svg
python3 hotspots.py --qr https://example.com/session/1 [--qr-format text]
```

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
  and listed on the HTML page — never silently dropped.
- The winning (latest) check-in per `agent/lane` supplies the link,
  exactly like status/note. If a later check-in omits `url`/`session`,
  the link expires with the row it replaced. Repeat the field on each
  check-in for a lane that should stay tappable.
- A bad link never removes the row: the GIF drew it, so the manifest
  keeps it, unlinked.

### Allowlist (everything else is rejected)

| Form | Rule |
|---|---|
| `http://host[:port]/…`, `https://host[:port]/…` | host required; no userinfo (`https://trusted@evil/` is rejected); port 1–65535 |
| `session:<id>` or bare `session` field | id `[A-Za-z0-9][A-Za-z0-9._~-]*`, ≤128 chars, no `..`; `session://<id>` normalizes to `session:<id>` |

Rejected outright: other schemes (`javascript:`, `data:`, `file:`, …),
relative and protocol-relative URLs, whitespace/control characters
anywhere (tab/newline scheme smuggling), backslashes, URLs over 2048
chars. Accepted URLs are escaped for their output context
(`html.escape(..., quote=True)` for HTML/SVG attributes, JSON encoding
for the manifest); the manifest `href` itself is the verbatim URL with
only the scheme lower-cased.

## Layout contract (mirrors `main.rs` human renderer)

Geometry constants are copied from `human_layout`/`human_rows` in
`main.rs` and exposed in the manifest under `geometry`. If `main.rs`
changes them, `hotspots.py` must change too.

| Constant | Value | Meaning |
|---|---|---|
| `HUMAN_W` | 400 | canvas width floor; widens only if a header line needs it: `width = max(400, 24+text_w(line1,3), 24+text_w(line2,2), 24+text_w(line3,2))`, `text_w(s,scale) = len(s)*6*scale - scale` |
| `HUMAN_HEADER_H` | 72 | header band (0 when the theme hides the header; pass `header_show=False` / see API) |
| `ROWS_TOP_GAP` | 8 | `rows_top = header_h + 8` |
| `ROW_MARGIN` | 8 | row `x = 8`, row `w = width - 16` |
| `ROW_H` / `ROW_PITCH` | 20 / 22 | row `y = rows_top + i*22`, row `h = 20` (2px gap) |
| `LEGEND_H` / `LEGEND_GAP` | 48 / 8 | `legend_y = rows_top + rows_h + 8`, `height = legend_y + 48` |
| `HUMAN_NAMED_CAP` | 18 | max individually named rows |
| `STALE_AFTER` | 900s | working older than 15m is the STALE band |

Row selection is the renderer's, transcribed: bands in triage order
(needs-human, failed, blocked, stale, working, done); identity order
inside a band; past 18 named candidates an exception-first weighted
round-robin (needs ×3, failed/blocked ×2, then stale, then working)
picks named rows, the newest exception is always named, and each
band's remainder folds into one `+N MORE <WORD>` summary row. Done is
always one `DONE N LANES` summary row. Invalid check-in rows become
`error/rowN` failed rows and torn lines count as errors without a row,
matching `load_cells_err` (see caveats).

**Tappability:** a row is a hotspot iff it names exactly one lane
(including a one-lane summary, e.g. `DONE 1 LANE`). A multi-lane
summary rectangle is inert — there is no single honest target — but
every folded member keeps its link in `rows[].members`, in the HTML
link list, and in the QR section.

## Manifest schema (`fleet-gif/hotspots@1`)

```json
{
  "schema": "fleet-gif/hotspots@1",
  "image": {"src": "fleet.gif", "width": 400, "height": 398},
  "now": 1797523440, "errors": 0,
  "header_lines": ["2 NEED YOU", "1 FAILED  2 BLOCKED  6 WORKING", "25 DONE  16:04Z"],
  "counts": {"needs": 2, "failed": 1, "blocked": 2, "working": 6, "done": 25, "stale": 0},
  "geometry": {"human_w": 400, "named_cap": 18, "row_h": 20, "row_pitch": 22,
               "row_margin": 8, "header_h": 72, "legend_h": 48,
               "rows_top": 80, "legend_y": 350, "…": "…"},
  "rows": [
    {"index": 0, "x": 8, "y": 80, "w": 384, "h": 20, "band": "needs",
     "word": "NEEDS YOU", "label": "SCOUT/GATE", "count": 1, "summary": false,
     "agent": "scout", "lane": "gate", "status": "needs_human",
     "url": null, "session": "gate-1", "href": "session:gate-1",
     "members": [{"agent": "scout", "lane": "gate", "status": "needs_human",
                  "url": null, "session": "gate-1", "href": "session:gate-1"}]}
  ],
  "hotspots": [
    {"index": 0, "x": 8, "y": 80, "w": 384, "h": 20, "agent": "scout",
     "lane": "gate", "status": "needs_human", "label": "SCOUT/GATE",
     "word": "NEEDS YOU", "url": null, "session": "gate-1",
     "href": "session:gate-1"}
  ],
  "rejected_links": []
}
```

Coordinates are GIF pixels, origin top-left. `hotspots` is exactly the
subset of `rows` with an `href`, same rectangles. Rectangles are
always inside the image and never overlap (asserted in tests across
fleet sizes 0–200 and against the Rust renderer's output dimensions).

## HTML image-map vs SVG overlay

- **Image-map** (`<area shape="rect" coords="x,y,x+w,y+h">`): works
  everywhere, but map coordinates are image pixels and do **not**
  scale when CSS resizes the image. The generated page therefore shows
  the GIF at natural size in a horizontally scrollable board.
- **SVG overlay**: `viewBox` is the GIF pixel space, so the whole
  board (image + linked rects) scales responsively with no coordinate
  drift. Prefer this when embedding at arbitrary sizes. The HTML page
  includes it in a `<details>` block; the standalone `.svg` can be
  embedded directly (keep the GIF beside it, or pass a different
  `image_src`).
- Both carry `alt`/`title`/`<title>` text (`NEEDS YOU scout/gate`), and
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
m = hotspots.build_manifest(cells, now=1797523440, errors=errors,
                           image_src="fleet.gif", header_show=True)
html_page = hotspots.render_html(m)          # include_qr=True
svg = hotspots.render_svg(m)
href, why = hotspots.validate_url("https://example.com/s/1")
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
- **Not wired into `checkin.sh`.** Generation is a separate step (run
  it wherever the GIF is published). Wiring it into the check-in path
  is a deliberate follow-up decision, not done here.

## Tests

```sh
python3 tests/test_hotspots.py   # stdlib only
```

Covers demo-GIF dimension parity, band order/cap/summary behaviour,
dedup and link expiry, torn vs invalid rows, the allowlist
accept/reject table, HTML/SVG escaping round-trips through real
parsers, coordinate bounds/no-overlap, QR vectors, and the CLI.
