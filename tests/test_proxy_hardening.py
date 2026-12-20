#!/usr/bin/env python3
"""Proxy hardening for the 3-second design target (machine checks only).

Complements tests/test_scale_3sec.py with invariants a glance depends on
but scale tests do not cover, exercised on the exact synthetic stimuli
the human study would show (study/gen_stimuli.py SCENARIOS):

  * determinism: same fleet, any JSONL line order -> byte-identical GIF
    (a stimulus / triage image must not depend on append order noise)
  * header stability: header strip pixel-identical in every frame
    (animation must never change the triage answer mid-loop)
  * thumbnail survival: header color still classifies red/amber/green
    after downscale to 160/100/64 px wide (chat-embed thumbnails)
  * deuteranopia simulation: band fills stay pairwise separable
    (shape language is tested in test_scale_3sec.py; this is color)
  * grayscale shape: band cells differ in luminance pattern, not only
    hue (fills alone are NOT luminance-distinct: needs vs done ~2 gray
    levels apart, so the glyph/frame pattern must carry it)
  * study-scenario sanity: every scenario renders display<=60 with the
    header color its ground truth implies

None of this is human evidence. The human claim stays NOT YET RUN until
docs/THREE-SECOND-TEST.md is run with real participants.
"""
import importlib.util, itertools, json, math, os, random, shutil
import subprocess, tempfile
from collections import Counter
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "gen_stimuli", os.path.join(ROOT, "study", "gen_stimuli.py"))
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

RED, AMBER, GREEN = (210, 35, 35), (240, 210, 40), (34, 160, 70)
FILL = {"needs_human": RED, "failed": (185, 40, 140),
        "blocked": (215, 125, 25), "stale": AMBER,
        "working": GREEN, "done": (45, 95, 180)}
# Expected header per study scenario (red: needs/failed; amber:
# blocked/stale; green: clear). Must match ground truth urgency.
HEADER = {"all_clear": GREEN, "one_needs_human": RED,
          "failed_blocked": RED, "stale_only": AMBER, "mixed12": RED,
          "mixed150": RED, "flood100": RED, "done_heavy_blocked": AMBER}

d = tempfile.mkdtemp(prefix="fleet-proxy-hardening-", dir=ROOT)
metrics = []
try:
    binp = os.environ.get("FLEET_GIF_BIN") or os.path.join(d, "fleet-gif")
    if not os.environ.get("FLEET_GIF_BIN"):
        rustc = shutil.which("rustc") or os.path.expanduser("~/.cargo/bin/rustc")
        subprocess.run([rustc, "-O", "-o", binp, os.path.join(ROOT, "main.rs")],
                       check=True, capture_output=True)

    def render(rows, name):
        jl, gif = os.path.join(d, name + ".jsonl"), os.path.join(d, name + ".gif")
        open(jl, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
        o = subprocess.run([binp, jl, gif, str(gen.NOW)], check=True,
                           capture_output=True, text=True)
        return gif, o.stdout

    gifs = {}
    for name, scen in gen.SCENARIOS.items():
        gif, out = render(gen.rows_for(scen), name)
        gifs[name] = gif
        disp = int(out.split("display=")[1].split()[0])
        assert disp <= 60, (name, disp)
        im = Image.open(gif); im.seek(0)
        rgb = im.convert("RGB")
        hdr = Counter(rgb.crop((0, 0, im.size[0], 14)).getdata()) \
            .most_common(1)[0][0]
        assert hdr == HEADER[name], (name, hdr, HEADER[name])
        # header strip identical in every frame
        strips = []
        try:
            while True:
                strips.append(im.convert("RGB")
                              .crop((0, 0, im.size[0], 14)).tobytes())
                im.seek(im.tell() + 1)
        except EOFError:
            pass
        assert len(strips) >= 2 and len(set(strips)) == 1, name
        # thumbnail: mean header color still nearest the true header
        for w in (160, 100, 64):
            t = rgb.resize((w, max(1, round(rgb.size[1] * w / rgb.size[0]))),
                           Image.LANCZOS)
            hh = max(1, round(14 * w / rgb.size[0]))
            px = list(t.crop((0, 0, w, hh)).getdata())
            avg = [sum(c[i] for c in px) / len(px) for i in range(3)]
            near = min((RED, AMBER, GREEN),
                       key=lambda c: sum((avg[i] - c[i]) ** 2 for i in range(3)))
            assert near == HEADER[name], (name, w, avg, near)
    metrics.append("8 study scenarios: display<=60, header color = ground "
                    "truth, header pixel-stable across frames, header "
                    "classifies at 160/100/64px thumbnails")

    # determinism under line-order shuffle (mixed150, the scale scenario)
    rows = gen.rows_for(gen.SCENARIOS["mixed150"])
    base = open(gifs["mixed150"], "rb").read()
    for seed in (1, 2, 3):
        shuffled = random.Random(seed).sample(rows, len(rows))
        gif, _ = render(shuffled, f"shuf{seed}")
        assert open(gif, "rb").read() == base, seed
    metrics.append("determinism: mixed150 byte-identical under 3 shuffles")

    # deuteranopia simulation (Machado-style matrix, severity 1.0 approx):
    # band fills must stay pairwise separable in simulated color space.
    M = [(0.367, 0.861, -0.228), (0.280, 0.673, 0.047),
         (-0.012, 0.043, 0.969)]
    sim = {b: tuple(max(0, min(255, sum(M[i][j] * c[j] for j in range(3))))
                    for i in range(3)) for b, c in FILL.items()}
    worst = min((math.dist(sim[a], sim[b]), a, b)
                for a, b in itertools.combinations(FILL, 2))
    assert worst[0] >= 40, worst
    metrics.append(f"deuteranopia sim: min pairwise fill distance "
                   f"{worst[0]:.1f} ({worst[1]} vs {worst[2]}) >= 40")

    # grayscale shape: first cell of each band in mixed150, binarized by
    # deviation from the cell's dominant gray, pairwise pattern distance.
    im = Image.open(gifs["mixed150"]); im.seek(0)
    rgb = im.convert("RGB")
    cols = (im.size[0] - 2) // 42
    # urgency order puts bands first; find each band's first cell by fill
    cells = []
    for i in range(60):
        x0, y0 = 2 + (i % cols) * 42, 16 + (i // cols) * 26
        crop = rgb.crop((x0, y0, x0 + 40, y0 + 24))
        fill = Counter(crop.getdata()).most_common(1)[0][0]
        cells.append((fill, crop))
    patterns = {}
    for band, fill in FILL.items():
        crop = next(c for f, c in cells if f == fill)
        gray = list(crop.convert("L").getdata())
        dom = Counter(gray).most_common(1)[0][0]
        patterns[band] = [1 if abs(g - dom) > 30 else 0 for g in gray]
    worst_g = min((sum(x != y for x, y in zip(patterns[a], patterns[b])), a, b)
                  for a, b in itertools.combinations(FILL, 2))
    assert worst_g[0] >= 20, worst_g
    metrics.append(f"grayscale shape: min pairwise pattern diff "
                   f"{worst_g[0]}px ({worst_g[1]} vs {worst_g[2]}) >= 20")

    print("test_proxy_hardening PASS (proxy only; human 3s claim UNPROVEN)")
    for m in metrics:
        print(" ", m)
finally:
    shutil.rmtree(d, ignore_errors=True)
