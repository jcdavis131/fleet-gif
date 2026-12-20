#!/usr/bin/env python3
"""First-principles format benchmark: same fleet state, 8 encodings.

    python3 bench_formats.py            # synthetic 36-lane fleet + real log if present
    python3 bench_formats.py --json     # machine-readable
    python3 bench_formats.py --lanes 73 --repeats 15
    python3 bench_formats.py --out DIR  # also write the real artifacts to DIR

Formats (all generated from the SAME latest-per-(agent,lane) state):
  human_gif          fleet-gif default: 400px plain-word rows, 4 frames
  micro_gif          FLEET_MICRO=1 coded cell grid (needs legend/registry)
  gif_html_overlay   human GIF + HTML page, one clickable anchor per row
  tiny_gif_url       micro GIF + ONE short URL line (MODELLED: the URL is a
                     deterministic placeholder, not a live link; no server
                     is run or measured - fetch latency/availability are
                     unmeasured costs, flagged in the output)
  coords_filename_alt micro GIF renamed with triage coords in the filename
                     + markdown alt text carrying counts/top exception
  svg_animated       one SVG: SMIL pulse, <a> per row, selectable text
  html_canvas        one HTML file: <canvas> + JS draw/pulse/click hit-test
  terminal_ansi      ANSI-coloured text (blink SGR on needs-you rows)

What is measured vs modelled (never conflated):
  MEASURED  artifact bytes (exact, deterministic at fixed --now), render
            wall ms (median of --repeats; GIF rows include process spawn
            of the real ./fleet-gif binary, text rows are in-process
            string builds - that asymmetry IS the delivery cost, and is
            labelled), GIF geometry/frames parsed from the file, text
            parse-back ms (regex triage extraction; GIFs have no text to
            parse - an agent must vision-read them, reported as null).
  ESTIMATED tokens: chars/4 (tiktoken absent here; bench_tokens.py has the
            same caveat). Two views: source-text tokens if the artifact
            is pasted into an LLM context as text, and base64 tokens for
            binary. Vision-model image tokens are provider/tile priced
            and are NOT estimated - pixels/frames are reported instead.
  PROXY     human attention: glance_s = 0.25 + 0.09*scan_elements
            (+0.40 coded-format legend lookup). UNVALIDATED against
            humans (docs/THREE-SECOND-TEST.md is the real test); it only
            ranks formats by elements a reader must scan. Frame 0 is
            current triage in every animated format, so no loop-wait.
  RUBRIC    info score: unweighted count of 8 capabilities (matrix in
            output, reweight it yourself). Pareto frontier is computed
            over (bytes, glance proxy, -info); a format is dominated if
            another is <= on all three and < on one.

Corpora: synthetic seeded fleet (labelled synthetic; status mix mirrors
bench_tokens.py) at --lanes sizes, plus the repo checkins.jsonl real log
when present (aggregate sizes only; its notes are never copied into
artifacts - rows carry agent/lane/status only, like the GIF itself).
"""
import argparse, hashlib, html, json, os, random, re, statistics as st
import subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
NOW = 1797793600  # fixed: byte-deterministic artifacts
BANDS = ["needs_human", "failed", "blocked", "stale", "working", "done"]
WORD = {"needs_human": "NEEDS YOU", "failed": "FAILED", "blocked": "BLOCKED",
        "stale": "STALE", "working": "WORKING", "done": "DONE"}
COLOR = {"needs_human": "#d22323", "failed": "#b9288c", "blocked": "#d77d19",
         "stale": "#b8860b", "working": "#22a046", "done": "#2d5fb4"}
ANSI = {"needs_human": "5;1;31", "failed": "1;35", "blocked": "33",
        "stale": "33", "working": "32", "done": "34"}
NAMED_CAP = 18          # mirrors main.rs HUMAN_NAMED_CAP
ROW_Y0, ROW_PITCH, ROW_H, HUMAN_W = 80, 22, 20, 400  # main.rs geometry


