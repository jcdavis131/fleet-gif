#!/usr/bin/env python3
"""Shared theme config for grid (main.rs) + flowchart.py. Zero deps.

Precedence: CLI --theme > $FLEET_THEME > ./theme.json > "dark".
Value = preset name (dark|light|colorblind|high-contrast) or path to JSON
merged over the preset named by its "preset" key (default dark):
  {"preset":"light","colors":{"working":"#0a7d2c"},
   "layout":{"cols":6,"cell_w":40,"cell_h":28,"gap":3,"header_h":12,"label_w":110},
   "glyphs":{"working":"W","done":"D","blocked":"B","failed":"F","needs_human":"N","stalled":"S"},
   "header":{"show":true}}
Colors: bg ink muted arrow border working done blocked failed needs_human
stalled pulse header_ok header_warn header_alert (hex #rgb/#rrggbb).
main.rs reads the same file/env itself (no Python on grid path).
"""
import copy, json, os

PRESETS = {
 "dark": {"colors": {"bg":"#12141a","ink":"#f0f2f5","muted":"#a5acb9","arrow":"#78828f",
   "border":"#282c36","working":"#22a046","done":"#2d5fb4","blocked":"#d77d19",
   "failed":"#b9288c","needs_human":"#d22323","stalled":"#f0d228","pulse":"#78f096",
   "header_ok":"#22a046","header_warn":"#f0d228","header_alert":"#d22323"},
  "layout": {"cols":4,"cell_w":176,"cell_h":54,"gap":8,"header_h":38,"label_w":96},
  "glyphs": {"working":"W","done":"D","blocked":"B","failed":"F","needs_human":"N","stalled":"S"},
  "header": {"show": True}},
 "light": {"colors": {"bg":"#f5f6f8","ink":"#14181f","muted":"#5a6472","arrow":"#8a94a3",
   "border":"#c9ced8","working":"#1d8a3e","done":"#2456a6","blocked":"#c46a0a",
   "failed":"#a31e7d","needs_human":"#c41e1e","stalled":"#b8860b","pulse":"#57c878",
   "header_ok":"#1d8a3e","header_warn":"#d9a400","header_alert":"#c41e1e"}},
 # Okabe-Ito: distinguishable under deuteranopia/protanopia/tritanopia.
 "colorblind": {"colors": {"bg":"#101418","ink":"#f0f0f0","muted":"#bdbdbd","arrow":"#999999",
   "border":"#333a42","working":"#009e73","done":"#0072b2","blocked":"#e69f00",
   "failed":"#cc79a7","needs_human":"#d55e00","stalled":"#f0e442","pulse":"#56b4e9",
   "header_ok":"#009e73","header_warn":"#f0e442","header_alert":"#d55e00"}},
 "high-contrast": {"colors": {"bg":"#000000","ink":"#ffffff","muted":"#ffffff","arrow":"#ffffff",
   "border":"#ffffff","working":"#00ff66","done":"#3399ff","blocked":"#ffaa00",
   "failed":"#ff00cc","needs_human":"#ff2222","stalled":"#ffff00","pulse":"#aaffcc",
   "header_ok":"#00ff66","header_warn":"#ffff00","header_alert":"#ff2222"}},
}

def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict): _merge(base[k], v)
        else: base[k] = v
    return base

def load(spec=None):
    """spec: preset name | JSON path | dict | None(env/file/dark). Returns theme dict."""
    if spec is None:
        spec = os.environ.get("FLEET_THEME") or ("theme.json" if os.path.exists("theme.json") else "dark")
    if isinstance(spec, dict):
        user, name = spec, spec.get("preset") or spec.get("name", "dark")
    elif spec in PRESETS:
        user, name = {}, spec
    else:
        with open(spec) as fh: user = json.load(fh)
        name = user.get("preset", "dark")
    if name not in PRESETS: raise SystemExit(f"unknown theme preset {name!r}: {'|'.join(PRESETS)}")
    t = _merge(copy.deepcopy(PRESETS["dark"]), copy.deepcopy(PRESETS[name]))
    _merge(t, {k: v for k, v in user.items() if k != "preset"})
    _known = {"bg","ink","muted","arrow","border","working","done","blocked","failed",
              "needs_human","stalled","pulse","header_ok","header_warn","header_alert"}
    _bad = set(t["colors"]) - _known
    if _bad: raise SystemExit(f"unknown color keys {_bad} (typo?)")
    t["name"] = name
    for k, v in t["colors"].items(): rgb(v)  # validate hex early
    for k, v in t["layout"].items():
        if not isinstance(v, (int, float)) or not (1 <= v <= 1024):
            raise SystemExit(f"bad layout {k}={v!r}: 1..1024")
    glyphs = list(t["glyphs"].values())
    if any(not (isinstance(g, str) and len(g) == 1 and g.isalpha()) for g in glyphs):
        raise SystemExit("glyphs must be single letters (a11y: color never only signal)")
    if len(set(g.upper() for g in glyphs)) != len(glyphs):
        raise SystemExit("glyphs must be distinct per status (a11y)")
    # semantic: status colors must be pairwise distinct, and the triage
    # distinction needs_human vs blocked can never collapse to one color;
    # header alert/ok likewise. Glyphs already enforced distinct above.
    _st = ["working","done","blocked","failed","needs_human","stalled"]
    _vals = [rgb(t["colors"][k]) for k in _st]
    if len(set(_vals)) != len(_vals):
        raise SystemExit("status colors must be pairwise distinct (semantic themes)")
    if rgb(t["colors"]["header_alert"]) == rgb(t["colors"]["header_ok"]):
        raise SystemExit("header_alert must differ from header_ok")
    # contrast: ink on bg >= 4.5 (WCAG AA text)
    def lum(c):
        f = lambda v: (v/255/12.92 if v/255 <= 0.03928 else ((v/255+0.055)/1.055)**2.4)
        r, g, b = rgb(c); return 0.2126*f(r) + 0.7152*f(g) + 0.0722*f(b)
    ratio = (max(lum(t["colors"]["ink"]), lum(t["colors"]["bg"])) + 0.05) / \
            (min(lum(t["colors"]["ink"]), lum(t["colors"]["bg"])) + 0.05)
    if ratio < 4.5:
        raise SystemExit(f"ink/bg contrast {ratio:.1f} < 4.5 (WCAG AA)")
    return t

def rgb(h):
    if not isinstance(h, str) or not h.startswith("#"):
        raise SystemExit(f"bad color {h!r}: #rgb or #rrggbb")
    h = h[1:]
    if len(h) == 3: h = "".join(c * 2 for c in h)
    if len(h) != 6 or any(c not in "0123456789abcdefABCDEF" for c in h):
        raise SystemExit(f"bad color {h!r}: #rgb or #rrggbb")
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

def colors(t):
    c = {k: rgb(v) for k, v in t["colors"].items()}
    c["needs_human"] = c["needs_human"]
    return c

if __name__ == "__main__":
    import sys
    print(json.dumps(load(sys.argv[1] if len(sys.argv) > 1 else None), indent=1))
