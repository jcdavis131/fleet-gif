#!/usr/bin/env python3
"""Decision-queue vs dashboard vs chat baseline benchmark.

SIMULATED. Every number from the default mode is the output of the
explicit model below, run on seeded synthetic days. No human was
measured, no human claim is made, and a simulated PASS is not evidence
that any person is faster with any interface -- it only shows what the
stated assumptions imply, and where they break (sensitivity + kill
criteria). The one real-data mode is --dogfood, which reads a check-in
JSONL and prints COUNTS ONLY (no notes, no agent/lane names).

    python3 bench_decision.py                 # simulated, seed 20261220
    python3 bench_decision.py --json          # machine-readable, stable
    python3 bench_decision.py --dogfood       # real counts only
    python3 bench_decision.py --dogfood PATH  # counts from another log

Model (paired Monte Carlo): each simulated day draws one set of
decision arrivals (Poisson, uniform over the workday) and one
difficulty factor per decision; all three arms face the SAME arrivals
and difficulty, so arm differences come from interface parameters, not
sampling luck. The human checks each surface on a fixed interval
(final sweep at end of workday clears the queue), pays a per-check
overhead plus surface-specific scanning, then services pending
decisions FIFO. A decision can be missed at its first check (buried)
with arm-specific probability and waits one more interval.

Arms:
  chat            decisions buried among status messages in chat;
                  human skims every status message, reloads thread
                  context per decision.
  dashboard       human polls a fleet dashboard; scanning cost scales
                  with lane count per poll, decisions found in situ.
  decision_queue  fleet-gif style: only needs_human items surface, in
                  a pre-digested queue (options attached); no status
                  scanning, lowest per-check overhead.

Metrics per arm: human attention min/day, decisions per attention
hour, mean/p90 decision delay, cost-of-delay $/day (delay hours x
assumed $/hr of a blocked lane), conductor tokens/day. Token inputs
are anchored to docs/BENCHMARKS.md section 2 (English ~19 tok/msg,
v2 realistic wire ~5 tok/msg, cl100k proxy); session/decision token
figures are stated assumptions, not measurements.
"""
import argparse, json, math, os, random, statistics as st, sys
from dataclasses import dataclass, replace

DEFAULT_SEED = 20261220
DEFAULT_DAYS = 2000
SENSITIVITY_DAYS = 500
DEFAULT_DOGFOOD = os.path.expanduser("~/workspace/fleet-gif/checkins.jsonl")
KNOWN_STATUSES = ("working", "done", "blocked", "needs_human", "failed")


@dataclass(frozen=True)
class Params:
    """Every assumption, with the sensitivity range swept for it.

    Ranges are (low, high) in RANGES below. Defaults are guesses chosen
    to be arguable, not fitted to any human data -- there is none.
    """
    lanes: float = 36            # fleet size (BENCHMARKS human rows: 12/36/73)
    workday_hours: float = 10
    decisions_per_day: float = 12   # needs_human arrivals, Poisson mean
    status_per_day: float = 120     # non-decision status messages, Poisson mean
    delay_cost_per_hour: float = 25.0  # $/hr a lane sits blocked awaiting a call
    # chat arm
    chat_interval_min: float = 45
    chat_check_overhead_min: float = 1.0
    chat_scan_min_per_status: float = 0.12   # ~7 s skim per status message
    chat_service_min: float = 4.0            # find thread, reload, decide, reply
    chat_miss_prob: float = 0.25             # buried at first check
    chat_tokens_per_status: float = 19.1     # English, BENCHMARKS s2 cl100k
    chat_tokens_per_decision: float = 250    # thread context re-read (assumed)
    chat_tokens_per_check: float = 200       # conductor re-reads channel (assumed)
    # dashboard arm
    dash_interval_min: float = 60
    dash_check_overhead_min: float = 0.5
    dash_scan_min_per_lane: float = 0.04     # ~2.4 s per lane row per poll
    dash_service_min: float = 2.5
    dash_miss_prob: float = 0.05
    dash_tokens_per_status: float = 5.0      # wire check-in feeding the board
    dash_tokens_per_decision: float = 80
    dash_tokens_per_check: float = 300       # board summary into context (assumed)
    # decision-queue arm
    queue_interval_min: float = 30
    queue_check_overhead_min: float = 0.2    # glance at header/queue
    queue_service_min: float = 1.5           # pre-digested options, tap
    queue_miss_prob: float = 0.02
    queue_tokens_per_status: float = 5.0     # v2 realistic wire, BENCHMARKS s2
    queue_tokens_per_decision: float = 40
    queue_tokens_per_check: float = 60       # queue header only (assumed)

    def validate(self):
        for k, v in vars(self).items():
            if not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{k} must be a finite number, got {v!r}")
            if k.endswith("_miss_prob"):
                if not 0.0 <= v <= 1.0:
                    raise ValueError(f"{k} must be in [0,1], got {v}")
            elif v <= 0:
                raise ValueError(f"{k} must be > 0, got {v}")
        return self


