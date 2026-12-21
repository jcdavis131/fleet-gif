#!/usr/bin/env python3
"""Hotspot companions (v2, schema fleet-gif/hotspots@2): layout parity
with the human GIF (ask rows, 56px legend, dated stamp, fresh-only
WORKING), https-only link allowlist + mutate-looking-GET blocking,
escaping, coordinate bounds/no-overlap, QR encoder vectors.
Fresh-render parity against main.rs lives in tests/test_v2_hotspots.py;
this file pins the shipped demo asset + the companion contract.

Stdlib only. QR matrix hashes below were cross-verified bit-for-bit
against the reference `qrcode` library (byte mode, ECC M, mask chosen
by penalty) across 50 payload lengths spanning versions 1-10 during
development; the hashes pin that behaviour without a test dependency.
"""
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import hotspots as hs

NOW = 1797523440


def cell(agent="a", lane="x", status="working", ts=NOW, **kw):
    return {"agent": agent, "lane": lane, "status": status,
            "note": "n", "ts": ts, "seq": 0, **kw}


def manifest(cells, errors=0, **kw):
    return hs.build_manifest(cells, now=NOW, errors=errors, **kw)


def assert_geometry(m):
    """Every row/hotspot inside the image; rows never overlap."""
    W, H = m["image"]["width"], m["image"]["height"]
    prev_bottom = None
    for r in m["rows"]:
        assert 0 <= r["x"] and r["x"] + r["w"] <= W, r
        assert 0 <= r["y"] and r["y"] + r["h"] <= H, r
        assert r["w"] == W - 2 * hs.ROW_MARGIN and r["h"] == hs.ROW_H
        if prev_bottom is not None:
            assert r["y"] >= prev_bottom, ("overlap", r)
        prev_bottom = r["y"] + r["h"]
    for a in m["hotspots"]:
        for b in m["hotspots"]:
            if a is b:
                continue
            overlap = (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
                       and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"])
            assert not overlap, (a, b)
    assert m["schema"] == "fleet-gif/hotspots@2"
    assert m["geometry"]["legend_h"] == 56
    assert m["geometry"]["legend_y"] + 56 == H
    # v2 hotspots: every linked named/ask row is a hotspot with the
    # row's exact rectangle; a multi-lane summary row is segmented
    # per member (segments partition the row rect, never overlap)
    # or, when segments would be too narrow, exposes targets only.
    for r in m["rows"]:
        hs_row = [h for h in m["hotspots"] if h["index"] == r["index"]]
        if r["href"]:
            assert len(hs_row) == 1, r
            h = hs_row[0]
            assert (h["x"], h["y"], h["w"], h["h"]) == \
                (r["x"], r["y"], r["w"], r["h"]), (h, r)
            assert h["href"] == r["href"] and not h["summary"]
        elif r["targets"] and r["w"] // len(r["targets"]) >= hs.ROW_H:
            assert len(hs_row) == len(r["targets"]), r
            assert sum(h["w"] for h in hs_row) == r["w"]
            assert all(h["summary"] and h["y"] == r["y"]
                       and h["h"] == r["h"] for h in hs_row)
            assert [h["href"] for h in hs_row] == \
                [t["href"] for t in r["targets"]]
        else:
            assert hs_row == [], (r, hs_row)


class _Areas(HTMLParser):
    def __init__(self):
        super().__init__()
        self.areas, self.links = [], []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "area":
            self.areas.append(d)
        if tag == "a":
            self.links.append(d.get("href"))


def main():
    os.environ.pop("FLEET_HEADER_SHOW", None)  # hermetic: section 11 sets it
    # 1. Layout parity with the shipped demo GIF (same check-ins):
    #    manifest image size must equal the GIF's logical screen size.
    cells, errors = hs.load_checkins(
        os.path.join(ROOT, "assets", "demo-checkins.jsonl"))
    m = manifest(cells, errors)
    with open(os.path.join(ROOT, "assets", "demo.gif"), "rb") as fh:
        head = fh.read(10)
    assert head[:6] in (b"GIF89a", b"GIF87a")
    gif_w, gif_h = struct.unpack("<HH", head[6:10])
    assert (m["image"]["width"], m["image"]["height"]) == (gif_w, gif_h), \
        (m["image"], gif_w, gif_h)
    # v2: 11 named rows + 3 ask rows (2 needs + 1 failed; blocked
    # notes name no TAP ask) + 1 done summary = 15 display rows.
    assert len(m["rows"]) == 15
    assert [r["y"] for r in m["rows"]] == [80 + 22 * i for i in range(15)]
    assert (gif_w, gif_h) == (400, 472)
    assert m["header_lines"] == ["2 NEED YOU",
                                  "1 FAILED  2 BLOCKED  6 WORKING",
                                  "25 DONE  DEC 17 16:04Z"]
    assert m["counts"]["expired"] == 0
    assert m["counts"]["working_fresh"] == 6
    # exceptions oldest-waiting first, ask row under its lane
    assert [r["label"] for r in m["rows"][:8]] == [
        "SYNTHETIC/SIGN-IN", "SYNTHETIC EXAMPLE SIGN-IN..",
        "SYNTHETIC/LICENSE", "SYNTHETIC EXAMPLE LICENSE..",
        "SYNTHETIC/PREDICT", "SYNTHETIC EXAMPLE GREEDY..",
        "SYNTHETIC/GPU-QUEUE", "SYNTHETIC/FANOUT"]
    assert [r["note_row"] for r in m["rows"][:6]] == \
        [False, True, False, True, False, True]
    assert m["rows"][-1]["label"] == "DONE 25 LANES"
    assert m["rows"][-1]["summary"] and m["rows"][-1]["href"] is None
    assert_geometry(m)

    # 2. Band order + stale split + done collapse, links on named rows.
    fleet = [
        cell(lane="done1", status="done", url="https://example.com/d"),
        cell(lane="fresh", url="https://example.com/w"),
        cell(lane="stale", ts=NOW - 901, session="sess-stale"),
        cell(lane="blocked", status="blocked"),
        cell(lane="failed", status="failed"),
        cell(lane="needs", status="needs_human",
             url="https://example.com/need"),
    ]
    m = manifest(fleet)
    # needs/failed each get an ask row (note "n"); blocked without a
    # named TAP ask does not. Header counts each lane once, WORKING
    # is fresh-only with STALE apart, stamp is dated.
    assert [r["lane"] for r in m["rows"]] == \
        ["needs", "needs", "failed", "failed", "blocked", "stale",
         "fresh", "done1"]
    assert [r["word"] for r in m["rows"]] == \
        ["NEEDS YOU", "NEEDS YOU", "FAILED", "FAILED", "BLOCKED",
         "STALE", "WORKING", ""]
    assert [r["note_row"] for r in m["rows"]] == \
        [False, True, False, True, False, False, False, False]
    assert m["header_lines"] == ["1 NEEDS YOU",
                                  "1 FAILED  1 BLOCKED  1 WORKING",
                                  "1 DONE  1 STALE  DEC 17 16:04Z"]
    assert m["rows"][0]["href"] == "https://example.com/need"
    assert m["rows"][1]["href"] == "https://example.com/need"  # ask row
    assert m["rows"][5]["href"] == "session:sess-stale"
    assert m["rows"][5]["session"] == "sess-stale"
    # single-member DONE summary inherits its lane's link (honest target)
    assert m["rows"][7]["href"] == "https://example.com/d"
    assert_geometry(m)

    # 3. Cap: 40 needs_human -> 18 named (+18 ask rows, cap-exempt)
    #    + '+22 MORE NEED YOU' summary; newest exception always named,
    #    then oldest waiting; summary href None, members in targets
    #    (22 segments would be <20px, so no segment hotspots).
    fleet = [cell(lane="n%02d" % i, status="needs_human", ts=NOW - 100 + i,
                  url="https://example.com/%d" % i) for i in range(40)]
    m = manifest(fleet)
    assert len(m["rows"]) == 37
    named = [r["lane"] for r in m["rows"]
             if not r["summary"] and not r["note_row"]]
    assert named == ["n%02d" % i for i in range(17)] + ["n39"]
    summ = m["rows"][-1]
    assert summ["label"] == "+22 MORE NEED YOU" and summ["count"] == 22
    assert summ["href"] is None and len(summ["members"]) == 22
    assert len(summ["targets"]) == 22
    assert all(mem["href"] for mem in summ["members"])
    assert sum(r["count"] for r in m["rows"]) == 40
    page = hs.render_html(m)
    assert "https://example.com/20" in page  # folded member still tappable
    assert_geometry(m)

    # 4. Bounds/no-overlap across fleet sizes and mixes (deterministic).
    for n in (0, 1, 2, 17, 18, 19, 24, 60, 200):
        fleet = [cell(agent="ag%d" % (i % 7), lane="l%d" % i,
                      status=hs.STATUSES[i % 6],  # incl. expired band
                      ts=NOW - (i * 37) % 5000,
                      url="https://example.com/%d" % i)
                 for i in range(n)]
        if not fleet:
            fleet, errors = hs.parse_checkins([])
            m = manifest(fleet, errors)
        else:
            m = manifest(fleet)
        assert_geometry(m)
        assert sum(r["count"] for r in m["rows"]) == max(n, 1)
    # header hidden (theme) shifts rows up exactly like main.rs
    m = manifest([cell(url="https://example.com")], header_show=False)
    assert m["rows"][0]["y"] == 8 and m["geometry"]["header_h"] == 0
    assert_geometry(m)

    # 5. Dedup: seq is authority, else ts; winning row's link (or its
    #    absence) is what taps. Out-of-order older row never resurrects.
    lines = [
        json.dumps({"agent": "a", "lane": "x", "status": "working",
                    "note": "", "ts": NOW, "seq": 5,
                    "url": "https://example.com/old"}),
        json.dumps({"agent": "a", "lane": "x", "status": "blocked",
                    "note": "", "ts": NOW - 50, "seq": 6,
                    "session": "new-sess"}),
        json.dumps({"agent": "a", "lane": "x", "status": "done",
                    "note": "", "ts": NOW + 50, "seq": 4,
                    "url": "https://example.com/zombie"}),
    ]
    cells, errors = hs.parse_checkins(lines)
    assert errors == 0 and len(cells) == 1
    m = manifest(cells)
    assert m["rows"][0]["status"] == "blocked"
    assert m["rows"][0]["href"] == "session:new-sess"

    # 6. Invalid rows become error rows (row count parity), empty and
    #    missing inputs become the no-data row; bad links keep the row.
    # "not json" is a torn line: error counted, no row drawn (main.rs).
    # The duplicate-key row is parseable-but-invalid: an error row is
    # drawn, numbered by the shared error counter (torn line took 1).
    cells, errors = hs.parse_checkins(
        ["not json", '{"agent":"a","agent":"b","lane":"x",'
         '"status":"working","ts":%d}' % NOW,
         json.dumps({"agent": "a", "lane": "ok", "status": "working",
                     "ts": NOW, "url": "javascript:alert(1)"})])
    assert errors == 2 and len(cells) == 2
    m = manifest(cells, errors)
    # error row is a failed lane, so it gets its "BAD ROW" ask row too
    assert [r["lane"] for r in m["rows"]] == ["row2", "row2", "ok"]
    assert m["rows"][1]["note_row"] and m["rows"][1]["label"] == "BAD ROW"
    # torn-only input: no-data row, errors=2 (torn + empty), like main.rs
    cells, errors = hs.parse_checkins(["garbage"])
    assert errors == 2 and cells[0]["lane"] == "no-data"
    assert m["rows"][2]["href"] is None
    assert m["rejected_links"][0]["field"] == "url"
    assert "allowlist" in m["rejected_links"][0]["reason"]
    cells, errors = hs.parse_checkins([])
    assert errors == 1 and cells[0]["lane"] == "no-data"
    cells, errors = hs.load_checkins(os.path.join(ROOT, "no-such.jsonl"))
    assert errors == 2 and cells[0]["lane"] == "no-data"

    # 7. URL/session allowlist.
    ok = ["https://example.com/s/1?x=1&y=2",
          "HTTPS://Example.com/Path", "https://[::1]:8443/x",
          "session:abc-123_X.y~z", "session://abc123"]
    for u in ok:
        href, why = hs.validate_url(u)
        assert href and why is None, (u, why)
    assert hs.validate_url("HTTPS://Example.com/Path")[0] == \
        "https://Example.com/Path"
    assert hs.validate_url("session://abc123")[0] == "session:abc123"
    bad = ["javascript:alert(1)", "JaVaScRiPt:alert(1)",
           "java\tscript:alert(1)", " javascript:alert(1)",
           "data:text/html,<script>1</script>", "file:///etc/passwd",
           "//evil.example/x", "/relative/path", "example.com/x",
           "https:example.com", "https:///path",
           "https://trusted.example@evil.example/",
           "https://example.com:99999/", "https://exa mple.com/",
           # v2: https only (http downgradeable), mutate-looking GETs
           "http://localhost:8765/a", "http://example.com/s/1",
           "https://example.com/approve",
           "https://example.com/session/1?action=delete",
           "https://example.com/webhooks/fleet",
           "https://example.com/merge/abcdef123456",
           "https:\\\\evil.example\\", "session:", "session:../etc",
           "session:a/b", "session:a?x=1", "vbscript:x", ""]
    for u in bad:
        href, why = hs.validate_url(u)
        assert href is None and why, u
    # rejected url falls back to valid session and vice versa
    href, _, _, rejected = hs.resolve_link(
        {"url": "javascript:x", "session": "good1"})
    assert href == "session:good1" and len(rejected) == 1
    href, _, _, rejected = hs.resolve_link(
        {"url": "https://example.com", "session": "bad/id"})
    assert href == "https://example.com" and rejected == []
    # soft action shapes pass with a recorded warning, never silent
    href, why = hs.validate_url("https://example.com/confirm")
    assert href and why is None and hs.link_warning(href)
    m = manifest([cell(url="https://example.com/confirm")])
    assert m["link_warnings"] and m["rows"][0]["warning"]
    assert "Link warnings" in hs.render_html(m)
    # url wins over session when both valid; both stay in the manifest
    m = manifest([cell(url="https://example.com/u", session="s1")])
    assert m["hotspots"][0]["href"] == "https://example.com/u"
    assert m["hotspots"][0]["session"] == "s1"

    # 8. Escaping: &, quotes, angle brackets in URLs and image src must
    #    round-trip through HTML and SVG parsers to the exact href.
    tricky = 'https://example.com/s?a=1&b="x"<y>\'z\''
    m = manifest([cell(url=tricky)], image_src='fleet".gif')
    page = hs.render_html(m)
    assert 'href="https://example.com/s?a=1&amp;b=&quot;x&quot;' in page
    assert "&lt;y&gt;" in page and tricky not in page
    parser = _Areas()
    parser.feed(page)
    assert len(parser.areas) == 1
    assert parser.areas[0]["href"] == tricky
    assert parser.areas[0]["coords"] == "8,80,392,100"
    svg = hs.render_svg(m)
    root = ET.fromstring(svg)  # must be well-formed XML
    ns = {"s": "http://www.w3.org/2000/svg"}
    hrefs = [a.get("href") for a in root.findall("s:a", ns)]
    assert hrefs == [tricky]
    rect = root.find("s:a/s:rect", ns)
    assert (rect.get("x"), rect.get("y"), rect.get("width"),
            rect.get("height")) == ("8", "80", "384", "20")
    # JSON manifest carries the raw href (JSON escaping, not HTML)
    assert json.loads(json.dumps(m))["hotspots"][0]["href"] == tricky

    # 9. QR encoder: reference-verified matrix hashes, format bits,
    #    capacity boundaries, finder patterns, oversize honesty.
    for txt, size, digest in [
            ("HELLO WORLD", 21,
             "f516d851861750f4deffb7514598d7058ab57a40b130409930189536174c89aa"),
            ("https://example.com/session/abc", 29,
             "fc26a06434c64e48046be819625b97950177188ab7a3655b5d0931100bdd526f")]:
        mat = hs.qr_matrix(txt)
        assert len(mat) == size and all(len(r) == size for r in mat)
        got = hashlib.sha256(
            "".join("1" if c else "0" for r in mat for c in r)
            .encode()).hexdigest()
        assert got == digest, txt
        # finder pattern corners + dark module
        assert mat[0][:7] == [True] * 7 and mat[0][7] is False
        assert mat[size - 8][8] is True
    assert [format(hs._qr_format_bits(i), "015b") for i in range(8)] == [
        "101010000010010", "101000100100101", "101111001111100",
        "101101101001011", "100010111111001", "100000011001110",
        "100111110010111", "100101010100000"]
    assert [hs._qr_capacity_bytes(v) for v in range(1, 11)] == \
        [14, 26, 42, 62, 84, 106, 122, 152, 180, 213]
    assert len(hs.qr_matrix("x" * 14)) == 21
    assert len(hs.qr_matrix("x" * 15)) == 25
    assert len(hs.qr_matrix("x" * 213)) == 57
    for too_big in ("x" * 214, ""):
        try:
            hs.qr_matrix(too_big)
            raise AssertionError("oversize QR accepted")
        except ValueError:
            pass
    # Reed-Solomon: data+ec of every block has zero remainder (syndrome)
    for txt in ("a", "https://example.com/" + "p" * 80, "z" * 200):
        payload = txt.encode()
        ver = next(v for v in range(1, 11)
                   if len(payload) <= hs._qr_capacity_bytes(v))
        data = hs._qr_data_codeword_bytes(payload, ver)
        ec = hs._QR_EC_PER_BLOCK_M[ver - 1]
        divisor = hs._rs_divisor(ec)
        assert hs._rs_remainder(
            data + bytes(hs._rs_remainder(data, divisor)), divisor) == [0] * ec
    # HTML labels an over-long href instead of faking a QR code
    long_url = "https://example.com/" + "q" * 220
    page = hs.render_html(manifest([cell(url=long_url)]))
    assert "No QR code for" in page and "caps at 213" in page
    assert "QR fallback" in hs.render_html(
        manifest([cell(url="https://example.com")]))

    # 10. CLI end-to-end: files written, schema, stdout, --qr.
    with tempfile.TemporaryDirectory() as td:
        jl = os.path.join(td, "checkins.jsonl")
        with open(jl, "w") as fh:
            fh.write(json.dumps(
                {"agent": "scout", "lane": "ossie", "status": "working",
                 "note": "n", "ts": NOW,
                 "url": "https://example.com/session/1"}) + "\n")
            fh.write(json.dumps(
                {"agent": "scout", "lane": "gate", "status": "needs_human",
                 "note": "n", "ts": NOW, "session": "gate-1"}) + "\n")
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "hotspots.py"), jl,
             "--gif", os.path.join(td, "fleet.gif"), "--now", str(NOW)],
            capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert "linked=3" in out.stdout  # gate + its ask row + ossie
        with open(os.path.join(td, "fleet.hotspots.json")) as fh:
            doc = json.load(fh)
        assert doc["schema"] == "fleet-gif/hotspots@2"
        assert doc["image"] == {"src": "fleet.gif", "width": 400,
                                "height": doc["image"]["height"]}
        assert [h["href"] for h in doc["hotspots"]] == \
            ["session:gate-1", "session:gate-1",
             "https://example.com/session/1"]
        assert doc["refresh_s"] == 60
        assert doc["geometry"]["legend_h"] == 56
        for ext in ("html", "svg"):
            path = os.path.join(td, "fleet.hotspots." + ext)
            assert os.path.getsize(path) > 0
        with open(os.path.join(td, "fleet.hotspots.html")) as fh:
            page = fh.read()
        assert 'usemap="#fleet-map"' in page and "<area" in page
        # v2: scalable SVG is the primary board, image-map fallback,
        # companion auto-refreshes instead of posing as live
        assert page.index("<svg") < page.index('usemap="#fleet-map"')
        assert '<meta http-equiv="refresh" content="60">' in page
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "hotspots.py"), jl,
             "--now", str(NOW), "--stdout", "json"],
            capture_output=True, text=True)
        assert json.loads(out.stdout)["schema"] == "fleet-gif/hotspots@2"
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "hotspots.py"),
             "--qr", "session:gate-1", "--qr-format", "text"],
            capture_output=True, text=True)
        assert out.returncode == 0 and "█" in out.stdout

    # 11. K6: header_show flag/env parity + U+2028 must not split rows.
    # API: env resolves when header_show=None; explicit value beats env;
    # bad env is loud, never a silent 72px misalignment.
    os.environ["FLEET_HEADER_SHOW"] = "0"
    try:
        m = manifest([cell(url="https://example.com")])
        assert m["rows"][0]["y"] == 8
        assert m["geometry"]["header_show"] is False
        assert m["geometry"]["header_h"] == 0
        m = manifest([cell(url="https://example.com")], header_show=True)
        assert m["rows"][0]["y"] == 80
        assert m["geometry"]["header_show"] is True
        os.environ["FLEET_HEADER_SHOW"] = "banana"
        try:
            manifest([cell()])
            raise AssertionError("bad FLEET_HEADER_SHOW accepted")
        except ValueError:
            pass
    finally:
        os.environ.pop("FLEET_HEADER_SHOW", None)
    assert hs.resolve_header_show(None, {}) is True
    assert hs.resolve_header_show(None, {"FLEET_HEADER_SHOW": "off"}) is False
    assert hs.resolve_header_show(False, {"FLEET_HEADER_SHOW": "1"}) is False
    with tempfile.TemporaryDirectory() as td:
        jl = os.path.join(td, "checkins.jsonl")
        # Literal U+2028/U+2029 inside JSON strings: one row each,
        # not torn into error rows the way splitlines() would.
        rows = [{"agent": "a", "lane": "x", "status": "working",
                 "note": "before\u2028after", "ts": NOW,
                 "url": "https://example.com/x"},
                {"agent": "a", "lane": "y", "status": "blocked",
                 "note": "before\u2029after", "ts": NOW}]
        with open(jl, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        cells, errors = hs.load_checkins(jl)
        assert errors == 0 and len(cells) == 2, (cells, errors)
        assert cells[0]["note"] == "before\u2028after"
        # CLI: env hides, flag beats env both ways, bad env exits 2
        def cli(*args, **env):
            e = {k: v for k, v in os.environ.items()
                 if k != "FLEET_HEADER_SHOW"}
            e.update(env)
            return subprocess.run(
                [sys.executable, os.path.join(ROOT, "hotspots.py"), jl,
                 "--now", str(NOW), "--stdout", "json", *args],
                capture_output=True, text=True, env=e)
        out = cli(FLEET_HEADER_SHOW="0")
        doc = json.loads(out.stdout)
        assert out.returncode == 0 and doc["rows"][0]["y"] == 8, out
        assert doc["geometry"]["header_show"] is False
        out = cli("--header-show", FLEET_HEADER_SHOW="0")
        assert json.loads(out.stdout)["rows"][0]["y"] == 80
        out = cli("--no-header-show", FLEET_HEADER_SHOW="1")
        assert json.loads(out.stdout)["rows"][0]["y"] == 8
        out = cli("--hide-header")
        assert json.loads(out.stdout)["rows"][0]["y"] == 8
        out = cli(FLEET_HEADER_SHOW="banana")
        assert out.returncode == 2 and "FLEET_HEADER_SHOW" in out.stderr, out
    # U+2028 in a URL is a separator smuggle, rejected like whitespace
    href, why = hs.validate_url("https://example.com/a\u2028b")
    assert href is None and why

    print("test_hotspots PASS")


if __name__ == "__main__":
    main()
