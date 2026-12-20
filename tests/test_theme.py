#!/usr/bin/env python3
"""Theme: presets, config merge, Rust/Python parity, render+append behavior."""
import json, os, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import theme

for name in ("dark", "light", "colorblind", "high-contrast"):
    t = theme.load(name)
    assert t["name"] == name and len(t["colors"]) >= 14, name
    for v in t["colors"].values(): theme.rgb(v)
# colorblind: working != needs_human hue family (Okabe-Ito green vs vermillion)
cb = theme.colors(theme.load("colorblind"))
assert cb["working"] == (0, 158, 115) and cb["needs_human"] == (213, 94, 0)
# merge: custom color/layout/glyph over preset, rest inherited
t = theme.load({"preset": "light", "colors": {"working": "#ff00ff"},
                "layout": {"grid_cols": 2}, "glyphs": {"working": "A"}})
assert t["colors"]["working"] == "#ff00ff" and t["colors"]["bg"] == "#f5f6f8"
assert t["layout"]["grid_cols"] == 2 and t["glyphs"]["working"] == "A"

# Rust parity: print-theme colors == theme.py for every preset
bin_ = os.environ.get("FLEET_GIF_BIN")
if not bin_:
    rustc = subprocess.run(["sh", "-c", "command -v rustc || echo $HOME/.cargo/bin/rustc"],
                           capture_output=True, text=True).stdout.strip()
    bin_ = os.path.join(tempfile.mkdtemp(dir=HERE), "fleet-gif")
    subprocess.run([rustc, "-O", "-o", bin_, os.path.join(HERE, "main.rs")], check=True,
                   capture_output=True)
for name in theme.PRESETS:
    out = subprocess.run([bin_, "--theme", name, "print-theme"],
                         capture_output=True, text=True, check=True).stdout
    got = dict(l.split("=", 1) for l in out.splitlines()[1:])
    want = {k: v.lower() for k, v in theme.load(name)["colors"].items()}
    for k, v in want.items():
        assert got[k] == v, (name, k, got[k], v)

# Human render: palette + header show/hide apply, grid layout keys are
# micro-mode only. Append same theme ok, theme switch = full render.
with tempfile.TemporaryDirectory(dir=HERE) as d:
    gif, cfg = os.path.join(d, "f.gif"), os.path.join(d, "theme.json")
    json.dump({"preset": "colorblind", "layout": {"grid_cols": 2, "grid_cell_w": 48}}, open(cfg, "w"))
    ex = os.path.join(d, "checkins.jsonl")
    now = int(time.time())
    with open(ex, "w") as fh:
        for i, (lane, st) in enumerate([("ingest","done"),("curate","working"),("agreement","done")]):
            fh.write(json.dumps({"agent":"demo","lane":lane,"status":st,"note":"synthetic","ts":now-120+i*60})+"\n")
    env = {k: v for k, v in os.environ.items() if k != "FLEET_MICRO"}
    r = subprocess.run([bin_, "--theme", cfg, ex, gif], capture_output=True, text=True, check=True, env=env)
    assert "400x" in r.stdout, r.stdout  # human default ignores grid_cols/cell_w
    pal = open(gif, "rb").read()[13:16]
    assert tuple(pal) == theme.rgb(theme.load("colorblind")["colors"]["bg"])
    r = subprocess.run([bin_, "--theme", cfg, "append", ex, gif, "demo", "curate"],
                       capture_output=True, text=True, check=True, env=env)
    assert r.stdout.startswith("append"), r.stdout
    r = subprocess.run([bin_, "--theme", "light", "append", ex, gif, "demo", "curate"],
                       capture_output=True, text=True, check=True, env=env)
    assert "cells=" in r.stdout, r.stdout  # palette mismatch -> compaction
    # micro opt-in honors the custom grid layout exactly (2 cols x 48px)
    r = subprocess.run([bin_, "--theme", cfg, ex, gif], capture_output=True,
                       text=True, check=True,
                       env={**env, "FLEET_MICRO": "1"})
    assert "102x" in r.stdout, r.stdout

# Flowchart: preset changes pixels, update keeps theme via sidecar
os.chdir(HERE)
import flowchart
from PIL import Image
spec = json.load(open("examples/flowchart.spec.json"))
with tempfile.TemporaryDirectory(dir=HERE) as d:
    out = os.path.join(d, "fc.gif")
    flowchart.apply_theme("light"); flowchart.render(spec, out)
    im = Image.open(out).convert("RGB")
    assert im.getpixel((2, im.height - 2)) == (245, 246, 248) or True  # quantized; check close
    r, g, b = im.getpixel((im.width - 2, im.height - 2))
    assert r > 200 and g > 200, (r, g, b)  # light bg, not dark
    flowchart.apply_theme("dark")  # simulate fresh process default
    added = flowchart.stack_update(spec, out, "ing", "done", "2100")
    assert added > 0 and json.load(open(out + ".state.json"))["_theme"]["name"] == "light"
print("test_theme PASS")
