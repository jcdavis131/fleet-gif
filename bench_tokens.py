#!/usr/bin/env python3
"""Reproducible fleet message-form benchmark: bytes exact, tokens proxied.

Default corpus is SYNTHETIC and seeded: generated in-process from the
pinned templates below with random.Random(seed), so anyone running

    python3 bench_tokens.py            # seed 20261217, n=200
    python3 bench_tokens.py --json     # machine-readable, byte-stable

gets identical numbers. The corpus sha256 is printed so a rerun can
prove it benched the same corpus. `--corpus PATH` benches a real
JSONL check-in log instead (labelled as such; raw logs are never
shipped in this repo). `--seed N` / `--n N` vary the synthetic corpus.

Forms (same underlying check-in, increasing lossiness):
  JSONL          canonical checkin.sh record (agent/lane/status/note/ts/seq)
  English        "<lane> <status>: <note>"
  emoji+lane     display form (emoji is token-expensive; display-only)
  v1 micro       byte-minimal disk form, e.g. 0d:oa=87>oc
  v2 bare        lane code + status word only - LOSSY (drops metric/next);
                 never headline this number
  v2 realistic   lane code + status + metric + next lane, e.g. "oa done 87 oc"
                 - the honest wire claim (~5 tok under cl100k, see
                 docs/BENCHMARKS.md for the real-corpus measurement)

Registry isolation: the synthetic corpus ALWAYS uses the pinned
examples/micro-lanes.json registry, whatever FLEET_LANES says in the
environment (an ambient registry would silently change lanes/codes
and break reproducibility). --lanes PATH overrides explicitly and is
labelled in the output; --corpus mode uses --lanes, else FLEET_LANES,
else the pinned example registry.

Hashes: corpus_sha256 pins the row text (agent/lane/status/note/ts/
seq). bench_sha256 pins EVERYTHING the numbers depend on: rows
including the derived metric/next fields, the lane registry mapping,
and the exact encoded form strings. A rerun with a different
bench_sha256 is not the same benchmark, even if corpus_sha256
matches. registry_sha256 pins the registry alone.

EQUIVALENCE CAVEAT (read before quoting any ratio): the forms do NOT
carry the same information, so ratios are cost-per-message for
different payloads, not compression of one payload. JSONL carries
agent+lane+status+note+ts+seq. English carries lane+status+note.
emoji+lane carries status+lane only. v1 micro and v2 realistic carry
lane+status+metric+next (no agent, no note text, no ts/seq - those
live in the JSONL on disk, written once). v2 bare carries lane+status
only. The honest claim is therefore narrow: IF lane+status+metric+
next is the message agents need to exchange, it costs ~5 tok; it is
not "the same check-in, 8x smaller".

Tokens: tiktoken cl100k_base if installed (proxy BPE - other
tokenizers differ; ratios are the claim, not absolute counts), else a
chars/4 ESTIMATE, labelled in every output mode. Estimate-mode token
numbers must not be quoted as token measurements.
"""
import argparse, hashlib, json, os, random, re, statistics as st, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
PINNED_LANES = os.path.join(HERE, "examples", "micro-lanes.json")
micro = codec = None  # imported in main(), after the registry is chosen


def load_wire(lanes_path):
    """Point micro/codec at exactly this registry, then import them.

    micro.REG is read from FLEET_LANES at import time, so the env var
    must be set BEFORE import - and for the synthetic corpus it is set
    to the pinned example registry regardless of the ambient value.
    """
    global micro, codec
    os.environ["FLEET_LANES"] = lanes_path
    import micro as _micro, codec as _codec
    micro, codec = _micro, _codec
    return json.load(open(lanes_path))

try:
    import tiktoken
    _enc = tiktoken.get_encoding("cl100k_base")
    def tok(s):
        return len(_enc.encode(s))
    TOK = "cl100k_base BPE (proxy)"
    TOK_MODE = "cl100k_base"
except ImportError:
    def tok(s):
        return max(1, round(len(s) / 4))
    TOK = "chars/4 ESTIMATE (tiktoken absent - do not quote as tokens)"
    TOK_MODE = "chars/4-estimate"

DEFAULT_SEED = 20261217
DEFAULT_N = 200
BASE_TS = 1797523000

AGENTS = ["claude", "codex", "hermes", "muse", "worker-a", "worker-b"]
LANES = sorted(json.load(open(PINNED_LANES)))  # default; main() may re-pin via --lanes
STATUSES = (["working"] * 45 + ["done"] * 30 + ["blocked"] * 10
            + ["needs_human"] * 8 + ["failed"] * 7)
