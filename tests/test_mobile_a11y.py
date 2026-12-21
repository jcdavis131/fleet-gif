#!/usr/bin/env python3
"""Mobile (<=480px vertical, large text) + a11y (static PNG, alt txt/json,
reduced-motion single frame, legible triage header on frame 0).

Hermetic: synthetic spec + synthetic checkins in a temp dir, no network.
Counterexamples included: width out of bounds, white-on-yellow header,
alt going stale after an update, reduced-motion board stacking frames.
"""
import copy, json, os, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PIL import Image, ImageDraw
import flowchart as fc

SPEC = {"title": "Anybody architecture pipeline with a deliberately long title",
        "stages": [
            {"stage": "IN", "cells": [
                {"wire": "a", "component": "Ingest", "metric": "1k/s",
                 "bar": "gate", "status": "working"},
                {"wire": "b", "component": "Store", "metric": "db",
                 "bar": "gate", "status": "blocked"}]},
            {"stage": "OUT", "cells": [
                {"wire": "c", "component": "Serve", "metric": "api",
                 "bar": "gate", "status": "done"},
                {"wire": "d", "component": "Publish", "metric": "ship?",
                 "bar": "your call", "status": "needs_human"},
                {"wire": "e", "component": "Audit", "metric": "79",
                 "bar": "kill <85", "status": "failed"}]}],
        "sessions": [{"wire": "main", "component": "Main chat",
                      "metric": "always-on", "bar": "chief", "status": "working"}]}
RED = (210, 35, 35)


def header_px(path):
    im = Image.open(path); im.seek(0)  # first frame alone = whole story
    return im.convert("RGB").getpixel((1, 12))