# Sensitivity ranges: one-at-a-time low/high around the defaults.
RANGES = {
    "lanes": (12, 73),
    "decisions_per_day": (4, 30),
    "status_per_day": (40, 300),
    "delay_cost_per_hour": (5, 100),
    "chat_interval_min": (20, 90),
    "chat_miss_prob": (0.0, 0.5),
    "chat_service_min": (2.5, 6.0),
    "dash_interval_min": (30, 120),
    "dash_service_min": (1.5, 4.0),
    "queue_interval_min": (15, 120),
    "queue_service_min": (1.0, 3.0),   # 3.0 = worse than dashboard service
    "queue_miss_prob": (0.0, 0.15),
}

ARMS = ("chat", "dashboard", "decision_queue")
_PREFIX = {"chat": "chat", "dashboard": "dash", "decision_queue": "queue"}


def _poisson(rng, mean):
    # Knuth; means here are <= ~300, and days are bounded, so this is fine.
    if mean > 500:
        return max(0, round(rng.gauss(mean, math.sqrt(mean))))
    limit, k, p = math.exp(-mean), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _arm_day(p, arm, arrivals, difficulty, miss_uniform, n_status):
    """One arm's day. arrivals/difficulty/miss_uniform are shared (paired)."""
    pre = _PREFIX[arm]
    interval = getattr(p, f"{pre}_interval_min")
    workday_min = p.workday_hours * 60
    checks = []
    t = interval
    while t < workday_min:
        checks.append(t)
        t += interval
    checks.append(workday_min)  # final sweep clears the queue
    miss_prob = getattr(p, f"{pre}_miss_prob")
    service_mean = getattr(p, f"{pre}_service_min")
    pending = list(range(len(arrivals)))  # indices, FIFO by arrival
    delays, attention_service = [], 0.0
    for ci, check_t in enumerate(checks):
        clock = check_t
        still = []
        for idx in pending:
            if arrivals[idx] > check_t:
                still.append(idx)
                continue
            # Missed at its first eligible check -> waits one interval.
            # The final sweep never misses (end-of-day clear).
            first_eligible = ci == 0 or arrivals[idx] > checks[ci - 1]
            if (first_eligible and ci < len(checks) - 1
                    and miss_uniform[idx] < miss_prob):
                still.append(idx)
                continue
            svc = service_mean * difficulty[idx]
            clock += svc
            attention_service += svc
            delays.append(clock - arrivals[idx])
        pending = still
    assert not pending, "final sweep must clear every decision"
    overhead = len(checks) * getattr(p, f"{pre}_check_overhead_min")
    if arm == "chat":
        scan = n_status * p.chat_scan_min_per_status
    elif arm == "dashboard":
        scan = len(checks) * p.lanes * p.dash_scan_min_per_lane
    else:
        scan = 0.0  # queue surfaces only decisions; no status scanning
    tokens = (n_status * getattr(p, f"{pre}_tokens_per_status")
              + len(arrivals) * getattr(p, f"{pre}_tokens_per_decision")
              + len(checks) * getattr(p, f"{pre}_tokens_per_check"))
    return {
        "attention_min": overhead + scan + attention_service,
        "checks": len(checks),
        "delays_min": delays,
        "tokens": tokens,
    }


def simulate(p=None, seed=DEFAULT_SEED, days=DEFAULT_DAYS):
    """Paired simulation. Returns per-arm aggregate metrics (simulated)."""
    p = (p or Params()).validate()
    if days < 1:
        raise ValueError("days must be >= 1")
    rng = random.Random(seed)
    workday_min = p.workday_hours * 60
    agg = {a: {"attention": [], "tokens": [], "delays": [], "decisions": 0}
           for a in ARMS}
    for _ in range(days):
        n_dec = _poisson(rng, p.decisions_per_day)
        n_status = _poisson(rng, p.status_per_day)
        arrivals = sorted(rng.uniform(0, workday_min) for _ in range(n_dec))
        # Lognormal difficulty, median 1, sigma 0.5; shared across arms.
        difficulty = [math.exp(rng.gauss(0, 0.5)) for _ in range(n_dec)]
        miss_uniform = [rng.random() for _ in range(n_dec)]
        for arm in ARMS:
            r = _arm_day(p, arm, arrivals, difficulty, miss_uniform, n_status)
            agg[arm]["attention"].append(r["attention_min"])
            agg[arm]["tokens"].append(r["tokens"])
            agg[arm]["delays"].extend(r["delays_min"])
            agg[arm]["decisions"] += n_dec
    out = {}
    for arm in ARMS:
        att, tok, delays = (agg[arm]["attention"], agg[arm]["tokens"],
                            sorted(agg[arm]["delays"]))
        att_mean = st.fmean(att)
        delay_mean = st.fmean(delays) if delays else 0.0
        out[arm] = {
            "attention_min_per_day": round(att_mean, 2),
            "attention_ci95_halfwidth": round(
                1.96 * st.pstdev(att) / math.sqrt(days), 2),
            "decisions_per_attention_hour": round(
                agg[arm]["decisions"] / (sum(att) / 60), 2) if sum(att) else 0.0,
            "mean_delay_min": round(delay_mean, 2),
            "p90_delay_min": round(
                delays[min(len(delays) - 1, int(0.9 * len(delays)))], 2)
                if delays else 0.0,
            "cost_of_delay_usd_per_day": round(
                sum(delays) / 60 * p.delay_cost_per_hour / days, 2),
            "tokens_per_day": round(st.fmean(tok), 1),
        }
    return out


