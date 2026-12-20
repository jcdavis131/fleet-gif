#!/usr/bin/env python3
"""fleet triage badge: a self-contained SVG from checkins.jsonl.

    python3 integrations/badge.py checkins.jsonl --out fleet-badge.svg
    python3 integrations/badge.py checkins.jsonl --json   # counts to stdout

The badge is two segments -- ``fleet`` | ``!1 F1 B1 W3 D2 ALERT`` -- colored
by header state (default-theme header colors from main.rs: ALERT #d22323,
WARN #f0d228, OK #22a046). Color is never the only signal: the state word
(ALERT/WARN/OK) is in the visible text, and the SVG carries role="img",
a <title>, and an aria-label with full-word counts for screen readers.
No external references, no script, no network. Stdlib only.
"""
import argparse
import json
import os
import sys
from xml.sax.saxutils import escape as _xml_escape

try:  # package import (python3 -m integrations.badge)
    from .triage import read_checkins
except ImportError:  # direct script (python3 integrations/badge.py)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from triage import read_checkins

# Default-theme header colors (main.rs header_alert/header_warn/header_ok).
STATE_COLORS = {"ALERT": "#d22323", "WARN": "#f0d228", "OK": "#22a046"}
_LABEL_BG = "#24292f"
_FONT = "Verdana,Geneva,DejaVu Sans,sans-serif"


def _ink_on(hex_color):
    """Black or white text, whichever contrasts more (never white-on-yellow)."""
    r, g, b = (int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))

    def lin(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    lum = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    # contrast vs white (lum 1) and vs black (lum 0)
    return "#ffffff" if (1.05 / (lum + 0.05)) >= ((lum + 0.05) / 0.05) else "#000000"


def _segment_width(text):
    # ~6.6px/char at 11px Verdana, plus 10px padding; textLength pins the
    # rendered width so the estimate only needs to be close, never clipped.
    return int(round(len(text) * 6.6)) + 10


def badge_svg(triage, label="fleet"):
    """Render the badge SVG string for a Triage snapshot."""
    value = "%s %s" % (triage.label(), triage.state)
    color = STATE_COLORS[triage.state]
    alt = "fleet triage %s: %s" % (triage.state, triage.words())
    lw, vw = _segment_width(label), _segment_width(value)
    width, height = lw + vw, 20
    esc = lambda s: _xml_escape(s, {'"': "&quot;"})
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'role="img" aria-label="%s">\n'
        "<title>%s</title>\n"
        '<rect width="%d" height="%d" fill="%s"/>\n'
        '<rect x="%d" width="%d" height="%d" fill="%s"/>\n'
        '<g font-family="%s" font-size="11" text-anchor="middle">\n'
        '<text x="%d" y="14" fill="%s" textLength="%d">%s</text>\n'
        '<text x="%d" y="14" fill="%s" textLength="%d">%s</text>\n'
        "</g>\n</svg>\n"
        % (width, height, esc(alt), esc(alt),
           lw, height, _LABEL_BG,
           lw, vw, height, color,
           _FONT,
           lw // 2, _ink_on(_LABEL_BG), lw - 10, esc(label),
           lw + vw // 2, _ink_on(color), vw - 10, esc(value)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("checkins", help="path to checkins.jsonl (SSOT)")
    ap.add_argument("--out", help="write badge SVG here (default: stdout)")
    ap.add_argument("--label", default="fleet", help="left segment text")
    ap.add_argument("--now", type=int, default=None,
                    help="epoch seconds for stale/state math (default: now)")
    ap.add_argument("--json", action="store_true",
                    help="print triage summary JSON instead of the SVG "
                         "(SVG still written when --out is given)")
    args = ap.parse_args(argv)
    try:
        triage = read_checkins(args.checkins, now=args.now)
    except OSError as exc:
        print("badge: cannot read %s: %s" % (args.checkins, exc.strerror or exc),
              file=sys.stderr)
        return 2
    svg = badge_svg(triage, label=args.label)
    if args.out:
        parent = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(parent, exist_ok=True)
        tmp = args.out + ".tmp%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(svg)
        os.replace(tmp, args.out)
    if args.json:
        print(json.dumps(triage.as_dict(), sort_keys=True))
    elif not args.out:
        sys.stdout.write(svg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
