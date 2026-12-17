#!/usr/bin/env python3
"""Benchmark fleet message forms: bytes exact, tokens via tiktoken
cl100k_base if available (proxy tokenizer; Muse's differs, ratios
are the claim, not absolute counts), else chars/4 labelled estimate.
Corpus: checkins.jsonl + archive-*.jsonl if present, else examples/."""
import json, os, statistics as st, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import micro, codec

try:
    import tiktoken
    enc = tiktoken.get_encoding("cl100k_base")
    tok = lambda s: len(enc.encode(s))
    TOK = "cl100k_base BPE (proxy)"
except ImportError:
    tok = lambda s: max(1, round(len(s) / 4))
    TOK = "chars/4 ESTIMATE (tiktoken absent)"

HERE = os.path.dirname(os.path.abspath(__file__))
import glob
rows = []
files = [os.path.join(HERE, "checkins.jsonl")] + sorted(glob.glob(os.path.join(HERE, "archive-*.jsonl")))
files = [f for f in files if os.path.exists(f)] or [os.path.join(HERE, "examples", "checkins.jsonl")]
for f in files:
    rows += [(l.strip(), json.loads(l)) for l in open(f) if l.strip()]

forms = {"JSONL": [], "English": [], "v1 micro": [], "v2 wire": [],
         "emoji": []}
for raw, r in rows:
    forms["JSONL"].append(raw)
    forms["English"].append(f"{r['lane']} {r['status']}: {r['note']}")
    forms["v1 micro"].append(micro.encode(0, r["status"], r["lane"]))
    forms["v2 wire"].append(codec.checkin(r["lane"], r["status"]))
    forms["emoji"].append(micro.STATUS_EMOJI[
        micro.REV_STATUS[r["status"]]] + " " + r["lane"])

print(f"n={len(rows)} check-ins; tokens={TOK}")
print(f"{'form':10} {'bytes/msg':>9} {'tok/msg':>8} {'tok vs JSONL':>12}")
base = st.mean(tok(x) for x in forms["JSONL"])
for name, items in forms.items():
    b = st.mean(len(x.encode()) for x in items)
    t = st.mean(tok(x) for x in items)
    print(f"{name:10} {b:9.1f} {t:8.1f} {base/t:11.1f}x")

print("\nexamples (tok):")
for s in ["0d:oa=87%>oc", "oa done 87 oc", "✅ done", "done",
          "▶️ working", "working", "1:3w2d1b", "w3 d2 b1",
          "^4?:oa!license", "? license",
          "task agreement goal agreement metric 85 kill 85",
          codec.task("agreement", "agreement", "85", "85", "spec")]:
    print(f"  {tok(s):3} tok {len(s.encode()):3}B  {s}")
