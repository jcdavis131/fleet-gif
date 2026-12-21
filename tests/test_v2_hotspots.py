#!/usr/bin/env python3
"""Hotspots v2: geometry parity with main.rs HEAD, pinned against a
GIF freshly rendered from main.rs in this test (never a shipped demo
asset, which goes stale the moment the renderer moves).

Covers: legend 56, needs/failed ask rows, oldest-waiting exception
order, fresh-only WORKING header, scalable SVG as the primary HTML
board, summary-row member targets, https-only + mutate-looking-GET
URL safety (block hard shapes, warn soft ones), companion refresh
meta, and >=44px tap rows in the HTML overlay scaling. Adversarial
parity (panel kills): seq negative/float, ts float/string, numeric
note, nested duplicate keys, and BOM rows are bad rows in BOTH the
GIF and the manifest (errors>0, same size/display), ALL DONE is
suppressed when errors>0, curly/spaced negation (don’t / do n't)
never inverts an ask, and verb-shaped URLs (approve-all/.json/
;param/camelCase/purge/reset/send-money) are blocked or warned.
Panel2 kills: negation anywhere in the clause (not just the last
five words) in both renderers, refund/void/drain/unlock/ban/
suspend URLs blocked, session regex is fullmatch (trailing
newline rejected, not quoted into a different id).
Stdlib only (rustc only for the fresh-render parity section).
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import hotspots as hs

NOW = 1797523440


def cell(agent="a", lane="x", status="working", ts=NOW, note="n", **kw):
    return {"agent": agent, "lane": lane, "status": status,
            "note": note, "ts": ts, "seq": 0, **kw}


def manifest(cells, errors=0, **kw):
    return hs.build_manifest(cells, now=NOW, errors=errors, **kw)


def assert_geometry(m):
    W, H = m["image"]["width"], m["image"]["height"]
    assert m["geometry"]["legend_h"] == 56
    assert m["geometry"]["legend_y"] + 56 == H
    prev_bottom = None
    for r in m["rows"]:
        assert 0 <= r["x"] and r["x"] + r["w"] <= W, r
        assert 0 <= r["y"] and r["y"] + r["h"] <= H, r
        assert r["w"] == W - 2 * hs.ROW_MARGIN and r["h"] == hs.ROW_H
        if prev_bottom is not None:
            assert r["y"] >= prev_bottom, ("overlap", r)
        prev_bottom = r["y"] + r["h"]
    if m["rows"]:
        assert m["rows"][-1]["y"] + hs.ROW_H + hs.LEGEND_GAP + 56 == H
    for a in m["hotspots"]:
        assert 0 <= a["x"] and a["x"] + a["w"] <= W, a
        assert 0 <= a["y"] and a["y"] + a["h"] <= H, a
        for b in m["hotspots"]:
            if a is b:
                continue
            overlap = (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
                       and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"])
            assert not overlap, (a, b)


# ----------------------------------------------------------------------
# Fresh-render parity: build main.rs, render each scenario at NOW,
# manifest must match the GIF's logical screen size + display rows.
# ----------------------------------------------------------------------
def fresh_render_parity():
    scenarios = {}
    scenarios["mixed"] = [
        cell(lane="needs", status="needs_human", note="TAP: approve budget?",
             url="https://example.com/s/1"),
        cell(lane="failed", status="failed", note="build broke on main",
             session="f1"),
        cell(lane="blocked", status="blocked"),
        cell(lane="stale", ts=NOW - 901),
        cell(lane="fresh"),
        cell(lane="expired", status="expired", ts=NOW - 7200),
        cell(lane="d1", status="done", url="https://example.com/d1"),
        cell(lane="d2", status="done", url="https://example.com/d2"),
    ]
    scenarios["cap+ask+summary"] = [
        cell(lane="n%02d" % i, status="needs_human", ts=NOW - 4000 + i * 60,
             note="tap: decide %d" % i,
             url="https://example.com/%d" % i) for i in range(40)
    ] + [cell(lane="done%02d" % i, status="done",
              url="https://example.com/done%d" % i) for i in range(25)]
    wide = []
    for status, n, ts in (("needs_human", 111, NOW), ("failed", 222, NOW),
                          ("blocked", 333, NOW), ("working", 555, NOW - 1000),
                          ("expired", 666, NOW - 7200), ("working", 444, NOW),
                          ("done", 777, NOW)):
        wide += [cell(agent="w", lane="%s-%d" % (status, i), status=status,
                      ts=ts, note="") for i in range(n)]
    # dedup key is agent/lane: the two working groups need distinct lanes
    seen = {}
    for c in wide:
        if c["lane"] in seen:
            c["lane"] += "-fresh"
        seen[c["lane"]] = c
    scenarios["wide-header"] = wide
    scenarios["empty"] = []

    # tempdir under ROOT: /tmp is a small tmpfs on some boxes and a
    # rustc build there dies with ENOSPC (same pattern as test_grid)
    with tempfile.TemporaryDirectory(dir=ROOT,
                                     prefix=".hotspots-v2-") as td:
        binp = os.environ.get("FLEET_GIF_BIN")
        if not binp:
            rustc = shutil.which("rustc") or os.path.expanduser(
                "~/.cargo/bin/rustc")
            if not os.path.exists(rustc):
                print("SKIP fresh-render parity: no rustc and no "
                      "FLEET_GIF_BIN (geometry constants still pinned)")
                return
            binp = os.path.join(td, "fleet-gif")
            subprocess.run([rustc, "-C", "opt-level=1", "-o", binp,
                            os.path.join(ROOT, "main.rs")],
                           check=True, capture_output=True, text=True,
                           env={**os.environ, "TMPDIR": td})
        env = {k: v for k, v in os.environ.items()
               if k not in ("FLEET_MICRO", "FLEET_THEME", "FLEET_HEADER_SHOW")}
        for name, cells in scenarios.items():
            jl = os.path.join(td, name + ".jsonl")
            gif = os.path.join(td, name + ".gif")
            with open(jl, "w") as fh:
                for c in cells:
                    fh.write(json.dumps(c) + "\n")
            out = subprocess.run([binp, jl, gif, str(NOW)], check=True,
                                 capture_output=True, text=True,
                                 cwd=td, env=env).stdout
            with open(gif, "rb") as fh:
                head = fh.read(10)
            assert head[:6] in (b"GIF89a", b"GIF87a"), name
            gif_w, gif_h = struct.unpack("<HH", head[6:10])
            m = hs.manifest_for_file(jl, now=NOW)
            assert (m["image"]["width"], m["image"]["height"]) == \
                (gif_w, gif_h), (name, m["image"], gif_w, gif_h, out)
            disp = int(re.search(r"display=(\d+)", out).group(1))
            assert len(m["rows"]) == disp, (name, len(m["rows"]), disp, out)
            assert_geometry(m)
        # Adversarial raw rows: GIF and manifest must agree, fail-
        # visible. Every bad shape is an error row in both (same
        # errors count, size, display rows), never green in one and
        # red in the other; ALL DONE never headlines over errors.
        def raw(**kw):
            row = {"agent": "a", "lane": "x", "status": "done",
                   "note": "ok", "ts": NOW}
            row.update(kw)
            return json.dumps(row)
        adversarial = {
            "seq-negative": (raw(seq=-1), 1),
            "seq-float": (raw(seq=1.5), 1),
            "seq-float-int": (raw(seq=2.0), 1),
            "seq-string": (raw(seq="5"), 1),
            "ts-float": (raw(ts=NOW + 0.5), 1),
            "ts-string": (raw(ts=str(NOW)), 1),
            "ts-exponent": ('{"agent":"a","lane":"x","status":"done",'
                            '"note":"ok","ts":1.79752344e9}', 1),
            "note-numeric": (raw(status="needs_human", note=123), 1),
            "note-bool": (raw(status="needs_human", note=True), 1),
            "agent-numeric": (raw(agent=123), 1),
            "nested-dup": ('{"agent":"a","lane":"x","status":"done",'
                           '"note":"ok","ts":%d,'
                           '"meta":{"k":1,"k":2}}' % NOW, 1),
            "nested-shadow": (raw(meta={"status": "needs_human"}), 1),
            "nested-list-dup": (raw(meta=[{"k": 1}, {"k": 2}]), 1),
            "nested-only-ts": ('{"agent":"a","lane":"x",'
                               '"status":"done","note":"ok",'
                               '"meta":{"ts":%d}}' % NOW, 1),
            "bom-done": ("\ufeff" + raw(), 1),
            "bom-then-done": ("\ufeff" + raw(lane="bad") + "\n"
                              + raw(lane="good"), 1),
            "torn-plus-done": (raw() + "\ngarbage torn append", 1),
            "curly-negation": (raw(status="needs_human",
                                   note="don\u2019t tap: merge"), 0),
            "spaced-negation": (raw(status="needs_human",
                                    note="do n't tap: merge"), 0),
            # panel2: negator >5 words before "tap", same clause
            "long-negation": (raw(
                status="needs_human",
                note="do not under any circumstances whatsoever "
                     "at all tap: merge"), 0),
            "control-done": (raw(), 0),
        }
        manifests = {}
        for name, (content, want_errors) in adversarial.items():
            jl = os.path.join(td, name + ".jsonl")
            gif = os.path.join(td, name + ".gif")
            with open(jl, "wb") as fh:
                fh.write(content.encode("utf-8") + b"\n")
            out = subprocess.run([binp, jl, gif, str(NOW)], check=True,
                                 capture_output=True, text=True,
                                 cwd=td, env=env).stdout
            with open(gif, "rb") as fh:
                gif_w, gif_h = struct.unpack("<HH", fh.read(10)[6:10])
            m = hs.manifest_for_file(jl, now=NOW)
            manifests[name] = m
            gif_errors = int(re.search(r"errors=(\d+)", out).group(1))
            assert gif_errors == m["errors"] == want_errors, \
                (name, out, m["errors"])
            assert (m["image"]["width"], m["image"]["height"]) == \
                (gif_w, gif_h), (name, m["image"], gif_w, gif_h, out)
            disp = int(re.search(r"display=(\d+)", out).group(1))
            assert len(m["rows"]) == disp, (name, len(m["rows"]), disp, out)
            if want_errors:
                assert "red=true" in out, (name, out)
                assert m["header_lines"][0] != "ALL DONE", \
                    (name, m["header_lines"])
            assert_geometry(m)
        # torn row beside a done lane: BAD ROWS headlines, counts sum
        m = manifests["torn-plus-done"]
        assert m["header_lines"][0] == "BAD ROWS", m["header_lines"]
        assert m["header_lines"][2].startswith("1 DONE  DEC"), \
            m["header_lines"]
        assert manifests["control-done"]["header_lines"][0] == "ALL DONE"
        # negated asks show the whole note in the manifest rows too
        assert [r["label"] for r in manifests["curly-negation"]["rows"]] == \
            ["A/X", "DON'T TAP: MERGE"]
        assert [r["label"] for r in manifests["spaced-negation"]["rows"]] == \
            ["A/X", "DO N'T TAP: MERGE"]
        # whole note (truncated), never the inverted bare "MERGE"
        assert [r["label"] for r in manifests["long-negation"]["rows"]] == \
            ["A/X", "DO NOT UNDER ANY CIRCUMSTAN.."]
        # header hidden by theme: rows shift up exactly like main.rs
        theme = os.path.join(td, "theme.json")
        with open(theme, "w") as fh:
            json.dump({"header": {"show": False}}, fh)
        jl = os.path.join(td, "mixed.jsonl")
        gif = os.path.join(td, "noheader.gif")
        out = subprocess.run([binp, "--theme", theme, jl, gif, str(NOW)],
                             check=True, capture_output=True, text=True,
                             cwd=td, env=env).stdout
        with open(gif, "rb") as fh:
            gif_w, gif_h = struct.unpack("<HH", fh.read(10)[6:10])
        m = hs.manifest_for_file(jl, now=NOW, header_show=False)
        assert (m["image"]["width"], m["image"]["height"]) == (gif_w, gif_h), \
            (m["image"], gif_w, gif_h, out)
        assert m["rows"][0]["y"] == 8
    print("fresh-render parity OK (%d scenarios + %d adversarial "
          "+ header-hidden)" % (len(scenarios), len(adversarial)))


def main():
    os.environ.pop("FLEET_HEADER_SHOW", None)
    fresh_render_parity()

    # 1. Legend 56 + ask rows (needs/failed only), same tap target,
    #    count 0, own pitch slot; blocked/working notes get no ask row.
    fleet = [
        cell(lane="needs", status="needs_human",
             note="TAP: approve budget?", url="https://example.com/s/1"),
        cell(lane="failed", status="failed", note="build broke on main",
             session="f1"),
        cell(lane="blocked", status="blocked", note="tap: unblock me"),
        cell(lane="fresh", note="tap: look at me"),
        cell(lane="quiet", status="needs_human", note="",
             url="https://example.com/q"),
    ]
    m = manifest(fleet)
    assert m["schema"] == "fleet-gif/hotspots@2"
    assert [(r["lane"], r["label"], r["note_row"]) for r in m["rows"]] == [
        ("needs", "A/NEEDS", False), ("needs", "APPROVE BUDGET?", True),
        ("quiet", "A/QUIET", False),
        ("failed", "A/FAILED", False),
        ("failed", "BUILD BROKE ON MAIN", True),
        # blocked earns an ask row only from a named TAP ask
        ("blocked", "A/BLOCKED", False), ("blocked", "UNBLOCK ME", True),
        ("fresh", "A/FRESH", False)], \
        [(r["lane"], r["label"]) for r in m["rows"]]
    ask = m["rows"][1]
    assert ask["count"] == 0 and ask["href"] == "https://example.com/s/1"
    assert ask["y"] == m["rows"][0]["y"] + hs.ROW_PITCH
    assert sum(r["count"] for r in m["rows"]) == 5
    # ask text rules: tap forms, meaning-bearing chars kept, negation
    # guard (never extract the inverted ask), explicit-only for blocked
    assert hs._ask_label("please tap merge it now", 400) == "MERGE IT NOW"
    assert hs._ask_label("tap to approve", 400) == "APPROVE"
    assert hs._ask_label("ship: v2.0 + docs > blog!", 400) == \
        "SHIP: V2.0 + DOCS > BLOG!"
    assert hs._ask_label("cost <$5?", 400) == "COST <$5?"
    assert hs._ask_label("do not tap: merge", 400) == "DO NOT TAP: MERGE"
    assert hs._ask_label("don\u2019t tap: merge", 400) == "DON'T TAP: MERGE"
    assert hs._ask_label("do n't tap: merge", 400) == "DO N'T TAP: MERGE"
    assert hs._ask_label("do n\u2019t tap: merge", 400) == "DO N'T TAP: MERGE"
    assert hs._ask_label("can\u2019t tap: merge", 400) == "CAN'T TAP: MERGE"
    assert hs._ask_label("don t tap: merge", 400) == "DON T TAP: MERGE"
    # panel2: negation anywhere in the clause, however far back --
    # a five-word window inverted all of these to bare "MERGE"
    assert hs._ask_label(
        "do not under any circumstances whatsoever at all tap: merge",
        400) == "DO NOT UNDER ANY CIRCUMSTAN.."
    assert hs._ask_label(
        "never in a million years would we ever tap: merge",
        400) == "NEVER IN A MILLION YEARS.."
    assert hs._ask_label(
        "don t under any circumstances whatsoever at all tap: merge",
        400) == "DON T UNDER ANY CIRCUMSTANC.."
    assert hs._ask_label(
        "please do not in any way shape or form tap: merge",
        400).startswith("PLEASE DO NOT")
    # ...but negation in an earlier clause still does not block
    assert hs._ask_label("tests not green; tap: rerun", 400) == "RERUN"
    assert hs._ask_label("not green. tap: rerun", 400) == "RERUN"
    assert hs._ask_label("waiting on ci", 400, True) == ""
    assert hs._ask_label("untap: x", 400) == "UNTAP: X"
    long_ask = hs._ask_label("decide whether the quarterly budget "
                             "proposal ships today", 400)
    assert len(long_ask) <= 29 and long_ask.endswith(".."), long_ask
    # lane label: WORD_X geometry, 24 chars at width 400, age reserved
    m = manifest([cell(agent="scout", lane="a-very-long-lane-name-here",
                       ts=NOW - 154 * 60)])
    assert m["rows"][0]["label"] == "SCOUT/A-VERY-LONG-LANE.."
    assert len(m["rows"][0]["label"]) == 24
    assert m["rows"][0]["age"] == "2H"
    assert_geometry(m)

    # 2. Oldest-waiting order for exceptions; identity for the rest.
    fleet = [
        cell(lane="aaa", status="needs_human", ts=NOW - 60, note=""),
        cell(lane="zzz", status="needs_human", ts=NOW - 3600, note=""),
        cell(lane="mmm", status="needs_human", ts=NOW - 1800, note=""),
        cell(lane="bbb", status="blocked", ts=NOW - 60, note=""),
        cell(lane="yyy", status="blocked", ts=NOW - 3600, note=""),
        cell(lane="aaa", status="working", ts=NOW - 60, note=""),
        cell(lane="zzz", status="working", ts=NOW - 600, note=""),
    ]
    m = manifest(fleet)
    assert [r["lane"] for r in m["rows"]] == \
        ["zzz", "mmm", "aaa", "yyy", "bbb", "aaa", "zzz"], \
        [r["lane"] for r in m["rows"]]
    # under the cap: newest exception named + oldest waiting, displayed
    # oldest-first (newest last), summary folds the middle
    fleet = [cell(lane="n%02d" % i, status="needs_human",
                  ts=NOW - 4000 + i * 60, note="",
                  url="https://example.com/%d" % i) for i in range(40)]
    m = manifest(fleet)
    named = [r["lane"] for r in m["rows"] if not r["summary"]]
    assert named == ["n%02d" % i for i in range(17)] + ["n39"], named
    summ = m["rows"][-1]
    assert summ["label"] == "+22 MORE NEED YOU" and summ["href"] is None
    assert [t["lane"] for t in summ["targets"]] == \
        ["n%02d" % i for i in range(17, 39)]
    assert summ["age"] == "49M"  # oldest folded lane's wait (2980s)
    assert_geometry(m)

    # 3. Fresh-only WORKING header: stale counted apart, sums to rows.
    fleet = [cell(lane="fresh1"), cell(lane="fresh2"),
             cell(lane="stale1", ts=NOW - 901),
             cell(lane="stale2", ts=NOW - 2000),
             cell(lane="stale3", ts=NOW - 3000),
             cell(lane="done1", status="done")]
    m = manifest(fleet)
    # headline band (STALE) not repeated; WORKING fresh only; dated stamp
    assert m["header_lines"] == ["3 STALE", "0 BLOCKED  2 WORKING",
                                 "1 DONE  DEC 17 16:04Z"], m["header_lines"]
    assert m["counts"]["working"] == 5
    assert m["counts"]["working_fresh"] == 2
    assert m["counts"]["stale"] == 3
    # headline FAILED not repeated on line 2 either
    m = manifest([cell(lane="f", status="failed", note=""),
                  cell(lane="w")])
    assert m["header_lines"][0] == "1 FAILED"
    assert m["header_lines"][1] == "0 BLOCKED  1 WORKING"

    # 4. URL safety: https only; mutate-looking GETs blocked, soft
    #    shapes warned; session fallback still rescues a blocked url.
    for u in ("https://example.com/s/1", "HTTPS://Example.com/Path",
              "https://example.com/pull/123", "session:abc-123"):
        href, why = hs.validate_url(u)
        assert href and why is None, (u, why)
    blocked = [
        "http://example.com/s/1", "http://localhost:8765/a",
        "https://example.com/approve", "https://example.com/reject",
        "https://example.com/lanes/x/delete",
        "https://example.com/merge/abc123token",
        "https://example.com/deploy/prod-2026",
        "https://example.com/session/1?action=approve",
        "https://example.com/session/1?do=delete",
        "https://example.com/session/1?approve=1",
        "https://example.com/confirm?token=abc123",
        "https://example.com/webhooks/fleet",
        "javascript:alert(1)", "//evil.example/x",
        # verb shapes: decoration must not slip the action past
        "https://example.com/approve-all",
        "https://example.com/approve.json",
        "https://example.com/approve;jsessionid=abc",
        "https://example.com/s/1;approve",
        "https://example.com/s;action=approve",
        "https://example.com/approveAll",
        "https://example.com/approveALL",
        "https://example.com/deleteUser/abc123token",
        "https://example.com/purge",
        "https://example.com/purge-all",
        "https://example.com/reset",
        "https://example.com/reset-password",
        "https://example.com/send-money",
        "https://example.com/sendMoney",
        "https://example.com/send/money",
        "https://example.com/approve/all",
        "https://example.com/s?approve-all=1",
        "https://example.com/s?purge=1",
        "https://example.com/s?action=sendMoney",
        "https://example.com/webhookEndpoint",
        # panel2 verbs: terminal, /verb/<id>, camel, ?action= shapes
        "https://example.com/refund",
        "https://example.com/void",
        "https://example.com/drain",
        "https://example.com/unlock",
        "https://example.com/ban",
        "https://example.com/suspend",
        "https://example.com/refund/abc123token",
        "https://example.com/suspendUser",
        "https://example.com/ban-user",
        "https://example.com/session/1?action=refund",
        "https://example.com/session/1?action=ban",
        "https://example.com/s?unlock=1",
    ]
    for u in blocked:
        href, why = hs.validate_url(u)
        assert href is None and why, u
    assert "https only" in hs.validate_url("http://example.com")[1]
    assert "mutate-looking" in hs.validate_url(
        "https://example.com/approve")[1]
    for u in ("https://example.com/confirm",
              "https://example.com/cancel",
              "https://example.com/cancel-all",
              "https://example.com/confirm.json",
              "https://example.com/merge/queue",
              "https://example.com/approve-all/session/1",
              "https://example.com/purge/queue",
              "https://example.com/s?next=/approve",
              "https://example.com/s/1?token=abc"):
        href, why = hs.validate_url(u)
        assert href and why is None, (u, why)
        assert hs.link_warning(href), u
    assert hs.link_warning("https://example.com/s/1") is None
    # exact tokens only: noun/adjective pages stay clean, unwarned
    # (banner/drainage are not ban/drain actions)
    for u in ("https://example.com/approved",
              "https://example.com/merger",
              "https://example.com/banner",
              "https://example.com/drainage",
              "https://example.com/session.json"):
        href, why = hs.validate_url(u)
        assert href and why is None and hs.link_warning(href) is None, u
    assert hs.link_warning("session:abc") is None
    # panel2: session regex fullmatch -- a trailing newline must be
    # rejected, not validated then quoted into "session:abc%0A"
    assert hs.validate_session("abc-123") == ("session:abc-123", None)
    for bad in ("abc\n", "abc\r", "abc\nxyz", "session:abc\n"):
        href, why = hs.validate_session(bad)
        assert href is None and why, (bad, href)
        href, why = hs.validate_url(
            bad if bad.startswith("session:") else "session:" + bad)
        assert href is None and why, (bad, href)
    # blocked url falls back to session; rejection + warning recorded
    m = manifest([
        cell(lane="gate", status="needs_human", note="",
             url="https://example.com/approve?token=x", session="gate-1"),
        cell(lane="soft", url="https://example.com/confirm"),
    ])
    assert m["rows"][0]["href"] == "session:gate-1"
    assert "mutate" in m["rejected_links"][0]["reason"] or \
        "signed" in m["rejected_links"][0]["reason"]
    assert m["rows"][1]["href"] == "https://example.com/confirm"
    assert m["rows"][1]["warning"] and len(m["link_warnings"]) == 1
    page = hs.render_html(m)
    assert "Link warnings" in page and "Rejected links" in page
    assert 'rel="noopener noreferrer"' in page

    # 5. Summary member targets: small summary segments the rectangle
    #    per member; dense summary anchors to a 44px member list.
    fleet = [cell(lane="d%d" % i, status="done",
                  url="https://example.com/d%d" % i) for i in range(3)]
    m = manifest(fleet)
    row = m["rows"][0]
    assert row["summary"] and row["href"] is None
    assert [t["lane"] for t in row["targets"]] == ["d0", "d1", "d2"]
    segs = [h for h in m["hotspots"] if h["summary"]]
    assert [(h["x"], h["w"]) for h in segs] == [(8, 128), (136, 128),
                                                (264, 128)]
    assert [h["href"] for h in segs] == \
        ["https://example.com/d%d" % i for i in range(3)]
    svg = hs.render_svg(m)  # standalone: segments are the targets
    root = ET.fromstring(svg)
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert [a.get("href") for a in root.findall("s:a", ns)] == \
        ["https://example.com/d%d" % i for i in range(3)]
    assert 'viewBox="0 0 400 %d"' % m["image"]["height"] in svg
    assert "min-width:880px" in svg  # 400 * 44/20: rows >=44px
    page = hs.render_html(m)  # HTML: summary anchors to member list
    assert 'href="#members-0"' in page
    assert 'id="members-0"' in page
    assert "DONE 3 LANES — member lanes" in page
    # dense summary: no sub-44px segments, targets still all listed
    fleet = [cell(lane="d%02d" % i, status="done",
                  url="https://example.com/d%d" % i) for i in range(25)]
    m = manifest(fleet)
    assert len(m["rows"][0]["targets"]) == 25
    assert [h for h in m["hotspots"] if h["summary"]] == []
    page = hs.render_html(m)
    assert 'href="#members-0"' in page and 'id="members-0"' in page
    assert page.count("https://example.com/d") >= 25
    assert_geometry(m)

    # 6. HTML companion: SVG primary, image-map fallback, >=44px tap
    #    rows, refresh meta (default/custom/off), CLI flag.
    m = manifest([cell(url="https://example.com/s/1")])
    page = hs.render_html(m)
    assert page.index("<svg") < page.index('usemap="#fleet-map"')
    assert 'class="board"><svg' in page
    assert "<details><summary>Image-map fallback" in page
    assert "min-width:880px" in page
    assert hs.min_display_width(400) == 880
    assert hs.min_display_width(454) == 999  # ceil(454*44/20)
    # displayed row height at min width is >=44 by construction
    assert hs.ROW_H * hs.min_display_width(400) / 400 >= 44
    assert "min-height:44px" in page  # lane/member link rows
    assert '<meta http-equiv="refresh" content="60">' in page
    assert m["refresh_s"] == 60
    assert '<meta http-equiv="refresh" content="15">' in \
        hs.render_html(m, refresh_s=15)
    assert "http-equiv=\"refresh\"" not in hs.render_html(m, refresh_s=0)
    m0 = manifest([cell()], refresh_s=0)
    assert "http-equiv=\"refresh\"" not in hs.render_html(m0)
    try:
        manifest([cell()], refresh_s=-1)
        raise AssertionError("negative refresh accepted")
    except ValueError:
        pass
    with tempfile.TemporaryDirectory(dir=ROOT,
                                     prefix=".hotspots-v2-") as td:
        jl = os.path.join(td, "checkins.jsonl")
        with open(jl, "w") as fh:
            fh.write(json.dumps(
                {"agent": "scout", "lane": "gate",
                 "status": "needs_human", "note": "tap: ship it",
                 "ts": NOW, "url": "https://example.com/s/1"}) + "\n")
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "hotspots.py"), jl,
             "--gif", os.path.join(td, "fleet.gif"), "--now", str(NOW),
             "--refresh-seconds", "30"],
            capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        with open(os.path.join(td, "fleet.hotspots.json")) as fh:
            doc = json.load(fh)
        assert doc["schema"] == "fleet-gif/hotspots@2"
        assert doc["refresh_s"] == 30
        assert doc["geometry"]["legend_h"] == 56
        assert [r["label"] for r in doc["rows"]] == \
            ["SCOUT/GATE", "SHIP IT"]
        with open(os.path.join(td, "fleet.hotspots.html")) as fh:
            page = fh.read()
        assert '<meta http-equiv="refresh" content="30">' in page
        assert page.index("<svg") < page.index('usemap="#fleet-map"')
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "hotspots.py"), jl,
             "--now", str(NOW), "--refresh-seconds", "-5",
             "--stdout", "html"], capture_output=True, text=True)
        assert out.returncode == 2, out

    print("test_v2_hotspots PASS")


if __name__ == "__main__":
    main()
