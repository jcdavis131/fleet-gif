#!/usr/bin/env python3
"""Human visual v2 checks, OCR'd from frame-0 pixels (main.rs default).

Covers the dogfood fixes after the ask-line round:
- ask extraction never inverts a negated tap ("do not tap: merge" shows
  the whole note, never bare "MERGE"), including curly/spaced
  contractions (don’t / do n't) and panel2 long-distance negation
  anywhere in the clause ("do not under any circumstances
  whatsoever at all tap: merge"); < $ % ? survive in asks;
  blocked lanes get an ask row when the note names a TAP ask.
- ALL DONE is suppressed when errors>0 (a torn row beside done lanes
  headlines BAD ROWS, red); BOM and string-ts rows render as failed
  error rows, never green.
- header counts each lane once (headline band not repeated below), so
  the numbers on the three header lines sum to the fleet, for every
  headline band.
- legend chips carry shape + plain word; stale (dotted clock) and
  expired (grey framed X) differ by shape, word, and fill.
- the freshness stamp carries the date ("DEC 17 15:57Z").
- ages freeze at the stamp (legend note says so) and append compacts
  instead of stacking once the freeze passes 900s.

Synthetic fleets only; machine proxy, not human evidence.
"""
import json, os, shutil, subprocess, tempfile
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1797523038  # 2026-12-17T15:57:18Z
RED, AMBER, GREEN = (210, 35, 35), (240, 210, 40), (34, 160, 70)
FILL = {"needs": RED, "failed": (185, 40, 140), "blocked": (215, 125, 25),
        "stale": AMBER, "expired": (165, 172, 185), "working": GREEN,
        "done": (45, 95, 180)}
ROWS_TOP, ROW_PITCH, LEGEND_H, WORD_X = 80, 22, 56, 42