def flowchart_checks(td):
    # mobile geometry: narrow, vertical (same x, rising y), large text
    w, h, pos = fc.layout_mobile(SPEC)
    assert w == 400 and w <= 480 and h > w, (w, h)
    assert pos["a"][0] == pos["b"][0] == fc.MOBILE_MARGIN
    assert pos["a"][1] < pos["b"][1] < pos["c"][1] < pos["main"][1]
    assert fc._ink_on(fc.COLORS["header_warn"]) == (0, 0, 0)  # never white-on-yellow
    assert fc.MOBILE_FONTS["component"] >= 16 and fc.MOBILE_FONTS["triage"] >= 16
    for bad_width in (279, 481, 800, "400"):
        try:
            fc.layout_mobile(SPEC, bad_width); assert False, bad_width
        except SystemExit:
            pass
    # triage header: full words, every line fits the canvas, alert on frame 0
    hdr = fc._mobile_header(SPEC, w)
    triage = " ".join(hdr["triage_lines"])
    for label in ("NEEDS YOU 1", "FAILED 1", "BLOCKED 1", "WORKING 2", "DONE 1"):
        assert label in triage, triage
    d = ImageDraw.Draw(Image.new("RGB", (w, 8)))
    for line in hdr["title_lines"] + hdr["triage_lines"]:
        fnt = fc.font(18 if line in hdr["title_lines"] else 16, True)
        assert d.textlength(line, font=fnt) <= w - 2 * fc.MOBILE_MARGIN, line

    out = os.path.join(td, "m.gif")
    (mw, mh), counts, _ = fc.render(copy.deepcopy(SPEC), out, mobile=True, alt=True)
    assert mw <= 480 and counts == {"working": 2, "blocked": 1, "done": 1,
                                     "needs_human": 1, "failed": 1}, counts
    assert header_px(out) == RED and Image.open(out).n_frames == 1
    # mobile stacking still works and patches the FULL header width:
    # resolving needs_human+failed must repaint the left edge, not just counts
    fc.stack_update(SPEC, out, "d", "done", "shipped")
    fc.stack_update(SPEC, out, "e", "done", "fixed")
    im = Image.open(out); assert im.n_frames == 5, im.n_frames
    im.seek(im.n_frames - 1)
    assert im.convert("RGB").getpixel((1, 12)) != RED  # now WARN (blocked)
    # alt sidecars tracked the updates (never describe the previous state)
    alt = open(os.path.join(td, "m.gif.alt.txt")).read()
    assert "NEEDS YOU 0" in alt and "FAILED 0" in alt and "Publish [d] done" in alt, alt

    # reduced motion: single frame forever, alt + GIF comment stay fresh
    rout = os.path.join(td, "r.gif")
    fc.render_reduced_motion(copy.deepcopy(SPEC), rout, mobile=True)
    assert Image.open(rout).n_frames == 1 and header_px(rout) == RED
    fc.stack_update(SPEC, rout, "d", "done", "shipped")
    im = Image.open(rout)
    assert im.n_frames == 1, "reduced-motion board stacked a frame"
    assert b"NEEDS YOU 0" in im.info.get("comment", b""), im.info
    assert "NEEDS YOU 0" in open(os.path.join(td, "r.gif.alt.txt")).read()
    st = json.load(open(rout + ".state.json"))
    assert st["_mobile"] and st["_reduced_motion"] and st["_alt"], st

    # static PNG + alt txt/json: triage order, attention first, every cell
    png = os.path.join(td, "s.png")
    info = fc.export_static(SPEC, png, mobile=True, width=360)
    im = Image.open(png)
    assert im.format == "PNG" and im.size[0] == 360 and info["frames"] == 1
    txt = open(info["alt_txt"]).read()
    order = [txt.index(s) for s in ("NEEDS YOU", "FAILED", "BLOCKED", "WORKING", "DONE")]
    assert order == sorted(order), txt
    assert txt.index("Needs attention first:") < txt.index("Stages in reading order:")
    for wire in ("a", "b", "c", "d", "e", "main"):
        assert f"[{wire}]" in txt, (wire, txt)
    data = json.load(open(info["alt_json"]))
    assert data["health"] == "alert" and data["counts"]["needs_human"] == 1
    assert [c["wire"] for c in data["attention"]] == ["d", "e", "b"], data["attention"]
    assert data["alt_text"] == txt
    assert im.text.get("Description", "") == txt, "PNG Description != sidecar alt"
    assert json.load(open(info["alt_json"]))["alt_text"] == txt
    assert not os.path.exists(png + ".state.json"), "export must not write state"

    # desktop preserved: animated stacking, counts, opt-in alt freshness
    dout = os.path.join(td, "d.gif")
    (dw, _), dcounts, base = fc.render(copy.deepcopy(SPEC), dout, alt=True)
    assert dw > 480 and dcounts == counts
    assert 0 < fc.stack_update(SPEC, dout, "a", "done", "2k/s") < base
    assert Image.open(dout).n_frames == 3
    assert "Ingest [a] done" in open(os.path.join(td, "d.gif.alt.txt")).read()

    # CLI: export + mobile reduced-motion render + alt print
    spec_path = os.path.join(td, "spec.json")
    json.dump(SPEC, open(spec_path, "w"))
    o = subprocess.run([sys.executable, os.path.join(ROOT, "flowchart.py"),
                        "export", spec_path, os.path.join(td, "cli.png"),
                        "--mobile", "--width", "320"],
                       capture_output=True, text=True)
    assert o.returncode == 0, o.stderr
    assert Image.open(os.path.join(td, "cli.png")).size[0] == 320
    assert os.path.exists(os.path.join(td, "cli.png.alt.json"))
    o = subprocess.run([sys.executable, os.path.join(ROOT, "flowchart.py"),
                        "alt", spec_path], capture_output=True, text=True)
    assert o.returncode == 0 and o.stdout.startswith(SPEC["title"]), o.stdout
    assert "Triage: NEEDS YOU 1" in o.stdout
    o = subprocess.run([sys.executable, os.path.join(ROOT, "flowchart.py"),
                        "render", spec_path, os.path.join(td, "cli.gif"),
                        "--mobile", "--reduced-motion", "--alt"],
                       capture_output=True, text=True)
    assert o.returncode == 0, o.stderr
    assert Image.open(os.path.join(td, "cli.gif")).n_frames == 1


