#!/usr/bin/env python3
"""Human-first legibility PROXY (v0.5.0): plain words, named rows.

SYNTHETIC fleet only: !6 B6 W4 D57 S1 (6 needs-human, 6 blocked,
4 working of which 1 stale, 57 done). The default render must be
readable without a codebook: ~400px wide, a plain-word header band,
one named row per exception/working/stale lane (status WORD +
agent/lane), done collapsed to one row, legend footer in-frame.
Words are asserted from frame-0 PIXELS via 5x5 glyph templates
(main.rs font), not from stdout -- stdout triage codes are the
machine dialect and prove nothing about what a human sees.

The old cryptic grid is opt-in only (FLEET_MICRO=1 for main.rs;
the rust/ crate uses FLEET_GIF_MICRO=1): same fleet must render
smaller with the coded header. This is a machine proxy, NOT human
evidence; the human 3-second claim stays NOT YET RUN
(docs/THREE-SECOND-TEST.md).
"""
import json, os, shutil, subprocess, tempfile
from collections import Counter
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1797523038  # 2026-12-17T15:57:18Z -> header stamp 15:57Z
RED, AMBER, GREEN = (210, 35, 35), (240, 210, 40), (34, 160, 70)
FILL = {"needs": RED, "blocked": (215, 125, 25), "stale": AMBER,
        "working": GREEN, "done": (45, 95, 180)}
# Human layout contract (main.rs): header 72, rows top 80, row h 20,
# pitch 22, legend 48. Named cap 18; this fleet needs 16 named rows.
HEADER_H, ROWS_TOP, ROW_H, ROW_PITCH, LEGEND_H = 72, 80, 20, 22, 68
WORD_X, LANE_X = 42, 162

# 5x5 glyph templates (main.rs `glyph`), for OCR-ing words out of
# the image itself. Space = blank glyph.
GLYPH = {
    " ": ["00000"] * 5,
    "!": ["00100", "00100", "00100", "00000", "00100"],
    "+": ["00100", "00100", "01110", "00100", "00100"],
    "/": ["00001", "00010", "00100", "01000", "10000"],
    ":": ["00000", "00100", "00000", "00100", "00000"],
    "-": ["00000", "00000", "01110", "00000", "00000"],
    "A": ["01110", "10001", "11111", "10001", "10001"],
    "B": ["11110", "10001", "11110", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "11110", "10000", "11111"],
    "F": ["11111", "10000", "11110", "10000", "10000"],
    "G": ["01110", "10001", "10111", "10001", "01111"],
    "H": ["10001", "10001", "11111", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "01110"],
    "K": ["10001", "10010", "11100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001"],
    "O": ["01110", "10001", "10001", "10001", "01110"],
    "R": ["11110", "10001", "11110", "10010", "10001"],
    "S": ["01111", "10000", "01110", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "01110"],
    "W": ["10001", "10001", "10101", "10101", "01010"],
    "Y": ["10001", "01010", "00100", "00100", "00100"],
    "Z": ["11111", "00010", "00100", "01000", "11111"],
    "0": ["01110", "10001", "10011", "10101", "01110"],
    "1": ["00100", "01100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00010", "00100", "11111"],
    "3": ["11110", "00001", "01110", "00001", "11110"],
    "4": ["00010", "00110", "01010", "11111", "00010"],
    "5": ["11111", "10000", "11110", "00001", "11110"],
    "6": ["01110", "10000", "11110", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "00100"],
    "8": ["01110", "10001", "01110", "10001", "01110"],
    "9": ["01110", "10001", "01111", "00001", "01110"]}


def ocr(rgb, x, y, scale, text, bg):
    """Assert `text` is drawn at (x, y): ink = any pixel != bg fill."""
    for j, ch in enumerate(text):
        pat = ["".join(
            "1" if rgb.getpixel((x + j * 6 * scale + rx * scale,
                                 y + ry * scale)) != bg else "0"
            for rx in range(5)) for ry in range(5)]
        assert pat == GLYPH[ch], (text, j, ch, pat)


def rows_spec():
    rows = []

    def add(status, n, prefix, age=10):
        for i in range(n):
            rows.append({"agent": f"a{i % 10}", "lane": f"{prefix}-{i}",
                         "status": status, "note": "synthetic",
                         "ts": NOW - age - i})
    add("needs_human", 6, "need")
    add("blocked", 6, "block")
    add("working", 1, "stale", age=2000)   # the S1 inside W4
    add("working", 3, "fresh")
    add("done", 57, "done")
    return rows