def sensitivity(p=None, seed=DEFAULT_SEED, days=SENSITIVITY_DAYS):
    """One-at-a-time low/high sweep; queue vs baselines per scenario."""
    p = (p or Params()).validate()
    rows = []
    for name, (lo, hi) in RANGES.items():
        for label, value in (("low", lo), ("high", hi)):
            res = simulate(replace(p, **{name: value}),
                           seed=seed, days=days)
            q, c, d = (res["decision_queue"], res["chat"], res["dashboard"])
            best_base = min(c["attention_min_per_day"],
                            d["attention_min_per_day"])
            rows.append({
                "param": name, "setting": label, "value": value,
                "queue_attention_min": q["attention_min_per_day"],
                "chat_attention_min": c["attention_min_per_day"],
                "dashboard_attention_min": d["attention_min_per_day"],
                "queue_saving_vs_best_baseline_pct": round(
                    100 * (1 - q["attention_min_per_day"] / best_base), 1),
                "queue_delay_minus_dashboard_min": round(
                    q["mean_delay_min"] - d["mean_delay_min"], 2),
                "queue_cost_of_delay_usd": q["cost_of_delay_usd_per_day"],
            })
    return rows


def kill_criteria(base, sens):
    """Simulated kill lines. A FAIL here kills the claim, not just the run.

    K5 is deliberately not evaluable from simulation: it is the real
    human test that still has to happen (docs/THREE-SECOND-TEST.md).
    """
    q, c, d = base["decision_queue"], base["chat"], base["dashboard"]
    best_base = min(c["attention_min_per_day"], d["attention_min_per_day"])
    saving = 100 * (1 - q["attention_min_per_day"] / best_base)
    fragile = [r for r in sens
               if r["queue_saving_vs_best_baseline_pct"] < 0]
    return [
        {"id": "K1", "rule": "queue attention saving vs best baseline >= 20% (base)",
         "observed": round(saving, 1), "unit": "%",
         "verdict": "PASS" if saving >= 20 else "FAIL"},
        {"id": "K2", "rule": "queue mean delay <= dashboard mean delay + 15 min (base)",
         "observed": round(q["mean_delay_min"] - d["mean_delay_min"], 2),
         "unit": "min",
         "verdict": "PASS" if q["mean_delay_min"] - d["mean_delay_min"] <= 15
                    else "FAIL"},
        {"id": "K3", "rule": "queue tokens/day < dashboard tokens/day (base)",
         "observed": round(q["tokens_per_day"] - d["tokens_per_day"], 1),
         "unit": "tokens/day (queue - dashboard)",
         "verdict": "PASS" if q["tokens_per_day"] < d["tokens_per_day"]
                    else "FAIL"},
        {"id": "K4", "rule": "queue loses on attention in <= 25% of sensitivity scenarios",
         "observed": f"{len(fragile)}/{len(sens)}", "unit": "scenarios",
         "verdict": "PASS" if len(fragile) <= 0.25 * len(sens) else "FAIL"},
        {"id": "K5", "rule": "real human comprehension/adoption test "
                             "(docs/THREE-SECOND-TEST.md) -- NOT simulated",
         "observed": "unmeasured", "unit": "-",
         "verdict": "UNMEASURED"},
    ]


