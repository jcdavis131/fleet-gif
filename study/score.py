#!/usr/bin/env python3
"""Score human 3-second-test responses against the pre-registered bars.

Reads a responses CSV (study/responses-template.csv columns) plus the
ground_truth.json written by study/gen_stimuli.py, and reports per-measure
proportions with Wilson 95% intervals, the Q2 confusion matrix, first-trial
performance, and a verdict per docs/THREE-SECOND-TEST.md.

Honesty guards, by design:
  * Correctness is recomputed from ground truth; any q*_correct columns in
    the CSV are ignored (a hand-scored sheet cannot inflate itself).
  * Arms (naive / trained / color_vision) are never pooled. The claim is
    judged on the naive arm only.
  * Fewer than 24 naive participants => verdict INSUFFICIENT_N and no
    pass/fail claim, however good the numbers look.
  * Excluded rows (excluded=1) are counted and reported, never dropped
    silently. `unsure` on Q1 counts incorrect (protocol).
  * This script cannot manufacture a result: with no responses it errors.

Usage:
  python3 study/score.py responses.csv --ground-truth DIR/ground_truth.json
  python3 study/score.py responses.csv --ground-truth DIR/ground_truth.json --json
"""
import argparse, csv, json, math, sys
from collections import Counter, defaultdict

MIN_NAIVE = 24
BARS = {  # pre-registered in docs/THREE-SECOND-TEST.md; do not edit post-hoc
    "q1_detection": (0.90, ">="), "q1_false_alarm": (0.10, "<="),
    "q2_urgent": (0.80, ">="), "q2_failed_vs_blocked": (0.75, ">="),
    "q3_bucket": (0.70, ">="), "q4_state": (0.80, ">="),
    "scale_gap_q1q2": (0.10, "<="),
}
Q1_DETECT = {"one_needs_human", "mixed12", "mixed150", "flood100"}
Q1_FALSE_ALARM = {"all_clear", "stale_only"}


def wilson(k, n, z=1.959964):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def norm(v):
    return (v or "").strip().lower().replace(" ", "_").replace("-", "_")


def load_rows(path, truth):
    rows = []
    with open(path, newline="") as f:
        for i, r in enumerate(csv.DictReader(f), 2):
            scen = norm(r.get("scenario"))
            if scen not in truth:
                sys.exit(f"{path}:{i}: unknown scenario {scen!r} "
                         f"(known: {sorted(truth)})")
            gt = truth[scen]
            q3 = norm(r.get("q3_count_bucket")).replace("_", "-")
            rows.append({
                "participant_id": (r.get("participant_id") or "").strip(),
                "scenario": scen, "condition": norm(r.get("condition")),
                "arm": norm(r.get("arm")) or "naive",
                "trial": int(r["trial"]) if (r.get("trial") or "").strip()
                         .isdigit() else None,
                "excluded": norm(r.get("excluded")) in ("1", "yes", "true"),
                "confidence": r.get("confidence"),
                "q1": norm(r.get("q1_needs_human")),
                "q2": norm(r.get("q2_urgent")),
                "q3": q3, "q4": norm(r.get("q4_state")),
                "q1_ok": norm(r.get("q1_needs_human")) == gt["q1_needs_human"],
                "q2_ok": norm(r.get("q2_urgent")) == gt["q2_urgent"],
                "q3_ok": q3 == gt["q3_count_bucket"],
                "q4_ok": norm(r.get("q4_state")) == gt["q4_state"],
                "gt_q2": gt["q2_urgent"],
            })
    if not rows:
        sys.exit("no response rows: nothing to score, no claim to make")
    return rows


def measure(rows, scenarios, key):
    sel = [r for r in rows if scenarios is None or r["scenario"] in scenarios]
    k = sum(1 for r in sel if r[key])
    lo, hi = wilson(k, len(sel))
    return {"k": k, "n": len(sel),
            "p": (k / len(sel)) if sel else None,
            "wilson95": [round(lo, 4), round(hi, 4)]}


