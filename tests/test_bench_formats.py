#!/usr/bin/env python3
"""bench_formats: same state -> 8 real artifacts, honest labels, Pareto."""
import os, re, sys, tempfile
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bench_formats as bf

rows = bf.synthetic(36)
s = bf.state(rows)
assert sum(s["counts"].values()) == 36
assert len(s["named"]) == min(bf.NAMED_CAP,
                              36 - s["counts"]["done"]), s["counts"]

# deterministic synthetic corpus + state
assert bf.synthetic(36) == rows
assert bf.header_line(s) == bf.header_line(bf.state(bf.synthetic(36)))

with tempfile.TemporaryDirectory() as tmp:
    arts, parts = bf.artifacts(rows, s, tmp)
assert set(arts) == {"human_gif", "micro_gif", "gif_html_overlay",
                     "tiny_gif_url", "coords_filename_alt", "svg_animated",
                     "html_canvas", "terminal_ansi"}

human, micro = arts["human_gif"][0], arts["micro_gif"][0]
assert human[:6] == b"GIF89a" and micro[:6] == b"GIF89a"
hg, mg = bf.gif_geometry(human), bf.gif_geometry(micro)
assert hg["width"] == 400 and hg["frames"] == 4, hg
# Micro is narrower / fewer pixels; full-render byte order is measured,
# not an invariant (delta frames can make the human GIF smaller:
# 14,089 B human vs 15,194 B micro on this fleet at v2.0.0).
assert mg["width"] < hg["width"] and mg["pixels"] < hg["pixels"]
# byte-deterministic at fixed NOW (rerun = same artifact)
with tempfile.TemporaryDirectory() as tmp:
    assert bf.render_gif(rows, False, tmp) == human
    assert bf.render_gif(rows, True, tmp) == micro

overlay = arts["gif_html_overlay"][0].decode("utf-8", "ignore")
assert overlay.count("<a href=") == len(s["named"])  # one anchor per row
assert len(arts["gif_html_overlay"][0]) == len(human) + parts["overlay_html_bytes"]

tiny = arts["tiny_gif_url"][0]
assert tiny.startswith(micro) and parts["url_placeholder"].encode() in tiny
assert "example" in parts["url_placeholder"]  # placeholder, never a live claim

coords = arts["coords_filename_alt"][0].decode("utf-8", "ignore")
assert re.search(r"fleet-n\d+-f\d+-b\d+-s\d+-w\d+-d\d+\.gif", parts["filename"])
assert bf.alt_text(s) in coords and "NEEDS YOU" in bf.alt_text(s)

svg = arts["svg_animated"][0].decode()
ET.fromstring(svg)  # well-formed XML
assert svg.count("<a href=") == len(s["named"]) and "<animate" in svg
assert "NEEDS YOU" in svg

canvas = arts["html_canvas"][0].decode()
assert "<canvas" in canvas and "requestAnimationFrame" in canvas
assert "NEEDS YOU" in canvas

ansi = arts["terminal_ansi"][0].decode()
assert "\x1b[" in ansi and "NEEDS YOU" in ansi
assert ansi.count("\n") == (1 + len(s["named"]) + bool(s["folded"])
                            + bool(s["counts"]["done"]))  # header+rows+fold+done

# every format carries the exact counts somewhere a reader can see them
for name in ("svg_animated", "html_canvas", "terminal_ansi"):
    assert bf.header_line(s) in arts[name][0].decode(), name

r = bf.measure(rows, "synthetic test", repeats=3)
f = r["formats"]
assert set(f) == set(arts)
for name, v in f.items():
    assert v["bytes"] == len(arts[name][0]), name
    assert v["render_ms_median"] >= 0 and v["info_score"] == sum(bf.INFO[name])
    assert v["glance_s_proxy"] > 0
# GIFs are vision-only for an agent; text formats parse back
assert f["human_gif"]["parse_back_ms_median"] is None
assert f["terminal_ansi"]["parse_back_ms_median"] is not None
# coded formats pay the legend-lookup attention penalty
assert f["micro_gif"]["glance_s_proxy"] > f["human_gif"]["glance_s_proxy"]
# token estimate is labelled, never presented as a measurement
assert "ESTIMATE" in bf.__doc__ and "UNVALIDATED" in bf.__doc__

# Pareto: frontier members are non-dominated; known dominated formats out
front = r["pareto"]
assert front and "terminal_ansi" in front and "svg_animated" in front
assert "html_canvas" not in front      # SVG: more info, same glance*
assert "tiny_gif_url" not in front     # micro + URL bytes, no info gain
assert "gif_html_overlay" not in front  # SVG matches info at ~1/13 bytes
for name in front:
    key = (f[name]["bytes"], f[name]["glance_s_proxy"], -f[name]["info_score"])
    for o, w in f.items():
        if o != name:
            ok = (w["bytes"], w["glance_s_proxy"], -w["info_score"])
            assert not (all(a <= b for a, b in zip(ok, key))
                        and any(a < b for a, b in zip(ok, key))), (o, name)
# constraint subsets: only embeddable formats may appear there
for name in r["pareto_embeds_chat_email"]:
    assert f[name]["info"]["embeds_chat_email"], name
assert "svg_animated" not in r["pareto_embeds_chat_email"]
assert "human_gif" in r["pareto_embeds_chat_email"]

# scaling: text formats stay ~flat past the named-row cap; GIFs grow
small = bf.measure(bf.synthetic(12), "synthetic 12", repeats=1)["formats"]
big = bf.measure(bf.synthetic(73), "synthetic 73", repeats=1)["formats"]
assert big["human_gif"]["bytes"] > small["human_gif"]["bytes"]
assert big["terminal_ansi"]["bytes"] < 3 * small["terminal_ansi"]["bytes"]

print("test_bench_formats PASS")
