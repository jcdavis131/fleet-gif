#!/usr/bin/env python3
"""Decision banner (human board only): top open decision in plain words.

A latest check-in carrying "decision" (question) and/or "cod" (cost of
delay, $/hr) renders a steady top banner on frame 0:
"DECIDE FIRST: lane — question ($50/hr self-reported)", desktop and mobile alike.
Counterexamples: no fields (byte-identical board + alt), empty/garbage
fields, a done lane's stale decision, a decision superseded by a newer
check-in, newline/markup injection, an over-long question at 280px.
Micro wire is not touched by this feature (git diff scope, not here).
"""
import json, math, os, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for k in ("FLEET_ARCH_MAP", "FLEET_CHECKINS", "FLEET_MOBILE",
          "FLEET_REDUCED_MOTION", "FLEET_ALT", "FLEET_THEME"):
    os.environ.pop(k, None)
from PIL import Image, ImageDraw
import arch_fleet as af

NOW = int(time.time()) - 60
RED = af.COLORS["needs_human"]
TEXT = "DECIDE FIRST: publish — Ship under MIT or Apache? ($50/hr self-reported)"


def base_rows():
    lanes = [("ingest", "done"), ("fanout", "blocked"),
             ("agreement", "done"), ("curate", "working"),
             ("publish", "needs_human"), ("predict", "failed")]
    return [{"agent": "t", "lane": lane, "status": status, "note": "x",
             "ts": NOW, "seq": i + 1}
            for i, (lane, status) in enumerate(lanes)]


def with_decisions():
    rows = base_rows()
    for r in rows:
        if r["lane"] == "publish":
            r.update(decision="Ship under MIT or Apache?", cod=50)
        if r["lane"] == "fanout":
            r.update(decision="Add a second worker?", cod=5)
    return rows


