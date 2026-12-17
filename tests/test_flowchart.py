#!/usr/bin/env python3
"""Generic spec -> flowchart base -> stacked partial updates -> compaction."""
import copy, json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
import flowchart as fc

SPEC = {"title": "Anybody arch", "stages": [
    {"stage": "IN", "cells": [
        {"wire": "a", "component": "Ingest", "metric": "1k/s", "bar": "gate", "status": "working"},
        {"wire": "b", "component": "Store", "metric": "db", "bar": "gate", "status": "blocked"}]},
    {"stage": "OUT", "cells": [
        {"wire": "c", "component": "Serve", "metric": "api", "bar": "gate", "status": "done"}]}],
    "sessions": [{"wire": "main", "component": "Main chat", "metric": "always-on",
                  "bar": "chief", "status": "working"}]}


def main():
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "x.gif")
        (w, h), counts, base = fc.render(copy.deepcopy(SPEC), out)
        assert counts == {"working": 2, "blocked": 1, "done": 1}, counts
        im = Image.open(out); assert im.n_frames == 1 and im.size == (w, h)
        _, _, pos = fc.layout(SPEC); assert "main" in pos and len(pos) == 4
        added = fc.stack_update(SPEC, out, "a", "done", "2k/s")
        assert 0 < added < base, (added, base)
        im = Image.open(out); assert im.n_frames == 3, im.n_frames
        im.seek(2); rgb = im.convert("RGB")
        x, y = pos["a"]
        px = rgb.getpixel((x + 90, y + 27))
        assert abs(px[0] - 45) < 40 and px[2] > 120, px  # blue-ish
        added2 = fc.stack_update(SPEC, out, "main", "blocked", "waiting")
        assert Image.open(out).n_frames == 5 and added2 < base
        st = json.load(open(out + ".state.json"))
        assert st["a"]["status"] == "done" and st["main"]["metric"] == "waiting"
        fc.render(copy.deepcopy(SPEC), out)
        assert Image.open(out).n_frames == 1
        for bad in (lambda: fc.parse_wire("a nope"),
                    lambda: fc.stack_update(SPEC, out, "zz", "done")):
            try:
                bad(); assert False
            except SystemExit:
                pass
    print("test_flowchart PASS partial stack, sessions, compaction, bad-wire")


if __name__ == "__main__":
    main()