# ---------------------------------------------------------------- state
def band_of(c, now=NOW):
    if c["status"] == "working" and now - c.get("ts", now) > 900:
        return "stale"
    return c["status"] if c["status"] in BANDS else "failed"


def state(rows, now=NOW):
    """Latest per (agent,lane), triage-sorted; exact counts; named rows."""
    latest = {}
    for r in rows:
        k = (r["agent"], r["lane"])
        if k not in latest or r.get("ts", 0) >= latest[k].get("ts", 0):
            latest[k] = r
    cells = sorted(latest.values(),
                   key=lambda c: (BANDS.index(band_of(c, now)), c["agent"], c["lane"]))
    counts = {b: 0 for b in BANDS}
    for c in cells:
        counts[band_of(c, now)] += 1
    named = [c for c in cells if band_of(c, now) != "done"][:NAMED_CAP]
    folded = len([c for c in cells if band_of(c, now) != "done"]) - len(named)
    return {"cells": cells, "counts": counts, "named": named,
            "folded": folded, "now": now}


def synthetic(n_lanes, seed=20261220):
    rng = random.Random(seed)
    agents = ["scout", "claude", "codex", "hermes", "worker-a", "worker-b"]
    mix = (["working"] * 45 + ["done"] * 30 + ["blocked"] * 10
           + ["needs_human"] * 8 + ["failed"] * 7)
    rows = []
    for i in range(n_lanes):
        status = rng.choice(mix)
        age = rng.choice([60, 300, 1200, 3600])  # some stale working
        rows.append({"agent": agents[i % len(agents)], "lane": f"lane-{i:02d}",
                     "status": status, "note": "synthetic", "ts": NOW - age,
                     "seq": i + 1})
    return rows