def dogfood(path=DEFAULT_DOGFOOD):
    """REAL counts only from a check-in JSONL. No notes, no names."""
    counts = {s: 0 for s in KNOWN_STATUSES}
    counts["other"] = 0
    agents, lanes, stamps = set(), set(), []
    total = malformed = 0
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError
            except (ValueError, TypeError):
                malformed += 1
                continue
            total += 1
            status = row.get("status")
            counts[status if status in counts else "other"] += 1
            if row.get("agent"):
                agents.add(row["agent"])
            if row.get("lane"):
                lanes.add(row["lane"])
            if isinstance(row.get("ts"), (int, float)):
                stamps.append(row["ts"])
    span_hours = (max(stamps) - min(stamps)) / 3600 if len(stamps) > 1 else 0.0
    needs = counts["needs_human"]
    return {
        "mode": "dogfood_real_counts_only",
        "label": "REAL COUNTS ONLY - no notes/names read into output, "
                 "no human behaviour measured",
        "path": path,
        "total_checkins": total,
        "malformed_lines": malformed,
        "by_status": counts,
        "distinct_agents": len(agents),
        "distinct_lanes": len(lanes),
        "span_hours": round(span_hours, 2),
        "needs_human_share_pct": round(100 * needs / total, 2) if total else 0.0,
        "needs_human_per_day_over_span": round(
            needs / (span_hours / 24), 2) if span_hours else None,
        "checkins_per_day_over_span": round(
            total / (span_hours / 24), 2) if span_hours else None,
        "caveat": "span is first-to-last timestamp, not active workdays; "
                  "per-day rates are floor estimates, not decision rates",
    }


def report(seed=DEFAULT_SEED, days=DEFAULT_DAYS, params=None):
    p = (params or Params()).validate()
    base = simulate(p, seed=seed, days=days)
    sens = sensitivity(p, seed=seed)
    kills = kill_criteria(base, sens)
    return {
        "mode": "simulated",
        "label": "SIMULATED - seeded model output, no human measured, "
                 "no human claim",
        "seed": seed, "simulated_days": days,
        "assumptions": {k: getattr(p, k) for k in vars(p)},
        "sensitivity_ranges": {k: list(v) for k, v in RANGES.items()},
        "arms": base,
        "sensitivity": sens,
        "kill_criteria": kills,
        "simulated_verdict": ("FAIL" if any(k["verdict"] == "FAIL"
                                            for k in kills) else "PASS"),
        "verdict_scope": "simulated only; K5 human test remains unmeasured",
    }


def _print_text(rep):
    print(rep["label"])
    print(f"seed={rep['seed']} simulated_days={rep['simulated_days']} "
          f"(paired arrivals/difficulty across arms)")
    hdr = (f"{'arm':<15}{'attn min/d':>11}{'dec/attn-hr':>12}"
           f"{'delay mean':>11}{'delay p90':>10}{'delay $/d':>10}{'tok/d':>9}")
    print(hdr)
    for arm in ARMS:
        m = rep["arms"][arm]
        print(f"{arm:<15}{m['attention_min_per_day']:>11}"
              f"{m['decisions_per_attention_hour']:>12}"
              f"{m['mean_delay_min']:>11}{m['p90_delay_min']:>10}"
              f"{m['cost_of_delay_usd_per_day']:>10}{m['tokens_per_day']:>9}")
    print("\nsensitivity (one-at-a-time; saving = queue vs best baseline):")
    for r in rep["sensitivity"]:
        print(f"  {r['param']}={r['value']} ({r['setting']}): "
              f"queue {r['queue_attention_min']} min/d, "
              f"saving {r['queue_saving_vs_best_baseline_pct']}%, "
              f"delay vs dashboard {r['queue_delay_minus_dashboard_min']} min")
    print("\nkill criteria (simulated):")
    for k in rep["kill_criteria"]:
        print(f"  {k['id']} {k['verdict']:<10} {k['rule']} "
              f"[observed {k['observed']} {k['unit']}]")
    print(f"\nSIMULATED VERDICT: {rep['simulated_verdict']} "
          f"({rep['verdict_scope']})")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dogfood", nargs="?", const=DEFAULT_DOGFOOD,
                    metavar="PATH",
                    help="real counts only from check-in JSONL "
                         f"(default {DEFAULT_DOGFOOD})")
    a = ap.parse_args(argv)
    if a.dogfood:
        try:
            out = dogfood(a.dogfood)
        except OSError as e:
            print(f"dogfood: cannot read {a.dogfood}: {e.strerror}",
                  file=sys.stderr)
            return 2
        print(json.dumps(out, indent=2, sort_keys=True) if a.json else
              "\n".join([out["label"], f"path={out['path']}"] +
                        [f"{k}={v}" for k, v in out.items()
                         if k not in ("mode", "label", "path")]))
        return 0
    rep = report(seed=a.seed, days=a.days)
    if a.json:
        print(json.dumps(rep, indent=2, sort_keys=True))
    else:
        _print_text(rep)
    return 0 if rep["simulated_verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