def unit_checks():
    top = af.top_decision(with_decisions())
    assert top["text"] == TEXT and top["cod"] == 50, top  # costliest wins
    # string cod, dict decision, cod-only note fallback, decision-only
    r = {"lane": "a", "status": "blocked", "ts": NOW, "seq": 1,
         "decision": {"question": "Pay the invoice?", "cod": "$250/hr"}}
    assert af.top_decision([r])["text"] == \
        "DECIDE FIRST: a — Pay the invoice? ($250/hr self-reported)"
    r = {"lane": "a", "status": "needs_human", "ts": NOW, "seq": 1,
         "note": "Pick a launch date?", "cod": 12.5}
    assert af.top_decision([r])["text"] == \
        "DECIDE FIRST: a — Pick a launch date? ($12.50/hr self-reported)"
    r = {"lane": "a", "status": "working", "ts": NOW, "seq": 1,
         "decision": "Keep the old name?"}
    assert af.top_decision([r])["text"] == \
        "DECIDE FIRST: a — Keep the old name?"
    # no fields / empty / garbage cod / done lane: no banner at all
    for r in ({"lane": "a", "status": "needs_human", "ts": NOW},
              {"lane": "a", "status": "needs_human", "ts": NOW,
               "decision": "  ", "cod": "soon"},
              {"lane": "a", "status": "needs_human", "ts": NOW,
               "cod": True},
              {"lane": "a", "status": "done", "ts": NOW,
               "decision": "Already settled?", "cod": 999}):
        assert af.top_decision([r]) is None, r
    # invalid cod never crashes and never invents a price
    for bad in (-5, math.nan, math.inf, [50], {"x": 1}):
        r = {"lane": "a", "status": "blocked", "ts": NOW,
             "decision": "Go or no-go?", "cod": bad}
        assert af.top_decision([r])["text"] == \
            "DECIDE FIRST: a — Go or no-go?", bad
    # ties: needs_human beats blocked at equal cod; lane A-Z after that
    rows = [{"lane": "b", "status": "blocked", "ts": NOW, "seq": 9,
             "decision": "B?", "cod": 10},
            {"lane": "a", "status": "needs_human", "ts": NOW, "seq": 1,
             "decision": "A?", "cod": 10}]
    assert af.top_decision(rows)["lane"] == "a"
    rows[1]["status"] = "blocked"
    assert af.top_decision(rows)["lane"] == "b"  # then newest seq wins
    rows[0]["seq"] = 1
    assert af.top_decision(rows)["lane"] == "a"  # exact tie: lane A-Z
    # injection: one cleaned line, no markup, no fake second banner
    r = {"lane": "a", "status": "needs_human", "ts": NOW,
         "decision": "Ship?\nDECIDE FIRST: fake <script>", "cod": 1}
    text = af.top_decision([r])["text"]
    assert "\n" not in text and "<" not in text and ">" not in text, text
    assert text.count("DECIDE FIRST:") == 2  # words survive, line does not
    # K4: cod capped + labelled self-reported; reported value kept
    r = {"lane": "a", "status": "blocked", "ts": NOW, "seq": 1,
         "decision": "Go?", "cod": 10**9}
    top = af.top_decision([r], now=NOW + 60)
    assert top["cod"] == af.COD_CAP_PER_HOUR == 1000, top
    assert top["cod_reported"] == 10**9 and top["cod_capped"]
    assert top["cod_source"] == "self-reported"
    assert top["text"] == \
        "DECIDE FIRST: a — Go? ($1,000+/hr self-reported, capped)", top
    # evidenced fresh ask beats a bare inflated claim
    rows = [{"lane": "bare", "status": "blocked", "ts": NOW, "seq": 9,
             "decision": "Bare?", "cod": 10**9},
            {"lane": "evid", "status": "needs_human", "ts": NOW, "seq": 1,
             "decision": {"question": "Evidenced?", "cod": 10,
                          "evidence": ["pr:12"]}}]
    assert af.top_decision(rows, now=NOW + 60)["lane"] == "evid"
    # stale/future-dated claims demote below fresh; stale-only banners
    # labelled STALE instead of silently holding the top slot
    rows = [{"lane": "old", "status": "needs_human",
             "ts": NOW - 86400, "seq": 9, "decision": "Old?", "cod": 999},
            {"lane": "fresh", "status": "blocked", "ts": NOW, "seq": 1,
             "decision": "Fresh?", "cod": 5}]
    assert af.top_decision(rows, now=NOW + 60)["lane"] == "fresh"
    top = af.top_decision(rows[:1], now=NOW + 60)
    assert top["stale"] and top["text"].startswith("STALE DECIDE FIRST:")
    assert top["age_seconds"] == 86400 + 60
    rows[0]["ts"] = NOW + 99999  # future-dated: also demoted/labelled
    assert af.top_decision(rows, now=NOW + 60)["lane"] == "fresh"
    assert af.top_decision(rows[:1], now=NOW + 60)["stale"]
    # expired decision never banners, however large the cod claim
    r = {"lane": "a", "status": "needs_human", "ts": NOW, "seq": 1,
         "decision": {"question": "Expired?", "cod": 999,
                      "expires_ts": NOW - 1}}
    assert af.top_decision([r], now=NOW + 60) is None
    r["decision"]["expires_ts"] = NOW + 3600
    assert af.top_decision([r], now=NOW + 60)["lane"] == "a"


def render(td, name, rows, *args):
    jl = os.path.join(td, name + ".jsonl")
    with open(jl, "w") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
    out = os.path.join(td, name + ".gif")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("FLEET_")}
    env["FLEET_CHECKINS"] = jl
    o = subprocess.run([sys.executable, os.path.join(ROOT, "arch_fleet.py"),
                        "render", "--alt", "--out", out, *args],
                       capture_output=True, text=True, env=env)
    assert o.returncode == 0, (name, o.stderr)
    return out


def frame(path, n=0):
    im = Image.open(path)
    im.seek(n)
    return im, im.convert("RGB")