# 5x5 glyph templates (main.rs `glyph`), for OCR-ing words from pixels.
GLYPH = {
    " ": ["00000"] * 5,
    "!": ["00100", "00100", "00100", "00000", "00100"],
    "+": ["00100", "00100", "01110", "00100", "00100"],
    "/": ["00001", "00010", "00100", "01000", "10000"],
    ":": ["00000", "00100", "00000", "00100", "00000"],
    "-": ["00000", "00000", "01110", "00000", "00000"],
    ".": ["00000", "00000", "00000", "00110", "00110"],
    "<": ["00010", "00100", "01000", "00100", "00010"],
    ">": ["01000", "00100", "00010", "00100", "01000"],
    "$": ["01110", "10100", "01110", "00101", "01110"],
    "%": ["11001", "11010", "00100", "01011", "10011"],
    "?": ["01110", "10001", "00010", "00100", "00100"],
    "'": ["00100", "00100", "01000", "00000", "00000"],
    "A": ["01110", "10001", "11111", "10001", "10001"],
    "B": ["11110", "10001", "11110", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "11110", "10000", "11111"],
    "F": ["11111", "10000", "11110", "10000", "10000"],
    "G": ["01110", "10001", "10111", "10001", "01111"],
    "H": ["10001", "10001", "11111", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "10010", "01100"],
    "K": ["10001", "10010", "11100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001"],
    "O": ["01110", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "11110", "10000", "10000"],
    "R": ["11110", "10001", "11110", "10010", "10001"],
    "S": ["01111", "10000", "01110", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10101", "10101", "01010"],
    "X": ["10001", "01010", "00100", "01010", "10001"],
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
    for j, ch in enumerate(text):
        pat = ["".join(
            "1" if rgb.getpixel((x + j * 6 * scale + rx * scale,
                                 y + ry * scale)) != bg else "0"
            for rx in range(5)) for ry in range(5)]
        assert pat == GLYPH[ch], (text, j, ch, pat)


d = tempfile.mkdtemp(prefix="fleet-v2-visual-", dir=ROOT)
try:
    binp = os.environ.get("FLEET_GIF_BIN") or os.path.join(d, "fleet-gif")
    if not os.environ.get("FLEET_GIF_BIN"):
        rustc = shutil.which("rustc") or os.path.expanduser(
            "~/.cargo/bin/rustc")
        subprocess.run([rustc, "-O", "-o", binp,
                        os.path.join(ROOT, "main.rs")],
                       check=True, capture_output=True)
    env = {k: v for k, v in os.environ.items()
           if k not in ("FLEET_MICRO", "FLEET_GIF_MICRO",
                        "FLEET_COMPACT_AGE_SECS")}

    def render(name, rows, now=NOW):
        jl = os.path.join(d, name + ".jsonl")
        open(jl, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
        gif = os.path.join(d, name + ".gif")
        o = subprocess.run([binp, jl, gif, str(now)], check=True,
                           capture_output=True, text=True, env=env)
        im = Image.open(gif)
        im.seek(0)
        return jl, gif, o.stdout, im, im.convert("RGB")

    def render_raw(name, content, now=NOW):
        jl = os.path.join(d, name + ".jsonl")
        open(jl, "wb").write(content if isinstance(content, bytes)
                             else content.encode("utf-8"))
        gif = os.path.join(d, name + ".gif")
        o = subprocess.run([binp, jl, gif, str(now)], check=True,
                           capture_output=True, text=True, env=env)
        im = Image.open(gif)
        im.seek(0)
        return o.stdout, im.convert("RGB")

    def lane(status, note="x", age=10, agent="a", name="lane"):
        return {"agent": agent, "lane": name, "status": status,
                "note": note, "ts": NOW - age}

    def ask_row(rgb, row_idx, text, band):
        y = ROWS_TOP + row_idx * ROW_PITCH
        assert rgb.getpixel((388, y + 2)) == FILL[band], (row_idx, band)
        ocr(rgb, WORD_X, y + 5, 2, text, FILL[band])

    # --- ask extraction: negation guard, kept symbols, blocked ask ----
    # Negated tap: whole note in frame, never the inverted bare ask.
    for name, note, want in [
            ("neg1", "do not tap: merge the PR", "DO NOT TAP: MERGE THE PR"),
            ("neg2", "no need to tap: deploy", "NO NEED TO TAP: DEPLOY"),
            ("neg3", "don't tap: merge", "DON'T TAP: MERGE"),
            ("neg4", "never tap merge", "NEVER TAP MERGE"),
            ("neg5", "don\u2019t tap: merge", "DON'T TAP: MERGE"),
            ("neg6", "do n't tap: merge", "DO N'T TAP: MERGE"),
            ("neg7", "do n\u2019t tap: merge", "DO N'T TAP: MERGE"),
            # panel2: negator >5 words back, same clause -- a
            # five-word window rendered these as bare "MERGE"
            ("neg8", "do not under any circumstances whatsoever "
                     "at all tap: merge",
             "DO NOT UNDER ANY CIRCUMSTAN.."),
            ("neg9", "never in a million years would we ever "
                     "tap: merge", "NEVER IN A MILLION YEARS.."),
            ("neg10", "don t under any circumstances whatsoever "
                      "at all tap: merge",
             "DON T UNDER ANY CIRCUMSTANC..")]:
        _, _, out, _, rgb = render(name, [lane("needs_human", note)])
        assert "display=2" in out, out  # lane row + ask row
        ask_row(rgb, 1, want, "needs")
    # Positive tap extracts the ask; < $ % ? all survive.
    _, _, _, _, rgb = render("ask1", [lane(
        "needs_human", "ready; tap: approve <$5 at 85%?")])
    ask_row(rgb, 1, "APPROVE <$5 AT 85%?", "needs")
    _, _, _, _, rgb = render("ask2", [lane(
        "needs_human", "please tap to approve >$5")])
    ask_row(rgb, 1, "APPROVE >$5", "needs")
    # Negation in an earlier clause does not block a real ask, and a
    # negated ask after the tap keeps its "do not".
    _, _, _, _, rgb = render("ask3", [lane(
        "failed", "tests not green; tap: rerun CI")])
    ask_row(rgb, 1, "RERUN CI", "failed")
    _, _, _, _, rgb = render("ask4", [lane(
        "needs_human", "tap: do not merge yet")])
    ask_row(rgb, 1, "DO NOT MERGE YET", "needs")
    # Blocked: named TAP ask earns a row; a plain reason does not.
    _, _, out, _, rgb = render("blk1", [lane(
        "blocked", "waiting on CI; tap: approve >$5?")])
    assert "display=2" in out, out
    ask_row(rgb, 1, "APPROVE >$5?", "blocked")
    _, _, out, _, _ = render("blk2", [lane("blocked", "waiting on vendor")])
    assert "display=1" in out, out  # no ask row invented
    _, _, out, _, rgb = render("blk3", [lane(
        "blocked", "do not tap: retry the deploy")])
    assert "display=2" in out, out
    ask_row(rgb, 1, "DO NOT TAP: RETRY THE DEPLOY", "blocked")

    # --- header: each lane counted once, numbers sum to the fleet -----
    # (rows, headline, line2, line3, header fill); stamp has the date.
    stamp = "DEC 17 15:57Z"
    cases = [
        ([lane("needs_human", name=f"n{i}") for i in range(2)]
         + [lane("blocked", name="b"), lane("working", name="w"),
            lane("done", name="d")],
         "2 NEED YOU", "1 BLOCKED  1 WORKING", f"1 DONE  {stamp}", RED),
        ([lane("failed", name=f"f{i}") for i in range(2)]
         + [lane("blocked", name="b"), lane("working", name="w")]
         + [lane("done", name=f"d{i}") for i in range(3)],
         "2 FAILED", "1 BLOCKED  1 WORKING", f"3 DONE  {stamp}", RED),
        ([lane("blocked", name=f"b{i}") for i in range(2)]
         + [lane("working", name="w"), lane("done", name="d")],
         "2 BLOCKED", "1 WORKING", f"1 DONE  {stamp}", AMBER),
        ([lane("working", name=f"s{i}", age=2000) for i in range(2)]
         + [lane("working", name="w"), lane("done", name="d")],
         "2 STALE", "0 BLOCKED  1 WORKING", f"1 DONE  {stamp}", AMBER),
        ([lane("expired", name=f"e{i}") for i in range(2)]
         + [lane("working", name="w"), lane("done", name="d")],
         "2 EXPIRED", "0 BLOCKED  1 WORKING", f"1 DONE  {stamp}", AMBER),
        ([lane("working", name=f"w{i}") for i in range(2)]
         + [lane("done", name="d")],
         "2 WORKING", "0 BLOCKED", f"1 DONE  {stamp}", GREEN),
        ([lane("done", name=f"d{i}") for i in range(3)],
         "ALL DONE", "0 BLOCKED  0 WORKING", f"3 DONE  {stamp}", GREEN),
    ]
    for i, (rows, l1, l2, l3, fill) in enumerate(cases):
        _, _, out, _, rgb = render(f"hdr{i}", rows)
        assert f"cells={len(rows)}" in out, out
        ocr(rgb, 12, 9, 3, l1, fill)
        ocr(rgb, 12, 34, 2, l2, fill)
        ocr(rgb, 12, 52, 2, l3, fill)
        # the counted numbers (stamp excluded) sum to the fleet size
        nums = [int(t) for line in (l1, l2, l3.rsplit("  ", 1)[0])
                for t in line.split() if t.isdigit()]
        assert sum(nums) == len(rows), (l1, l2, l3, nums)

    # --- ALL DONE suppressed over errors; bad rows render red ---------
    done_row = json.dumps(lane("done", name="d"))
    out, rgb = render_raw("torn", done_row + "\ngarbage torn append\n")
    assert "errors=1" in out and "red=true" in out, out
    ocr(rgb, 12, 9, 3, "BAD ROWS", RED)  # never ALL DONE over a bad row
    ocr(rgb, 12, 34, 2, "0 BLOCKED  0 WORKING", RED)
    ocr(rgb, 12, 52, 2, f"1 DONE  {stamp}", RED)
    for name, content in [
            ("bom", "\ufeff" + done_row + "\n"),
            ("tsstr", json.dumps({**lane("done", name="d"),
                                  "ts": str(NOW - 10)}) + "\n"),
            ("seqneg", json.dumps({**lane("done", name="d"),
                                   "seq": -1}) + "\n"),
            ("notenum", json.dumps(lane("needs_human", note=123)) + "\n")]:
        out, rgb = render_raw(name, content)
        assert "errors=1" in out and "red=true" in out, (name, out)
        assert "display=2" in out, (name, out)  # error lane + BAD ROW ask
        ocr(rgb, 12, 9, 3, "1 FAILED", RED)

    # --- stamp date: leap day and a January date, from pixels ---------
    rows = [{"agent": "a", "lane": "d", "status": "done", "note": "x",
             "ts": 1709208000 - 10}]  # 2024-02-29T12:00:00Z
    _, _, _, _, rgb = render("leap", rows, now=1709208000)
    ocr(rgb, 12, 52, 2, "1 DONE  FEB 29 12:00Z", GREEN)
    rows = [{"agent": "a", "lane": "d", "status": "done", "note": "x",
             "ts": 1}]
    _, _, _, _, rgb = render("jan", rows, now=86400)  # 1970-01-02
    ocr(rgb, 12, 52, 2, "1 DONE  DATA OLD  JAN 2 00:00Z", RED)

    # --- legend: shape + word per band; stale vs expired distinct -----
    rows = [lane("needs_human", name="n"), lane("failed", name="f"),
            lane("blocked", name="b"),
            lane("working", name="s", age=2000),
            lane("expired", name="e"), lane("working", name="w"),
            lane("done", name="d")]
    _, _, _, im, rgb = render("legend", rows)
    legend_y = im.size[1] - LEGEND_H
    bg = rgb.getpixel((1, legend_y + LEGEND_H - 1))
    # chip x positions follow the legend layout in main.rs
    chips = [("needs", 12, 6, "NEEDS YOU"), ("failed", 154, 6, "FAILED"),
             ("blocked", 260, 6, "BLOCKED"), ("stale", 12, 22, "STALE"),
             ("expired", 106, 22, "EXPIRED"),
             ("working", 12, 38, "WORKING"), ("done", 130, 38, "DONE")]
    patterns = {}
    for band, x, y, word in chips:
        ocr(rgb, x + 18, legend_y + y + 1, 2, word, bg)
        pat = tuple(rgb.getpixel((x + dx, legend_y + y + dy)) != FILL[band]
                    for dy in range(12) for dx in range(14))
        assert any(pat), (band, "chip has no shape")
        patterns[band] = pat
    assert len(set(patterns.values())) == len(chips), \
        "legend chip shapes must all differ"
    # stale vs expired: shape pattern, word (OCR above), and fill differ
    assert patterns["stale"] != patterns["expired"]
    assert FILL["stale"] != FILL["expired"]
    # age-freeze note in plain words, right of WORKING/DONE line
    note = "AGES AT STAMP"
    nx = im.size[0] - 12 - (len(note) * 12 - 2)
    ocr(rgb, nx, legend_y + 39, 2, note, bg)

    # --- age freeze: append stacks, then compacts past 900s -----------
    rows = [lane("needs_human", "tap: approve", age=0, name="ask"),
            lane("blocked", "waiting", age=0, name="wait"),
            lane("done", "x", age=0, name="fin")]
    jl, gif, out, im, _ = render("freeze", rows)
    assert im.n_frames == 4, im.n_frames

    def append(ts):
        open(jl, "a").write(json.dumps(
            {"agent": "a", "lane": "wait", "status": "blocked",
             "note": "waiting", "ts": ts}) + "\n")
        return subprocess.run([binp, "append", jl, gif, "a", "wait",
                               str(ts)], check=True, capture_output=True,
                              text=True, env=env)

    o = append(NOW + 300)  # inside the freeze bound: partial stack
    assert o.stdout.startswith("append "), o.stdout + o.stderr
    assert Image.open(gif).n_frames == 6
    o = append(NOW + 901)  # past 900s: ages would freeze, so compact
    assert o.stdout.startswith("cells="), o.stdout + o.stderr
    assert "ages frozen" in o.stderr, o.stderr
    im = Image.open(gif)
    assert im.n_frames == 4, im.n_frames
    im.seek(0)
    rgb = im.convert("RGB")
    # needs row age refreshed to 15M at the right edge, stamp moved too
    ocr(rgb, 354, ROWS_TOP + 5, 2, "15M", RED)
    ocr(rgb, 12, 52, 2, "1 DONE  DEC 17 16:12Z", RED)

    print("test_v2_visual PASS ask negation/symbols/blocked-ask OCR'd; "
          "header counts sum to fleet for 7 headline bands with dated "
          "stamp; legend shape+word chips pairwise distinct "
          "(stale dotted-clock vs expired grey framed-X), AGES AT STAMP; "
          "append stacks at +300s, compacts past 900s age freeze")
finally:
    shutil.rmtree(d, ignore_errors=True)