def counterexample_checks(td):
    """Panel counterexamples: each would fail on the pre-fix code."""
    # sized font fallback (macOS: no DejaVu in search paths)
    for mod in ("flowchart.py", "arch_fleet.py"):
        src = open(os.path.join(ROOT, mod)).read()
        assert "load_default(size=size)" in src, mod
    from PIL import ImageFont
    d0 = ImageDraw.Draw(Image.new("RGB", (400, 8)))
    assert d0.textlength("WORKING", font=ImageFont.load_default(size=18)) > \
        d0.textlength("WORKING", font=ImageFont.load_default())

    # --no-alt deletes sidecars (incl. legacy root-named), embeds nothing
    out = os.path.join(td, "na.gif")
    fc.render(copy.deepcopy(SPEC), out, alt=True)
    assert os.path.exists(out + ".alt.txt")
    open(os.path.join(td, "na.alt.txt"), "w").write("stale legacy")
    fc.render(copy.deepcopy(SPEC), out, alt=False)
    assert not os.path.exists(out + ".alt.txt")
    assert not os.path.exists(os.path.join(td, "na.alt.txt")), "legacy stale alt kept"
    fc.stack_update(SPEC, out, "a", "done", alt=True)
    assert os.path.exists(out + ".alt.txt")
    fc.stack_update(SPEC, out, "a", "working", alt=False)
    assert not os.path.exists(out + ".alt.txt"), "stack --no-alt left stale alt"
    png = os.path.join(td, "na.png")
    fc.render(copy.deepcopy(SPEC), png)  # PNG defaults to alt
    assert Image.open(png).text.get("Description")
    assert os.path.exists(png + ".alt.txt")
    fc.render(copy.deepcopy(SPEC), png, alt=False)
    assert not Image.open(png).text.get("Description"), "PNG --no-alt still embeds alt"
    assert not os.path.exists(png + ".alt.txt")

    # gif/png sidecar collision: same root, separate sidecars
    root = os.path.join(td, "board")
    fc.render(copy.deepcopy(SPEC), root + ".gif", alt=True)
    done_spec = copy.deepcopy(SPEC)
    for st in done_spec["stages"]:
        for c in st["cells"]:
            c["status"] = "done"
    done_spec["_as_of"] = int(time.time())
    fc.export_static(done_spec, root + ".png")
    gif_alt = open(root + ".gif.alt.txt").read()
    png_alt = open(root + ".png.alt.txt").read()
    assert "NEEDS YOU 1" in gif_alt and "NEEDS YOU 0" in png_alt, (gif_alt, png_alt)
    assert Image.open(root + ".png").text["Description"] == png_alt
    fc.stack_update(SPEC, root + ".gif", "d", "done", alt=True)
    assert open(root + ".png.alt.txt").read() == png_alt, "gif update clobbered png alt"

    # env beats state sidecar; explicit beats env
    eout = os.path.join(td, "env.gif")
    fc.render(copy.deepcopy(SPEC), eout, mobile=True, reduced_motion=True, alt=True)
    assert Image.open(eout).size[0] <= 480 and os.path.exists(eout + ".alt.txt")
    os.environ.update(FLEET_MOBILE="0", FLEET_REDUCED_MOTION="0", FLEET_ALT="0")
    try:
        (ew, _), _, _ = fc.render(copy.deepcopy(SPEC), eout)
        assert ew > 480, "FLEET_MOBILE=0 did not override state"
        assert not os.path.exists(eout + ".alt.txt"), "FLEET_ALT=0 did not override state"
        os.environ.update(FLEET_MOBILE="1", FLEET_ALT="1")
        (ew, _), _, _ = fc.render(copy.deepcopy(SPEC), eout)
        assert ew <= 480 and os.path.exists(eout + ".alt.txt")
        (ew, _), _, _ = fc.render(copy.deepcopy(SPEC), eout, mobile=False, alt=False)
        assert ew > 480, "explicit flag must beat env"
        # export respects env mobile when flag absent
        info = fc.export_static(SPEC, os.path.join(td, "env.png"))
        assert info["size"][0] == 400 and info["mobile"], info
    finally:
        for k in ("FLEET_MOBILE", "FLEET_REDUCED_MOTION", "FLEET_ALT"):
            os.environ.pop(k, None)

    # export stamp: unknown age is unknown + alert, never "now"
    healthy = {"title": "H", "stages": [{"stage": "S", "cells": [
        {"wire": "a", "component": "A", "metric": "1", "bar": "b",
         "status": "done"}]}]}
    info = fc.export_static(healthy, os.path.join(td, "u.png"))
    data = json.load(open(info["alt_json"]))
    assert data["as_of"] is None and data["health"] == "alert" and data["stale"], data
    assert "As of unknown." in data["alt_text"]
    assert fc._stamp(healthy, "ALERT", True).startswith("as of unknown")

    # alt injection: forged triage lines / HTML / quotes cannot escape a field
    evil = copy.deepcopy(healthy)
    evil["title"] = 'T\nTriage: !NEEDS 0, DONE 99 <script>alert(1)</script>"'
    evil["stages"][0]["cells"][0].update(
        component="A\r\n- forged [x] done", metric='m\nTriage: DONE 99 "><b>',
        bar="b\u202egnp.exe", status="needs_human")
    evil["_as_of"] = int(time.time())
    txt = fc.alt_text(evil)
    assert txt.count("\nTriage:") == 1 and "Triage: NEEDS YOU 1" in txt, txt
    assert "<script" not in txt and '"' not in txt and "\u202e" not in txt, txt
    assert all("\n" not in c["component"] and "\n" not in c["metric"]
               for st in fc.alt_json(evil)["stages"] for c in st["cells"])

    # long wire (64 chars) fits mobile + desktop, status word survives
    long_wire = "w" * 64
    spec = {"title": "L", "stages": [{"stage": "S", "cells": [
        {"wire": long_wire, "component": "C", "metric": "m", "bar": "b",
         "status": "needs_human"}]}]}
    for mobile, width in ((True, 280), (False, None)):
        o = os.path.join(td, f"long-{mobile}.gif")
        fc.render(copy.deepcopy(spec), o, mobile=mobile, width=width, alt=True)
        assert long_wire in open(o + ".alt.txt").read()  # alt keeps full wire
    d = ImageDraw.Draw(Image.new("RGB", (400, 8)))
    fitted = fc._fit_wire(d, "N", long_wire, "NEEDS_HUMAN", fc.font(13, True), 256)
    assert d.textlength(fitted, font=fc.font(13, True)) <= 256, fitted
    assert fitted.endswith("NEEDS_HUMAN") and "…" in fitted, fitted

    # bad cells/specs fail visible: raise + red error board, never crash/green
    def bad_spec(mutate):
        sp = copy.deepcopy(SPEC); mutate(sp); return sp
    bads = [
        bad_spec(lambda sp: sp["stages"][0]["cells"].__setitem__(0, "oops")),
        bad_spec(lambda sp: sp["stages"][0]["cells"][0].update(component=42)),
        bad_spec(lambda sp: sp["stages"][0]["cells"][0].update(metric={"x": 1})),
        bad_spec(lambda sp: sp["stages"][0]["cells"][0].update(status="green")),
        bad_spec(lambda sp: sp.update(sessions={"wire": "main"})),
        bad_spec(lambda sp: sp.update(title={"x": 1})),
        bad_spec(lambda sp: sp.update(_as_of="yesterday")),
        bad_spec(lambda sp: sp["stages"].__setitem__(0, {"stage": 7, "cells": []})),
        {"title": "x", "stages": []},
        "not-a-spec",
    ]
    for i, sp in enumerate(bads):
        o = os.path.join(td, f"bad{i}.gif")
        try:
            fc.render(sp, o, alt=True); assert False, sp
        except SystemExit:
            pass
        assert header_px(o) == RED, (i, header_px(o))
        assert "FAIL-VISIBLE" in open(o + ".alt.txt").read()
    # bad spec on update: error board; unknown wire: raise, state untouched
    o = os.path.join(td, "badupd.gif")
    fc.render(copy.deepcopy(SPEC), o, alt=True)
    try:
        fc.stack_update(bads[3], o, "a", "done"); assert False
    except SystemExit:
        pass
    assert header_px(o) == RED
    fc.render(copy.deepcopy(SPEC), o, reduced_motion=True, alt=True)
    before = open(o + ".state.json").read()
    try:
        fc.stack_update(SPEC, o, "zz", "done"); assert False
    except SystemExit:
        pass
    assert open(o + ".state.json").read() == before, "unknown wire mutated state"
    # type-corrupt state sidecar: red header + error count, never a crash
    o = os.path.join(td, "badstate.gif")
    json.dump({"a": "oops", "_stack": "many", "_mobile": "yes"},
              open(o + ".state.json", "w"))
    fc.render(copy.deepcopy(healthy), o, alt=True)
    assert header_px(o) == RED
    assert json.load(open(o + ".alt.json"))["errors"] >= 1

    # arch: --no-alt PNG consistency, gif/png collision, bad map, unknown stamp
    jl = os.path.join(td, "arch-checkins.jsonl")
    with open(jl, "w") as fh:
        fh.write(json.dumps({"agent": "t", "lane": "ingest", "status": "done",
                             "note": "x", "ts": int(time.time()), "seq": 1}) + "\n")
    env = {**os.environ, "FLEET_CHECKINS": jl}
    for k in ("FLEET_MOBILE", "FLEET_REDUCED_MOTION", "FLEET_ALT", "FLEET_ARCH_MAP"):
        env.pop(k, None)
    def arun(*args, extra_env=None):
        o = subprocess.run([sys.executable, os.path.join(ROOT, "arch_fleet.py"), *args],
                           capture_output=True, text=True,
                           env={**env, **(extra_env or {})})
        assert o.returncode == 0, (args, o.stderr)
        return o
    aroot = os.path.join(td, "archboard")
    arun("render", "--alt", "--out", aroot + ".gif")
    arun("export", "--out", aroot + ".png")
    assert os.path.exists(aroot + ".gif.alt.txt")
    assert os.path.exists(aroot + ".png.alt.txt")
    assert Image.open(aroot + ".png").text["Description"] == \
        open(aroot + ".png.alt.txt").read()
    arun("render", "--no-alt", "--out", aroot + ".png")
    assert not Image.open(aroot + ".png").text.get("Description")
    assert not os.path.exists(aroot + ".png.alt.txt"), "arch --no-alt left stale alt"
    assert os.path.exists(aroot + ".gif.alt.txt"), "png --no-alt deleted gif alt"
    badmap = os.path.join(td, "badmap.json")
    json.dump({"title": "x", "stages": [{"stage": "S", "cells": [
        {"wire": "a", "lane": "l", "component": 9, "metric": "m",
         "bar": "b", "status": "done"}]}]}, open(badmap, "w"))
    o = arun("alt", extra_env={"FLEET_ARCH_MAP": badmap,
                               "FLEET_CHECKINS": os.path.join(td, "missing.jsonl")})
    assert "FAIL-VISIBLE" in o.stdout and "Health: alert" in o.stdout, o.stdout
    assert "As of unknown." in o.stdout, o.stdout