def score_arm(rows):
    m = {
        "q1_detection": measure(rows, Q1_DETECT, "q1_ok"),
        "q2_urgent": measure(rows, None, "q2_ok"),
        "q2_failed_vs_blocked": measure(rows, {"failed_blocked"}, "q2_ok"),
        "q3_bucket": measure(rows, None, "q3_ok"),
        "q4_state": measure(rows, None, "q4_ok"),
    }
    fa = [r for r in rows if r["scenario"] in Q1_FALSE_ALARM]
    k = sum(1 for r in fa if r["q1"] == "yes")
    lo, hi = wilson(k, len(fa))
    m["q1_false_alarm"] = {"k": k, "n": len(fa),
                           "p": (k / len(fa)) if fa else None,
                           "wilson95": [round(lo, 4), round(hi, 4)]}
    # Scale gap: Q1+Q2 accuracy, mixed150 vs mixed12 (points, absolute).
    def acc(scen):
        sel = [r for r in rows if r["scenario"] == scen]
        if not sel:
            return None
        return sum(r["q1_ok"] + r["q2_ok"] for r in sel) / (2 * len(sel))
    a12, a150 = acc("mixed12"), acc("mixed150")
    gap = abs(a150 - a12) if None not in (a12, a150) else None
    m["scale_gap_q1q2"] = {"k": None, "n": None, "p": gap,
                           "wilson95": None,
                           "mixed12_acc": a12, "mixed150_acc": a150}
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("responses")
    ap.add_argument("--ground-truth", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    truth = json.load(open(a.ground_truth))["scenarios"]
    rows = load_rows(a.responses, truth)
    excluded = [r for r in rows if r["excluded"]]
    live = [r for r in rows if not r["excluded"]]
    arms = {}
    for arm in sorted({r["arm"] for r in live}):
        sel = [r for r in live if r["arm"] == arm]
        arms[arm] = {"participants": len({r["participant_id"] for r in sel}),
                     "trials": len(sel), "measures": score_arm(sel)}
    naive = arms.get("naive", {"participants": 0, "measures": {}})
    bars = {}
    for name, (bar, op) in BARS.items():
        p = naive["measures"].get(name, {}).get("p")
        bars[name] = {"bar": bar, "op": op, "p": p,
                      "pass": None if p is None else
                      (p >= bar if op == ">=" else p <= bar)}
    if naive["participants"] < MIN_NAIVE:
        verdict = (f"INSUFFICIENT_N: {naive['participants']} naive "
                   f"participants < {MIN_NAIVE} pre-registered; "
                   "no human claim either way")
    elif any(v["pass"] is None for v in bars.values()):
        verdict = "INCOMPLETE: a pre-registered measure has no data"
    elif all(v["pass"] for v in bars.values()):
        verdict = ("PASS: all pre-registered bars met on the naive arm "
                   "(report intervals + threats, docs/THREE-SECOND-TEST.md)")
    else:
        failed = [k for k, v in bars.items() if not v["pass"]]
        verdict = (f"FAIL: bars missed {failed}; narrow the claim to what "
                   "passed, change the design, retest with fresh naive "
                   "participants; report this run")
    first = [r for r in live if r["arm"] == "naive" and r["trial"] == 1]
    confusion = Counter((r["gt_q2"], r["q2"]) for r in live
                        if r["arm"] == "naive")
    report = {"verdict": verdict, "arms": arms, "bars_naive": bars,
              "excluded_rows": len(excluded),
              "first_trial_naive": {
                  "n": len(first),
                  "q1_ok": sum(r["q1_ok"] for r in first),
                  "q2_ok": sum(r["q2_ok"] for r in first)},
              "q2_confusion_naive": {f"{g}->{x}": n for (g, x), n
                                     in sorted(confusion.items())}}
    if a.json:
        print(json.dumps(report, indent=2))
        return
    print(verdict)
    print(f"excluded rows: {len(excluded)} (logged, not scored)")
    for arm, d in arms.items():
        print(f"\narm={arm} participants={d['participants']} "
              f"trials={d['trials']}")
        for name, m in d["measures"].items():
            p = "n/a" if m["p"] is None else f"{m['p']:.3f}"
            ci = (f" Wilson95 [{m['wilson95'][0]:.3f},"
                  f"{m['wilson95'][1]:.3f}]") if m["wilson95"] else ""
            kn = f" ({m['k']}/{m['n']})" if m["n"] is not None else ""
            bar = bars.get(name) if arm == "naive" else None
            tag = "" if not bar else \
                f" bar {bar['op']}{bar['bar']} -> " + \
                ("PASS" if bar["pass"] else "FAIL" if bar["pass"] is False
                 else "NO DATA")
            print(f"  {name}: {p}{kn}{ci}{tag}")
    ft = report["first_trial_naive"]
    print(f"\nfirst-trial naive: n={ft['n']} q1_ok={ft['q1_ok']} "
          f"q2_ok={ft['q2_ok']} (purest naive measure)")
    print("Q2 confusion (truth->answer):",
          report["q2_confusion_naive"] or "{}")


if __name__ == "__main__":
    main()