NOTES = {
    "working": ["reading index shard {m} of the crawl slice",
                "training student round {m} on labeled slice",
                "scanning {m} files for the registry pass",
                "rendering frames batch {m} for the board",
                "labeling slice at {m} pct, students running"],
    "done": ["{m} labels shipped, evidence in report",
             "agreement {m} pct verified on held-out slice",
             "{m} tests pass, clean tree, ready to merge",
             "report written, {m} rows, receipts attached",
             "merged clean across {m} files, CI green"],
    "blocked": ["paths truncated at {m}, need registry fix",
                "waiting on registry entry {m} to land",
                "quota exhausted, retry {m} after reset",
                "upstream 503 on attempt {m}, backing off"],
    "needs_human": ["license decision needed before publish",
                    "sign-in required, session expired again",
                    "publish approval needed for the release",
                    "budget call needed on the next run"],
    "failed": ["greedy dead end at {m}, reverting lane",
               "oom killed shard {m}, splitting the batch",
               "eval regressed {m} pts, kill line tripped",
               "timeout after {m} min, no partial output"],
}


def seeded_corpus(seed=DEFAULT_SEED, n=DEFAULT_N):
    """Deterministic synthetic check-ins: same seed+n, same rows, always."""
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        lane = rng.choice(LANES)
        status = rng.choice(STATUSES)
        metric = (rng.randint(2, 99) if rng.random() < 0.7 else rng.randint(100, 9900)) if status != "needs_human" else None
        note = rng.choice(NOTES[status]).format(m=metric)
        nxt = rng.choice([l for l in LANES if l != lane])
        rows.append({
            "agent": rng.choice(AGENTS), "lane": lane, "status": status,
            "note": note, "ts": BASE_TS + 60 * i, "seq": i + 1,
            "_metric": metric, "_next": nxt,
        })
    return rows


def load_corpus(path):
    """Real JSONL log. Metric/next recovered from note when present
    (first number / 'next:<lane>'); coverage reported, never padded."""
    rows = []
    for line in open(path):
        if not line.strip():
            continue
        r = json.loads(line)
        m = re.search(r"\d+", r.get("note", ""))
        nx = re.search(r"next:([A-Za-z0-9._/-]+)", r.get("note", ""))
        r["_metric"] = int(m.group()) if m else None
        r["_next"] = nx.group(1) if nx else None
        rows.append(r)
    return rows


def forms_for(r):
    raw = json.dumps({k: r[k] for k in ("agent", "lane", "status", "note", "ts", "seq")
                      if k in r})
    metric = "" if r.get("_metric") is None else str(r["_metric"])
    nxt = r.get("_next") or ""
    return {
        "JSONL": raw,
        "English": f"{r['lane']} {r['status']}: {r['note']}",
        "emoji+lane": micro.STATUS_EMOJI[micro.REV_STATUS[r["status"]]] + " " + r["lane"],
        "v1 micro": micro.encode(0, r["status"], r["lane"], metric, nxt),
        "v2 bare (lossy)": codec.checkin(r["lane"], micro.REV_STATUS[r["status"]]),
        "v2 realistic": codec.checkin(r["lane"], micro.REV_STATUS[r["status"]], metric, nxt),
    }


def bench(rows):
    forms = {}
    for r in rows:
        for name, s in forms_for(r).items():
            forms.setdefault(name, []).append(s)
    out = {}
    for name, items in forms.items():
        out[name] = {
            "bytes_per_msg": round(st.mean(len(x.encode()) for x in items), 1),
            "tok_per_msg": round(st.mean(tok(x) for x in items), 2),
            "median_tok": st.median(tok(x) for x in items),
        }
    base_tok = out["JSONL"]["tok_per_msg"]
    eng_tok = out["English"]["tok_per_msg"]
    for v in out.values():
        v["tok_vs_jsonl"] = round(base_tok / v["tok_per_msg"], 1)
        v["tok_vs_english"] = round(eng_tok / v["tok_per_msg"], 1)
    return out


FIELDS = {
    "JSONL": ["agent", "lane", "status", "note", "ts", "seq"],
    "English": ["lane", "status", "note"],
    "emoji+lane": ["status", "lane"],
    "v1 micro": ["lane", "status", "metric", "next"],
    "v2 bare (lossy)": ["lane", "status"],
    "v2 realistic": ["lane", "status", "metric", "next"],
}
EQUIVALENCE_CAVEAT = (
    "Forms carry different fields (see 'fields'): ratios are "
    "cost-per-message for different payloads, not compression of the "
    "same payload. v2 realistic drops agent/note/ts/seq (kept in the "
    "on-disk JSONL); v2 bare also drops metric+next.")