d = tempfile.mkdtemp(prefix="fleet-human-legibility-", dir=ROOT)
try:
    binp = os.environ.get("FLEET_GIF_BIN") or os.path.join(d, "fleet-gif")
    if not os.environ.get("FLEET_GIF_BIN"):
        rustc = shutil.which("rustc") or os.path.expanduser(
            "~/.cargo/bin/rustc")
        subprocess.run([rustc, "-O", "-o", binp,
                        os.path.join(ROOT, "main.rs")],
                       check=True, capture_output=True)
    jl = os.path.join(d, "checkins.jsonl")
    open(jl, "w").write(
        "\n".join(json.dumps(r) for r in rows_spec()) + "\n")

    def render(name, micro=False):
        gif = os.path.join(d, name)
        env = {k: v for k, v in os.environ.items()
               if k not in ("FLEET_MICRO", "FLEET_GIF_MICRO")}
        env["FLEET_VERBOSE"] = "1"
        if micro:
            env["FLEET_MICRO"] = "1"
        o = subprocess.run([binp, jl, gif, str(NOW)], check=True,
                           capture_output=True, text=True, env=env)
        return gif, o.stdout

    # --- human default -------------------------------------------------
    gif, out = render("human.gif")
    # 16 named rows (6 needs + 6 blocked + 1 stale + 3 fresh) + 1 done
    # summary row = 17 display rows; 57 done lanes are ONE row.
    n_rows = 17
    height = (ROWS_TOP + (n_rows - 1) * ROW_PITCH + ROW_H + 8
              + LEGEND_H)
    assert f"cells=73 display={n_rows} 400x{height} frames=4" in out, out
    assert "triage=!6 F0 B6 W4 D57 S1" in out, out  # machine dialect
    legend = [l for l in out.splitlines()[1:] if " age=" in l]
    assert len(legend) == n_rows, legend
    assert legend[-1].startswith("fleet/done done") \
        and "x57" in legend[-1], legend[-1]
    assert sum(" done " in l for l in legend) == 1, legend  # collapsed

    im = Image.open(gif)
    assert im.size == (400, height) and im.n_frames == 4, im.size
    assert im.info.get("duration", 0) >= 100, im.info  # frame 0 held
    im.seek(0)
    rgb = im.convert("RGB")

    # Header band: full-width red (needs-human), exactly HEADER_H tall.
    assert rgb.getpixel((1, 1)) == RED
    assert rgb.getpixel((399, HEADER_H - 1)) == RED
    assert rgb.getpixel((1, HEADER_H)) != RED  # band ends, bg begins
    hdr = Counter(rgb.crop((0, 0, 400, HEADER_H)).getdata())
    assert hdr.most_common(1)[0][0] == RED, hdr.most_common(3)
    # Plain-word header, OCR'd from pixels (scale 3 headline, scale 2
    # count lines; exact counts, stale named, clock in words' company).
    ocr(rgb, 12, 9, 3, "6 NEED YOU", RED)
    ocr(rgb, 12, 34, 2, "6 BLOCKED  4 WORKING", RED)
    ocr(rgb, 12, 52, 2, "57 DONE  1 STALE  15:57Z", RED)

    # Rows: urgency order by fill, status WORD + named lane per row.
    expect = (["needs"] * 6 + ["blocked"] * 6 + ["stale"]
              + ["working"] * 3 + ["done"])
    words = {"needs": "NEEDS YOU", "blocked": "BLOCKED",
             "stale": "STALE", "working": "WORKING"}
    lanes = (["A0/NEED-0"] + [None] * 5 + ["A0/BLOCK-0"] + [None] * 5
             + ["A0/STALE-0", "A0/FRESH-0", None, None, None])
    for i, band in enumerate(expect):
        y = ROWS_TOP + i * ROW_PITCH
        fill = rgb.getpixel((388, y + 2))  # above text, inside row
        assert fill == FILL[band], (i, band, fill)
        # row is a full-width band, not a cryptic cell
        assert rgb.getpixel((12, y + 2)) == FILL[band], (i, band)
        if band in words:
            ocr(rgb, WORD_X, y + 5, 2, words[band], FILL[band])
        if lanes[i]:
            ocr(rgb, LANE_X, y + 5, 2, lanes[i], FILL[band])
    # Done collapsed: last row reads the exact count in words.
    y_done = ROWS_TOP + 16 * ROW_PITCH
    ocr(rgb, WORD_X, y_done + 5, 2, "DONE 57 LANES", FILL["done"])

    # Legend footer in-frame: chip + plain word, both lines.
    legend_y = ROWS_TOP + (n_rows - 1) * ROW_PITCH + ROW_H + 8
    bg = rgb.getpixel((1, legend_y + LEGEND_H - 1))
    ocr(rgb, 30, legend_y + 9, 2, "NEEDS YOU", bg)
    ocr(rgb, 30, legend_y + 29, 2, "STALE", bg)
    assert rgb.getpixel((13, legend_y + 9)) == RED  # needs chip

    # --- micro opt-in: smaller, coded, never the default ---------------
    mgif, mout = render("micro.gif", micro=True)
    assert "display=17 170x146" in mout, mout.splitlines()[0]
    mim = Image.open(mgif)
    assert mim.size == (170, 146) and mim.size[0] < 400, mim.size
    mim.seek(0)
    mrgb = mim.convert("RGB")
    assert mrgb.getpixel((1, 12)) == RED          # 14px coded header
    assert mrgb.getpixel((1, HEADER_H)) != RED    # no human header band
    # coded counts in the 14px strip: "!6B6W4D57S1" -- the codebook
    # a human default must not require.
    ocr(mrgb, 3, 2, 2, "!6B6W4D57S1", RED)

    # --- alt text speaks plain words where it exists -------------------
    alt = open(os.path.join(ROOT, "assets",
                            "flowchart.gif.alt.txt")).read()
    for word in ("NEEDS YOU", "FAILED", "BLOCKED", "WORKING", "DONE",
                 "needs attention first", "N means needs you"):
        assert word.lower() in alt.lower(), (word, alt[:200])
    assert "!1 F1 B1" not in alt and "!NEEDS" not in alt, alt[:200]

    print(f"test_human_legibility PASS human 400x{height} "
          f"({os.path.getsize(gif)}B) header '6 NEED YOU' / "
          "'6 BLOCKED  4 WORKING' / '57 DONE  1 STALE' OCR'd from "
          f"frame 0; {n_rows} rows (16 named + DONE 57 LANES); "
          f"micro opt-in 170x146 coded '!6B6W4D57S1' "
          f"({os.path.getsize(mgif)}B); alt plain words "
          "(proxy only; human 3s claim UNPROVEN)")
finally:
    shutil.rmtree(d, ignore_errors=True)