def load_jsonl(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def header_line(s):
    c = s["counts"]
    parts = [f"{c[b]} {WORD[b]}" for b in BANDS if c[b]]
    return "  ".join(parts) or "0 LANES"


def alt_text(s):
    top = s["named"][0] if s["named"] else None
    t = f"Fleet: {header_line(s)}."
    if top:
        t += f" Top: {WORD[band_of(top, s['now'])]} {top['agent']}/{top['lane']}."
    return t


# ---------------------------------------------------------------- formats
def gif_binary():
    p = os.environ.get("FLEET_GIF_BIN") or os.path.join(HERE, "fleet-gif")
    if os.path.exists(p) and os.access(p, os.X_OK):
        return p
    raise SystemExit(f"fleet-gif binary not found at {p} "
                     "(build: rustc -O main.rs -o fleet-gif, or set FLEET_GIF_BIN)")


def render_gif(rows, micro, tmp):
    src = os.path.join(tmp, "checkins.jsonl")
    with open(src, "w") as f:
        for r in rows:
            f.write(json.dumps({k: r[k] for k in
                                ("agent", "lane", "status", "note", "ts", "seq")
                                if k in r}) + "\n")
    out = os.path.join(tmp, "micro.gif" if micro else "human.gif")
    env = dict(os.environ, FLEET_MICRO="1" if micro else "0")
    subprocess.run([gif_binary(), src, out, str(NOW)], check=True,
                   capture_output=True, env=env)
    return open(out, "rb").read()


def gif_geometry(data):
    """Parse header + walk blocks for the true frame count (a byte search
    for the graphic-control marker overcounts: it occurs inside LZW data)."""
    assert data[:6] in (b"GIF87a", b"GIF89a"), "not a GIF"
    w = int.from_bytes(data[6:8], "little")
    h = int.from_bytes(data[8:10], "little")
    i = 13
    if data[10] & 0x80:  # global colour table
        i += 3 * (2 ** ((data[10] & 0x07) + 1))
    frames = 0
    def sub_blocks(i):
        while data[i]:
            i += 1 + data[i]
        return i + 1
    while i < len(data) and data[i] != 0x3B:  # trailer
        if data[i] == 0x21:      # extension: label + sub-blocks
            i = sub_blocks(i + 2)
        elif data[i] == 0x2C:    # image descriptor
            frames += 1
            packed = data[i + 9]
            i += 10
            if packed & 0x80:    # local colour table
                i += 3 * (2 ** ((packed & 0x07) + 1))
            i = sub_blocks(i + 1)  # LZW min code size + data sub-blocks
        else:
            raise ValueError(f"bad GIF block {data[i]:#x} at {i}")
    return {"width": w, "height": h, "frames": frames, "pixels": w * h}


def build_overlay(s):
    anchors = []
    for i, c in enumerate(s["named"]):
        y = ROW_Y0 + i * ROW_PITCH
        label = html.escape(f"{WORD[band_of(c, s['now'])]} {c['agent']}/{c['lane']}")
        anchors.append(
            f'<a href="#{html.escape(c["agent"])}/{html.escape(c["lane"])}" '
            f'aria-label="{label}" style="position:absolute;left:0;top:{y}px;'
            f'width:{HUMAN_W}px;height:{ROW_H}px"></a>')
    return ("<!doctype html><meta charset=utf-8><title>fleet</title>"
            f'<div style="position:relative;width:{HUMAN_W}px">'
            f'<img src="human.gif" alt="{html.escape(alt_text(s))}">'
            + "".join(anchors) + "</div>").encode()


def build_svg(s):
    rows, h = [], 64 + ROW_PITCH * (len(s["named"]) + 1) + 8
    for i, c in enumerate(s["named"]):
        b, y = band_of(c, s["now"]), 64 + i * ROW_PITCH
        pulse = ('<animate attributeName="opacity" values="1;.35;1" '
                 'dur="1.2s" repeatCount="indefinite"/>'
                 if b == "needs_human" else "")
        rows.append(
            f'<a href="#{html.escape(c["agent"])}/{html.escape(c["lane"])}">'
            f'<rect x="8" y="{y}" width="384" height="{ROW_H}" rx="4" '
            f'fill="{COLOR[b]}">{pulse}</rect>'
            f'<text x="16" y="{y + 14}" fill="#fff" font-size="12">'
            f'{WORD[b]} {html.escape(c["agent"])}/{html.escape(c["lane"])}</text></a>')
    if s["folded"]:
        rows.append(f'<text x="16" y="{64 + len(s["named"]) * ROW_PITCH + 14}" '
                    f'font-size="12">+{s["folded"]} MORE</text>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{HUMAN_W}" '
            f'height="{h}" role="img" aria-label="{html.escape(alt_text(s))}">'
            f'<rect width="100%" height="100%" fill="#12141a"/>'
            f'<text x="12" y="28" fill="#f0f2f5" font-size="15">'
            f'{html.escape(header_line(s))}</text>' + "".join(rows) + "</svg>").encode()


def build_canvas(s):
    data = json.dumps([{"b": band_of(c, s["now"]), "t": f"{WORD[band_of(c, s['now'])]} "
                        f"{c['agent']}/{c['lane']}"} for c in s["named"]])
    h = 64 + ROW_PITCH * (len(s["named"]) + 1) + 8
    js = ("const R=" + data + ",C=" + json.dumps(COLOR) + ";"
          "const x=document.getElementById('c').getContext('2d');"
          "function draw(t){x.fillStyle='#12141a';x.fillRect(0,0,400," + str(h) + ");"
          "x.fillStyle='#f0f2f5';x.font='15px sans-serif';"
          "x.fillText(" + json.dumps(header_line(s)) + ",12,28);"
          "R.forEach((r,i)=>{x.globalAlpha=r.b=='needs_human'?"
          ".65+.35*Math.sin(t/200):1;x.fillStyle=C[r.b];"
          "x.fillRect(8,64+i*22,384,20);x.globalAlpha=1;x.fillStyle='#fff';"
          "x.font='12px sans-serif';x.fillText(r.t,16,78+i*22)});"
          "requestAnimationFrame(draw)}requestAnimationFrame(draw);"
          "document.getElementById('c').onclick=e=>{const i="
          "Math.floor((e.offsetY-64)/22);if(R[i])location.hash=R[i].t};")
    return ("<!doctype html><meta charset=utf-8><title>fleet</title>"
            f'<canvas id="c" width="{HUMAN_W}" height="{h}" role="img" '
            f'aria-label="{html.escape(alt_text(s))}"></canvas>'
            f"<script>{js}</script>").encode()


def build_ansi(s):
    lines = [f"\x1b[1m{header_line(s)}\x1b[0m"]
    for c in s["named"]:
        b = band_of(c, s["now"])
        lines.append(f"\x1b[{ANSI[b]}m{WORD[b]:<9}\x1b[0m {c['agent']}/{c['lane']}")
    if s["folded"]:
        lines.append(f"+{s['folded']} MORE")
    if s["counts"]["done"]:
        lines.append(f"\x1b[{ANSI['done']}m{'DONE':<9}\x1b[0m {s['counts']['done']} lanes")
    return ("\n".join(lines) + "\n").encode()


def coords_name(s):
    c = s["counts"]
    return (f"fleet-n{c['needs_human']}-f{c['failed']}-b{c['blocked']}"
            f"-s{c['stale']}-w{c['working']}-d{c['done']}.gif")


def short_url(s):
    slug = hashlib.sha256(header_line(s).encode()).hexdigest()[:6]
    return f"https://fleet.example/f/{slug}"  # placeholder, NOT live


# capability rubric: judgement, published so it can be reweighted
INFO_KEYS = ["exact_counts", "named_exceptions", "clickable_rows",
             "machine_readable", "animated_alert", "embeds_chat_email",
             "no_js_no_server", "accessible_text"]
INFO = {
    "human_gif":           [1, 1, 0, 0, 1, 1, 1, 0],
    "micro_gif":           [1, 0, 0, 0, 1, 1, 1, 0],
    "gif_html_overlay":    [1, 1, 1, 1, 1, 0, 1, 1],
    "tiny_gif_url":        [1, 0, 1, 0, 1, 1, 0, 0],  # detail behind fetch
    "coords_filename_alt": [1, 1, 0, 1, 1, 1, 1, 1],  # alt names top exception
    "svg_animated":        [1, 1, 1, 1, 1, 0, 1, 1],  # chat/email strip SVG
    "html_canvas":         [1, 1, 1, 0, 1, 0, 0, 0],  # canvas pixels, needs JS
    "terminal_ansi":       [1, 1, 0, 1, 0, 0, 1, 1],  # blink is terminal-dependent
}
CODED = {"micro_gif", "tiny_gif_url", "coords_filename_alt"}  # legend lookup


def artifacts(rows, s, tmp):
    """name -> (bytes, kind) ; kind: binary|text|mixed"""
    human = render_gif(rows, False, tmp)
    micro = render_gif(rows, True, tmp)
    overlay = build_overlay(s)
    url_line = (short_url(s) + "\n").encode()
    alt_line = f"![{alt_text(s)}]({coords_name(s)})\n".encode()
    return {
        "human_gif": (human, "binary"),
        "micro_gif": (micro, "binary"),
        "gif_html_overlay": (human + overlay, "mixed"),
        "tiny_gif_url": (micro + url_line, "mixed"),
        "coords_filename_alt": (micro + alt_line, "mixed"),
        "svg_animated": (build_svg(s), "text"),
        "html_canvas": (build_canvas(s), "text"),
        "terminal_ansi": (build_ansi(s), "text"),
    }, {"human_gif_bytes": len(human), "micro_gif_bytes": len(micro),
        "overlay_html_bytes": len(overlay), "url_line_bytes": len(url_line),
        "alt_line_bytes": len(alt_line), "filename": coords_name(s),
        "url_placeholder": short_url(s)}


def median_ms(fn, repeats):
    ts = []
    for _ in range(repeats):
        t0 = time.perf_counter(); fn(); ts.append((time.perf_counter() - t0) * 1000)
    return round(st.median(ts), 3)


def parse_back_ms(name, data, repeats=200):
    """Agent-side triage extraction from text; GIFs: vision-only -> None."""
    if name in ("human_gif", "micro_gif"):
        return None
    text = data.decode("utf-8", "ignore")
    pat = re.compile(r"(\d+)\s+(NEEDS YOU|FAILED|BLOCKED|STALE|WORKING|DONE)")
    if not pat.search(text):
        return None  # counts not in the artifact as text (e.g. behind URL)
    return median_ms(lambda: pat.findall(text), repeats)


def measure(rows, label, repeats=15):
    s = state(rows)
    with tempfile.TemporaryDirectory() as tmp:
        arts, parts = artifacts(rows, s, tmp)
        builders = {
            "human_gif": lambda: render_gif(rows, False, tmp),
            "micro_gif": lambda: render_gif(rows, True, tmp),
            "gif_html_overlay": lambda: build_overlay(s),
            "tiny_gif_url": lambda: short_url(s),
            "coords_filename_alt": lambda: alt_text(s),
            "svg_animated": lambda: build_svg(s),
            "html_canvas": lambda: build_canvas(s),
            "terminal_ansi": lambda: build_ansi(s),
        }
        render_ms = {k: median_ms(f, repeats) for k, f in builders.items()}
    # overlay/tiny/coords marginal build only; their GIF render is the
    # human/micro row above - total = gif render + marginal (labelled).
    render_ms["gif_html_overlay"] = round(render_ms["human_gif"] + render_ms["gif_html_overlay"], 3)
    render_ms["tiny_gif_url"] = round(render_ms["micro_gif"] + render_ms["tiny_gif_url"], 3)
    render_ms["coords_filename_alt"] = round(render_ms["micro_gif"] + render_ms["coords_filename_alt"], 3)

    scan = sum(1 for b in BANDS if s["counts"][b]) + len(s["named"])
    out = {}
    for name, (data, kind) in arts.items():
        n = len(data)
        text_chars = len(data.decode("utf-8", "ignore")) if kind == "text" else None
        out[name] = {
            "bytes": n, "kind": kind,
            "render_ms_median": render_ms[name],
            "parse_back_ms_median": parse_back_ms(name, data),
            # chars/4 ESTIMATE (no tiktoken): text as-is; binary as base64
            "tok_est_text": (max(1, round(text_chars / 4)) if text_chars else None),
            "tok_est_base64": round(4 * ((n + 2) // 3) / 4),
            "scan_elements": scan,
            "glance_s_proxy": round(0.25 + 0.09 * scan
                                    + (0.40 if name in CODED else 0), 2),
            "info": dict(zip(INFO_KEYS, INFO[name])),
            "info_score": sum(INFO[name]),
        }
        if name in ("human_gif", "micro_gif"):
            out[name].update(gif_geometry(data))
    return {"corpus": label, "lanes": len(s["cells"]), "counts": s["counts"],
            "named_rows": len(s["named"]), "folded": s["folded"],
            "header": header_line(s), "parts": parts, "formats": out,
            "pareto": pareto(out),
            # The unweighted info count hides hard constraints: a format
            # that cannot embed in chat/email is not a substitute there,
            # however small. Frontier within each constraint subset:
            "pareto_embeds_chat_email": pareto(
                {k: v for k, v in out.items() if v["info"]["embeds_chat_email"]}),
            "pareto_no_js_no_server": pareto(
                {k: v for k, v in out.items() if v["info"]["no_js_no_server"]})}


def pareto(formats):
    """Non-dominated on (bytes, glance proxy, -info)."""
    front = []
    for name, v in formats.items():
        key = (v["bytes"], v["glance_s_proxy"], -v["info_score"])
        dominated = any(
            o != name and all(a <= b for a, b in zip(
                (w["bytes"], w["glance_s_proxy"], -w["info_score"]), key))
            and any(a < b for a, b in zip(
                (w["bytes"], w["glance_s_proxy"], -w["info_score"]), key))
            for o, w in formats.items())
        if not dominated:
            front.append(name)
    return sorted(front, key=lambda n: formats[n]["bytes"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lanes", type=int, default=36)
    ap.add_argument("--repeats", type=int, default=15)
    ap.add_argument("--corpus", default=os.path.join(HERE, "checkins.jsonl"),
                    help="real JSONL log (default repo checkins.jsonl if present)")
    ap.add_argument("--out", help="write artifacts of the synthetic fleet here")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    synth = synthetic(a.lanes)
    results = [measure(synth, f"synthetic seeded fleet ({a.lanes} lanes)", a.repeats)]
    scaling = {n: {k: v["bytes"] for k, v in
                   measure(synthetic(n), f"synthetic {n}", 3)["formats"].items()}
               for n in (12, 36, 73) if n != a.lanes}
    scaling[a.lanes] = {k: v["bytes"] for k, v in results[0]["formats"].items()}
    if a.corpus and os.path.exists(a.corpus):
        real = load_jsonl(a.corpus)
        if real:
            results.append(measure(real, f"real log {os.path.basename(a.corpus)} "
                                         f"({len(real)} check-ins)", a.repeats))
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        s = state(synth)
        with tempfile.TemporaryDirectory() as tmp:
            arts, _ = artifacts(synth, s, tmp)
        ext = {"human_gif": "human.gif", "micro_gif": "micro.gif",
               "gif_html_overlay": "overlay.html+human.gif",
               "tiny_gif_url": "micro.gif+url.txt",
               "coords_filename_alt": coords_name(s) + "+alt.md",
               "svg_animated": "fleet.svg", "html_canvas": "fleet.html",
               "terminal_ansi": "fleet.ansi.txt"}
        for name, (data, _) in arts.items():
            open(os.path.join(a.out, ext[name]), "wb").write(data)

    payload = {"now_fixed": NOW, "tokenizer": "chars/4 ESTIMATE (tiktoken absent)",
               "attention": "glance_s PROXY, unvalidated - see module docstring",
               "results": results, "scaling_bytes_synthetic": scaling}
    if a.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    for r in results:
        print(f"\n== {r['corpus']}: {r['header']} "
              f"(named rows {r['named_rows']}, folded {r['folded']}) ==")
        print(f"{'format':22}{'bytes':>8}{'render ms':>11}{'tok est':>9}"
              f"{'glance*':>9}{'info/8':>8}  pareto")
        for name, v in sorted(r["formats"].items(), key=lambda kv: kv[1]["bytes"]):
            tok = v["tok_est_text"] if v["tok_est_text"] is not None else v["tok_est_base64"]
            print(f"{name:22}{v['bytes']:8}{v['render_ms_median']:11}"
                  f"{tok:9}{v['glance_s_proxy']:8}s{v['info_score']:8}"
                  f"  {'*' if name in r['pareto'] else ''}")
        print("pareto (bytes, glance proxy, info):", ", ".join(r["pareto"]))
        print("pareto within chat/email-embeddable:",
              ", ".join(r["pareto_embeds_chat_email"]))
        print("pareto within no-JS/no-server:",
              ", ".join(r["pareto_no_js_no_server"]))
    print("\nscaling bytes (synthetic):", json.dumps(scaling, sort_keys=True))
    print("* glance = unvalidated attention proxy; tok = chars/4 estimate "
          "(text source, or base64 for binary/mixed). tiny_gif_url URL is a "
          "placeholder - no server measured.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