EXAMPLES = ["oa done 87 oc", "0d:oa=87>oc", "agreement done: agreement 87 pct verified",
            "w3 d2 b1", "? license", "of b paths"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reproducible fleet message-form benchmark")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--n", type=int, default=DEFAULT_N)
    ap.add_argument("--corpus", help="bench a real JSONL log instead of the seeded synthetic corpus")
    ap.add_argument("--lanes", help="lane registry JSON (default: pinned examples/micro-lanes.json "
                    "for the synthetic corpus, ignoring FLEET_LANES; for --corpus, "
                    "FLEET_LANES if set, else the pinned registry)")
    ap.add_argument("--json", action="store_true", help="machine-readable, byte-stable for a given seed/n")
    a = ap.parse_args(argv)

    global LANES
    if a.corpus:
        lanes_path = a.lanes or os.environ.get("FLEET_LANES") or PINNED_LANES
    else:
        # Isolation: ambient FLEET_LANES must not change the seeded bench.
        lanes_path = a.lanes or PINNED_LANES
    registry = load_wire(os.path.abspath(lanes_path))
    LANES = sorted(registry)
    if a.corpus:
        rows = load_corpus(a.corpus)
        kind, seed = f"real corpus {a.corpus}", None
    else:
        rows = seeded_corpus(a.seed, a.n)
        kind, seed = "synthetic seeded corpus", a.seed
    if not rows:
        print("empty corpus", file=sys.stderr)
        return 1
    corpus_bytes = "\n".join(
        json.dumps({k: r[k] for k in ("agent", "lane", "status", "note", "ts", "seq") if k in r},
                   sort_keys=True) for r in rows).encode()
    bench_pin = json.dumps({
        "registry": registry,
        "rows": [{**{k: r[k] for k in ("agent", "lane", "status", "note", "ts", "seq") if k in r},
                  "metric": r.get("_metric"), "next": r.get("_next")} for r in rows],
        "forms": [forms_for(r) for r in rows],
    }, sort_keys=True).encode()
    result = {
        "corpus": kind, "seed": seed, "n": len(rows),
        "corpus_sha256": hashlib.sha256(corpus_bytes).hexdigest(),
        "bench_sha256": hashlib.sha256(bench_pin).hexdigest(),
        "registry": (os.path.relpath(os.path.abspath(lanes_path), HERE)
                     if os.path.abspath(lanes_path).startswith(HERE + os.sep) else lanes_path),
        "registry_sha256": hashlib.sha256(
            json.dumps(registry, sort_keys=True).encode()).hexdigest(),
        "fields": FIELDS,
        "equivalence_caveat": EQUIVALENCE_CAVEAT,
        "tokenizer": TOK_MODE,
        "metric_coverage": round(sum(r.get("_metric") is not None for r in rows) / len(rows), 3),
        "next_coverage": round(sum(bool(r.get("_next")) for r in rows) / len(rows), 3),
        "forms": bench(rows),
        "examples": {s: {"tok": tok(s), "bytes": len(s.encode())} for s in EXAMPLES},
    }
    if a.json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    print(f"n={result['n']} check-ins; {kind}"
          + (f" seed={seed}" if seed is not None else "")
          + f"; sha256={result['corpus_sha256'][:16]}...; tokens={TOK}")
    print(f"metric coverage {result['metric_coverage']:.0%}, next-lane coverage {result['next_coverage']:.0%}"
          f"; registry={result['registry']} sha256={result['registry_sha256'][:16]}..."
          f"; bench_sha256={result['bench_sha256'][:16]}... (pins metric/next/registry/forms)")
    print("CAVEAT: " + EQUIVALENCE_CAVEAT)
    print(f"{'form':18} {'bytes/msg':>9} {'tok/msg':>8} {'vs JSONL':>9} {'vs English':>11}")
    for name, v in result["forms"].items():
        print(f"{name:18} {v['bytes_per_msg']:9.1f} {v['tok_per_msg']:8.2f} "
              f"{v['tok_vs_jsonl']:8.1f}x {v['tok_vs_english']:10.1f}x")
    print("\nv2 bare drops metric+next (lossy) - headline v2 realistic, not bare.")
    if TOK_MODE != "cl100k_base":
        print("Token column is a chars/4 estimate here; install tiktoken for "
              "cl100k proxy counts. Bytes are exact either way.")
    print("\nexamples (tok, bytes):")
    for s, v in result["examples"].items():
        print(f"  {v['tok']:3} tok {v['bytes']:3}B  {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