def arch_checks(td):
    # synthetic checkins for the shipped example map (its predict cell carries
    # a health_override=failed, so the header is ALERT red)
    lanes = ["ingest", "fanout", "agreement", "curate", "publish", "predict"]
    jl = os.path.join(td, "checkins.jsonl")
    with open(jl, "w") as fh:
        for i, lane in enumerate(lanes):
            fh.write(json.dumps({"agent": "t", "lane": lane,
                                 "status": {"fanout": "blocked", "curate": "working"}.get(lane, "done"),
                                 "note": "x", "ts": int(time.time()),
                                 "seq": i + 1}) + "\n")
    env = {**os.environ, "FLEET_CHECKINS": jl}
    for k in ("FLEET_MOBILE", "FLEET_REDUCED_MOTION", "FLEET_ALT"):
        env.pop(k, None)

    def run(*args):
        o = subprocess.run([sys.executable, os.path.join(ROOT, "arch_fleet.py"), *args],
                           capture_output=True, text=True, env=env)
        assert o.returncode == 0, (args, o.stderr)
        return o

    # default preserved: 2 frames, steady frame 0, alert header on frame 0
    out = os.path.join(td, "a.gif")
    run("render", "--out", out)
    im = Image.open(out); assert im.n_frames == 2
    assert header_px(out) == RED, header_px(out)
    import arch_fleet as af
    assert af._ink_on((240, 210, 40)) == (0, 0, 0), "white-on-yellow regression"
    # frame 0 steady: working/done cells at full strength (no pulse dimming)
    # mobile + reduced-motion + alt
    mout = os.path.join(td, "am.gif")
    run("render", "--mobile", "--reduced-motion", "--alt", "--out", mout)
    im = Image.open(mout)
    assert im.size[0] <= 480 and im.n_frames == 1, (im.size, im.n_frames)
    txt = open(os.path.join(td, "am.gif.alt.txt")).read()
    assert "Triage: NEEDS YOU 0, FAILED 1, BLOCKED 1, STALLED 0, EXPIRED 0, WORKING 1, DONE 3" in txt, txt
    assert "Health: alert" in txt and "Fanout [fan] blocked" in txt
    data = json.load(open(os.path.join(td, "am.gif.alt.json")))
    assert [c["lane"] for c in data["attention"]] == ["predict", "fanout"]
    assert data["health"] == "alert"
    # static PNG export, mobile
    pout = os.path.join(td, "am.png")
    run("export", "--mobile", "--width", "360", "--out", pout)
    im = Image.open(pout)
    assert im.format == "PNG" and im.size[0] == 360
    assert "Triage:" in im.text.get("Description", "")
    # env opt-in: reduced motion without flags
    eout = os.path.join(td, "ae.gif")
    o = subprocess.run([sys.executable, os.path.join(ROOT, "arch_fleet.py"),
                        "render", "--out", eout], capture_output=True, text=True,
                       env={**env, "FLEET_REDUCED_MOTION": "1", "FLEET_MOBILE": "1"})
    assert o.returncode == 0, o.stderr
    im = Image.open(eout)
    assert im.n_frames == 1 and im.size[0] <= 480