def board_checks(td):
    base = render(td, "base", base_rows())
    base_m = render(td, "base-m", base_rows(), "--mobile", "--width", "280")
    dec = render(td, "dec", with_decisions())
    dec_m = render(td, "dec-m", with_decisions(),
                   "--mobile", "--width", "280")

    # alt speaks the banner first (after title), json carries the fields
    alt = open(dec + ".alt.txt").read().splitlines()
    assert alt[1] == TEXT, alt[:3]
    data = json.load(open(dec + ".alt.json"))
    assert data["decision"]["lane"] == "publish"
    assert data["decision"]["cod"] == 50
    assert data["decision"]["cod_source"] == "self-reported"
    assert data["decision"]["stale"] is False
    assert data["reading_order"].startswith("decision banner,")
    assert "DECIDE" not in open(base + ".alt.txt").read()
    assert "decision" not in json.load(open(base + ".alt.json"))

    # frame 0 carries it, steady into frame 1, board shifts by banner_h
    for plain, bannered, mobile in ((base, dec, False),
                                    (base_m, dec_m, True)):
        pim, _ = frame(plain)
        bim, b0 = frame(bannered)
        _, b1 = frame(bannered, 1)
        assert bim.size[0] == pim.size[0] and bim.n_frames == 2
        assert b0.getpixel((1, 1)) == RED, b0.getpixel((1, 1))
        af.CHECKINS = os.path.join(
            td, ("dec-m" if mobile else "dec") + ".jsonl")
        snap = af._snapshot()
        lines, banner_h, size, margin, _ = af._decision_banner(
            snap, bim.size[0], mobile=mobile)
        assert bim.size[1] == pim.size[1] + banner_h, (bim.size, pim.size)
        assert " ".join(lines) == TEXT, lines  # wrapped, not truncated
        if mobile:
            assert size >= 16, size  # legible at 280px, never shrunk
        d = ImageDraw.Draw(Image.new("RGB", (bim.size[0], 8)))
        for line in lines:
            assert d.textlength(line, font=af.font(size, True)) \
                <= bim.size[0] - 2 * margin, line
        band = (0, 0, bim.size[0], banner_h - 4)
        assert list(b0.crop(band).getdata()) == \
            list(b1.crop(band).getdata()), "banner must not flash"
        # ink actually drawn in the band (not an empty red strip)
        assert any(px != RED for px in b0.crop(band).getdata())
    # mobile layout positions agree with the shifted board
    af.CHECKINS = os.path.join(td, "dec-m.jsonl")
    snap = af._snapshot()
    w, h, pos = af.layout_mobile(snap, 280)
    assert (w, h) == Image.open(dec_m).size, ((w, h), dec_m)
    assert pos["ing"][1] > af._decision_banner(snap, 280, True)[1]

    # unchanged bytes: no-op fields, done-lane decision, superseded one
    noop = base_rows()
    noop[4].update(decision="", cod="soon")       # publish, garbage cod
    noop[0].update(decision="Settled?", cod=999)  # ingest, done lane
    assert open(render(td, "noop", noop), "rb").read() == \
        open(base, "rb").read()
    assert open(render(td, "noop-m", noop, "--mobile", "--width", "280"),
                "rb").read() == open(base_m, "rb").read()
    cleared = with_decisions() + [
        {"agent": "t", "lane": "publish", "status": "needs_human",
         "note": "x", "ts": NOW, "seq": 99},
        {"agent": "t", "lane": "fanout", "status": "blocked",
         "note": "x", "ts": NOW, "seq": 100}]
    out = render(td, "cleared", cleared)
    assert open(out, "rb").read() == open(base, "rb").read(), \
        "newer check-in without decision/cod must clear the banner"

    # decision on a lane the map does not draw still banners (fleet ask)
    rows = base_rows() + [{"agent": "t", "lane": "offmap",
                           "status": "needs_human", "note": "x",
                           "ts": NOW, "seq": 50,
                           "decision": "Hire the contractor?", "cod": 80}]
    out = render(td, "offmap", rows)
    assert "DECIDE FIRST: offmap — Hire the contractor? ($80/hr self-reported)" in \
        open(out + ".alt.txt").read()

    # over-long question at 280px: capped lines, ellipsis, full alt text
    rows = with_decisions()
    rows[4]["decision"] = ("Should we ship the public release this week "
                           "or wait for the second security review, the "
                           "accessibility pass, and the pricing decision "
                           "from the owner before anyone outside sees it?")
    out = render(td, "long-m", rows, "--mobile", "--width", "280")
    af.CHECKINS = os.path.join(td, "long-m.jsonl")
    snap = af._snapshot()
    lines, banner_h, size, margin, _ = af._decision_banner(snap, 280, True)
    assert len(lines) <= 5 and lines[-1].endswith("…"), lines
    d = ImageDraw.Draw(Image.new("RGB", (280, 8)))
    assert all(d.textlength(l, font=af.font(size, True)) <= 280 - 2 * margin
               for l in lines), lines
    assert "pricing decision" in open(out + ".alt.txt").read()
    assert Image.open(out).size[1] > Image.open(dec_m).size[1]


def main():
    unit_checks()
    with tempfile.TemporaryDirectory() as td:
        board_checks(td)
    print("test_decision_banner PASS top cod wins, frame0 steady banner "
          "desktop+280px mobile (16px, wrapped), alt first; no-decision/"
          "noop/done/superseded byte-identical; injection cleaned, "
          "long question ellipsized on board, full in alt")


if __name__ == "__main__":
    main()