def legibility_checks(td):
    """v0.4 mobile polish: font floor, narrow 4-line cells, title
    wrap (no 2-line truncation), ink contrast >= 4.5 in every preset."""
    assert min(fc.MOBILE_FONTS.values()) >= 13, fc.MOBILE_FONTS
    assert fc.MOBILE_FONTS["bar"] >= 14 and fc.MOBILE_FONTS["wire"] >= 14
    assert fc._mobile_cell_h(280) > fc._mobile_cell_h(400) == fc.MOBILE_CELL_H
    spec = json.load(open(os.path.join(ROOT, "examples", "flowchart.spec.json")))
    hdr = fc._mobile_header(spec, 280)
    assert "…" not in " ".join(hdr["title_lines"]), hdr["title_lines"]
    assert " ".join(hdr["title_lines"]) == " ".join(spec["title"].split()), hdr["title_lines"]
    # narrow render + stacked update keep geometry (patch rect = cell)
    out = os.path.join(td, "narrow.gif")
    (w, h), _, _ = fc.render(copy.deepcopy(spec), out, mobile=True, width=280)
    assert w == 280 and h > 1000, (w, h)
    fc.stack_update(spec, out, "cur", "done", "87")
    assert Image.open(out).n_frames == 3
    # contrast: ink chosen per fill, every preset, status + header fills;
    # stage/legend words are theme ink on bg
    import theme as _theme

    def lum(c):
        f = lambda v: (v / 255 / 12.92 if v / 255 <= 0.03928
                       else ((v / 255 + 0.055) / 1.055) ** 2.4)
        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])

    def ratio(a, b):
        x, y = lum(a), lum(b)
        return (max(x, y) + 0.05) / (min(x, y) + 0.05)

    for name in _theme.PRESETS:
        cols = _theme.colors(_theme.load(name))
        for key in ("working", "done", "blocked", "failed",
                    "needs_human", "stalled", "header_ok",
                    "header_warn", "header_alert"):
            r = ratio(cols[key], fc._ink_on(cols[key]))
            assert r >= 4.5, (name, key, round(r, 2))
        assert ratio(cols["ink"], cols["bg"]) >= 4.5, name


def main():
    for k in ("FLEET_MOBILE", "FLEET_REDUCED_MOTION", "FLEET_ALT", "FLEET_THEME"):
        os.environ.pop(k, None)
    with tempfile.TemporaryDirectory() as td:
        flowchart_checks(td)
        counterexample_checks(td)
        arch_checks(td)
        legibility_checks(td)
    print("test_mobile_a11y PASS mobile<=480 vertical large-text, PNG+alt txt/json, "
          "reduced-motion 1-frame, triage header frame0, desktop preserved")


if __name__ == "__main__":
    main()
