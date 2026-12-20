#!/usr/bin/env python3
"""fleet-gif decision engine v1 (docs/DECISIONS.md). Pure stdlib.

Decisions, not status: ranked human queue with cost-of-delay explain,
critical-path DAG, predictive-stall HEURISTIC, budget burn, exception-only
digest (silent when none), safe allowlisted auto-unblock (dry-run default,
--apply appends a reversible receipt; this module never executes the action
itself, never runs a shell, never sends/spends), done->next auto-assign,
approve/reject/redirect, labelled what-if estimates, hash-chain audit.

Back-compat: every field beyond the v1 check-in / decision schemas is
optional. Old rows without rank/cost/budget/depends_on/hash still work;
unknown fields are ignored, unknown class/event fail toward the human
(gate). Silence is never consent: expired proposals leave the queue and
are never auto-approved. Estimates are labelled estimates, never dressed
as measurements; absent budget/cost data reports unknown, not zero.
"""
import argparse, hashlib, json, math, os, re, sys, time
try:
    import fcntl
except ImportError:  # Windows: msvcrt byte lock, flock shape (see command.py)
    import msvcrt as _msvcrt

    class _FcntlShim:
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

        @staticmethod
        def flock(fd, op):
            raw = fd.fileno() if hasattr(fd, "fileno") else fd
            os.lseek(raw, 0, os.SEEK_SET)
            if op & _FcntlShim.LOCK_UN:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                return
            while True:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_NBLCK, 1)
                    return
                except OSError as exc:
                    if op & _FcntlShim.LOCK_NB:
                        raise BlockingIOError("lock held") from exc
                    time.sleep(0.02)

    fcntl = _FcntlShim()

GENESIS = "0" * 64
PENDING_EVENTS = ("proposed",)
TERMINAL_EVENTS = ("decided", "executed", "verified", "expired",
                   "rejected", "superseded", "auto_unblocked")
# Safe auto-unblock allowlist (DECISIONS.md): name -> undo instruction.
# Exact-match only; a novel variant is a new human decision.
AUTO_ALLOWLIST = {
    "retry-idempotent-read": "no state changed; nothing to undo",
    "requeue-failed-job": "cancel the requeued job by its idempotency key",
    "clear-stale-lock": "recreate the lock file if the owner returns",
    "delete-own-temp": "temp/scratch only; regenerate from source inputs",
    "restart-own-worker": "stop the restarted worker; prior state in log",
}
# Never allowlisted, whatever the score (DECISIONS.md gate list).
GATE_WORDS = ("merge", "deploy", "release", "publish", "send", "share",
              "payment", "spend", "credential", "password", "licence",
              "license", "prod", "delete user", "export")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")


class DecisionError(Exception):
    def __init__(self, msg, code=2):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------- io / rows
def _loads_strict(line):
    def hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {k!r}")
            obj[k] = v
        return obj
    return json.loads(line, object_pairs_hook=hook)


def read_rows(path):
    """JSONL rows; missing file -> []. Malformed/non-object -> fail loud."""
    if path is None or not os.path.exists(path):
        return []
    if os.path.islink(path):
        raise DecisionError(f"refusing symlink: {path}", 4)
    rows = []
    with open(path, encoding="utf-8", errors="strict") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                r = _loads_strict(line)
            except Exception as e:
                raise DecisionError(f"corrupt line {n} in {path}: {e}", 4)
            if not isinstance(r, dict):
                raise DecisionError(f"corrupt line {n} in {path}: not an object", 4)
            rows.append(r)
    return rows


def canonical(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def row_hash(row):
    """Hash of a row excluding its own `hash` field."""
    return hashlib.sha256(
        canonical({k: v for k, v in row.items() if k != "hash"})
        .encode("utf-8")).hexdigest()


def scope_hash(scope):
    return hashlib.sha256(str(scope).encode("utf-8")).hexdigest()


def _fsync_dir(path):
    try:
        dfd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def append_row(path, row):
    """Append one hash-chained row under lock; returns the stored row.

    prev_hash anchors to the previous row's hash, or to the canonical
    hash of a legacy unhashed previous row, or GENESIS for an empty log.
    """
    lock_path = path + ".lock"
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = read_rows(path)
            prev = GENESIS
            if rows:
                prev = rows[-1].get("hash") or row_hash(rows[-1])
            stored = dict(row)
            stored["prev_hash"] = prev
            stored["hash"] = row_hash(stored)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(canonical(stored) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            _fsync_dir(path)
            return stored
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def verify_chain(rows):
    """Hash-chain audit. Legacy unhashed prefix = unverified (back-compat);
    once hashing starts, a gap/tamper/reorder fails at the first bad line.
    Tamper evidence only -- a JSONL file cannot prove who acted."""
    unverified, checked, started = 0, 0, False
    for i, r in enumerate(rows):
        if "hash" not in r and "prev_hash" not in r:
            if started:
                return {"ok": False, "checked": checked,
                        "unverified_legacy": unverified, "bad_line": i + 1,
                        "reason": "unhashed row after hash chain started"}
            unverified += 1
            continue
        started = True
        prev = GENESIS if i == 0 else (rows[i - 1].get("hash")
                                       or row_hash(rows[i - 1]))
        if r.get("prev_hash") != prev:
            return {"ok": False, "checked": checked,
                    "unverified_legacy": unverified, "bad_line": i + 1,
                    "reason": "prev_hash mismatch (tamper/reorder/gap)"}
        if r.get("hash") != row_hash(r):
            return {"ok": False, "checked": checked,
                    "unverified_legacy": unverified, "bad_line": i + 1,
                    "reason": "hash mismatch (row edited after append)"}
        checked += 1
    return {"ok": True, "checked": checked, "unverified_legacy": unverified,
            "bad_line": None,
            "reason": "chain intact" if checked else "no hashed rows yet"}


# ---------------------------------------------------------------- helpers
def _num(row, *fields):
    for f in fields:
        v = row.get(f) if isinstance(row, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and math.isfinite(v):
            return float(v)
    return None


def _clamp01(v):
    return max(0.0, min(1.0, v))


def _ts(row, default=0):
    v = _num(row, "ts")
    return int(v) if v is not None else default


def lane_key(row):
    return f"{row.get('agent', '?')}/{row.get('lane', '?')}"


def latest_lanes(checkins):
    """Latest row per agent/lane (seq wins, else ts, else file order)."""
    best = {}
    for i, r in enumerate(checkins):
        if not r.get("agent") or not r.get("lane"):
            continue
        rank = (_num(r, "seq") or 0, _ts(r), i)
        k = lane_key(r)
        if k not in best or rank >= best[k][0]:
            best[k] = (rank, r)
    return {k: v[1] for k, v in best.items()}


def decision_state(events):
    """id -> {proposal, latest, events} in first-seen order."""
    state = {}
    for r in events:
        did = r.get("id")
        if not isinstance(did, str) or not did:
            continue
        st = state.setdefault(did, {"proposal": None, "latest": None,
                                    "events": []})
        st["events"].append(r)
        st["latest"] = r
        if r.get("event") == "proposed":
            st["proposal"] = r
    return state


def _deps(row, lanes):
    """depends_on entries: 'lane' (same agent) or 'agent/lane'."""
    out = []
    raw = row.get("depends_on") or row.get("deps") or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return out
    for d in raw:
        if not isinstance(d, str) or not d:
            continue
        out.append(d if "/" in d else f"{row.get('agent', '?')}/{d}")
    return out


def downstream_counts(lanes):
    """Transitive dependents per lane key (cycle-safe)."""
    children = {k: set() for k in lanes}
    for k, r in lanes.items():
        for d in _deps(r, lanes):
            children.setdefault(d, set()).add(k)
    counts = {}
    for k in children:
        seen, stack = set(), list(children[k])
        while stack:
            x = stack.pop()
            if x in seen or x == k:
                continue
            seen.add(x)
            stack.extend(children.get(x, ()))
        counts[k] = len(seen)
    return counts


def cost_of_delay(row, downstream=0):
    """(usd_per_hour, source). Explicit field wins; else a labelled
    estimate from blocked downstream lanes; else unknown -> 0/unknown."""
    v = _num(row, "cost_of_delay_per_hour", "cod_per_hour",
             "delay_cost_per_hour", "cost_of_delay")
    if v is None and isinstance(row.get("rank"), dict):
        v = _num(row["rank"], "cost_of_delay_per_hour", "cod_per_hour")
    if v is not None:
        return max(0.0, v), "explicit"
    if downstream:
        return 10.0 * downstream, "estimated: $10/h per downstream lane"
    return 0.0, "unknown (no cost field, no downstream lanes)"


# ---------------------------------------------------------------- queue
def _rank_inputs(p, now, lanes, down):
    rank = p.get("rank") if isinstance(p.get("rank"), dict) else {}
    blocked = sum(1 for r in lanes.values()
                  if r.get("status") in ("blocked", "needs_human", "failed"))
    key = p.get("lane_key") or (
        f"{p['agent']}/{p['lane']}" if p.get("agent") and p.get("lane")
        else None)
    unblocks = _num(p, "unblocks") or (down.get(key, 0) if key else 0)
    blast = _num(rank, "blast")
    if blast is None:
        blast = _clamp01(unblocks / blocked) if blocked else 0.0
    urgency = _num(rank, "urgency")
    if urgency is None:
        deadline = _num(p, "deadline_ts", "expires_ts")
        urgency = 0.0
        if deadline and deadline > _ts(p):
            urgency = _clamp01(1 - (deadline - now) / (deadline - _ts(p)))
    age = _num(rank, "age")
    if age is None:
        age = _clamp01(max(0, now - _ts(p, now)) / 86400)
    value = _num(rank, "value")
    if value is None:
        value = _clamp01(_num(p, "value") or 0.0)
    return {k: round(_clamp01(v), 4) for k, v in
            dict(blast=blast, urgency=urgency, age=age, value=value).items()}


def queue(events, checkins=(), now=None, limit=None):
    """Ranked pending human decisions with cost-of-delay explain.

    Hard filters first: decided/terminal, expired (silence != consent),
    class=auto (never enters the human queue). Unknown class/event fail
    toward the human. needs_human lanes with no proposal are surfaced as
    gate items so nothing waits invisibly (back-compat migration path).
    Score = DECISIONS.md rank score + capped cost-of-delay bonus.
    """
    now = int(time.time()) if now is None else int(now)
    lanes = latest_lanes(checkins)
    down = downstream_counts(lanes)
    state = decision_state(events)
    items, covered = [], set()
    for did, st in state.items():
        p, latest = st["proposal"], st["latest"]
        if p is None:
            continue
        if p.get("agent") and p.get("lane"):
            covered.add(f"{p['agent']}/{p['lane']}")
        ev = latest.get("event")
        if ev in TERMINAL_EVENTS:
            continue
        cls = p.get("class") if p.get("class") in ("gate", "choice", "auto") \
            else "gate"  # unknown class -> gate
        if cls == "auto":
            continue
        expires = _num(p, "expires_ts")
        if expires is not None and now >= expires:
            continue  # expired: re-propose, never decide stale
        items.append(_queue_item(did, p, cls, now, lanes, down,
                                 unknown_event=ev not in PENDING_EVENTS))
    for k, r in lanes.items():
        if r.get("status") == "needs_human" and k not in covered:
            p = {"question": r.get("note") or f"{k} needs a human",
                 "scope": f"check-in ask from {k}; no proposal recorded",
                 "evidence": [f"checkin:{k}"], "ts": _ts(r, now),
                 "agent": r.get("agent"), "lane": r.get("lane"),
                 "options": [{"key": "done", "label": "Handled",
                              "consequence": "lane may proceed",
                              "default": True},
                             {"key": "hold", "label": "Hold",
                              "consequence": "lane stays waiting"}]}
            for f in ("cost_of_delay_per_hour", "deadline_ts", "value",
                      "expires_ts"):
                if f in r:
                    p[f] = r[f]
            items.append(_queue_item(f"checkin:{k}", p, "gate", now,
                                     lanes, down, synthesized=True))
    items.sort(key=lambda x: (-x["score"], x["expires_ts"] or 2**62,
                              x["ts"], x["id"]))
    for i, it in enumerate(items, 1):
        it["rank_position"] = i
    return items[:limit] if limit else items


def _queue_item(did, p, cls, now, lanes, down, synthesized=False,
                unknown_event=False):
    inputs = _rank_inputs(p, now, lanes, down)
    base = 100 * (0.35 * inputs["blast"] + 0.25 * inputs["urgency"]
                  + 0.20 * inputs["age"] + 0.20 * inputs["value"])
    key = f"{p['agent']}/{p['lane']}" if p.get("agent") and p.get("lane") \
        else None
    cod, cod_src = cost_of_delay(p, down.get(key, 0) if key else 0)
    bonus = 25 * cod / (cod + 50) if cod else 0.0
    wait_h = max(0.0, (now - _ts(p, now)) / 3600)
    explain = (f"score {base + bonus:.1f} = rank {base:.1f} "
               f"(blast {inputs['blast']:.2f} urgency {inputs['urgency']:.2f} "
               f"age {inputs['age']:.2f} value {inputs['value']:.2f}) "
               f"+ cost-of-delay bonus {bonus:.1f}; "
               f"delay costs ${cod:,.2f}/h ({cod_src}); "
               f"waiting {wait_h:.1f}h ~= ${cod * wait_h:,.2f} so far"
               + ("; synthesized from needs_human check-in" if synthesized
                  else "")
               + ("; UNKNOWN event treated as gate" if unknown_event else ""))
    return {"id": did, "class": cls, "question": p.get("question", ""),
            "options": p.get("options") or [], "scope": p.get("scope", ""),
            "evidence": p.get("evidence") or [],
            "expires_ts": int(_num(p, "expires_ts"))
            if _num(p, "expires_ts") else None,
            "ts": _ts(p, now), "score": round(base + bonus, 2),
            "rank": inputs, "cost_of_delay_per_hour": cod,
            "cost_of_delay_source": cod_src,
            "waiting_hours": round(wait_h, 3),
            "delay_cost_so_far": round(cod * wait_h, 2),
            "explain": explain, "synthesized": synthesized}


# ---------------------------------------------------------------- DAG
def critical_path(checkins):
    """Longest dependency chain by eta/duration (unknown duration = 0 and
    flagged, never invented). Cycle -> reported, never looped on."""
    lanes = latest_lanes(checkins)
    nodes = dict(lanes)
    for k, r in lanes.items():
        for d in _deps(r, lanes):
            nodes.setdefault(d, {"agent": d.split("/")[0],
                                 "lane": d.split("/", 1)[1],
                                 "status": "unknown"})
    dur, known = {}, {}
    for k, r in nodes.items():
        v = _num(r, "eta_seconds", "duration_seconds", "estimate_seconds")
        dur[k], known[k] = (v or 0.0), v is not None
    memo, visiting, cycle = {}, [], []

    def solve(k):
        if k in memo:
            return memo[k]
        if k in visiting:
            cycle.extend(visiting[visiting.index(k):] + [k])
            return (0.0, [])
        visiting.append(k)
        best = (0.0, [])
        for d in _deps(nodes[k], lanes):
            cand = solve(d)
            if cand[0] > best[0]:
                best = cand
        visiting.pop()
        memo[k] = (best[0] + dur[k], best[1] + [k])
        return memo[k]

    results = [solve(k) for k in sorted(nodes)]
    if cycle:
        return {"cycle": cycle, "path": [], "total_seconds": None,
                "durations_known": False,
                "label": "CYCLE: no critical path until the loop is broken"}
    total, path = max(results, default=(0.0, []))
    return {"cycle": None, "path": path, "total_seconds": total,
            "durations_known": all(known[k] for k in path) if path else False,
            "statuses": {k: nodes[k].get("status", "unknown") for k in path},
            "label": "sum of stated eta/duration; unknown durations count 0"}


# ---------------------------------------------------------------- stall
def stall_risk(checkins, now=None):
    """Predictive stall HEURISTIC for working lanes: silence vs the lane's
    own check-in cadence and stated eta. Labelled heuristic, not a
    measurement; a quiet lane may simply be thinking."""
    now = int(time.time()) if now is None else int(now)
    lanes = latest_lanes(checkins)
    history = {}
    for r in checkins:
        if r.get("agent") and r.get("lane") and _ts(r):
            history.setdefault(lane_key(r), []).append(_ts(r))
    out = []
    for k, r in sorted(lanes.items()):
        if r.get("status") != "working":
            continue
        age = max(0, now - _ts(r, now))
        ts = sorted(history.get(k, []))
        gaps = [b - a for a, b in zip(ts, ts[1:]) if b > a]
        cadence = sorted(gaps)[len(gaps) // 2] if gaps else None
        eta = _num(r, "eta_seconds", "duration_seconds")
        score, reasons = 0.0, []
        if age > 3600:
            score += 0.5; reasons.append(f"silent {age // 60}m (>60m)")
        elif age > 900:
            score += 0.3; reasons.append(f"silent {age // 60}m (>15m stale)")
        if cadence and age > 3 * cadence:
            score += 0.3
            reasons.append(f"silence {age / cadence:.1f}x median cadence")
        if eta and age > eta:
            score += 0.2; reasons.append("past stated eta")
        out.append({"lane": k, "age_seconds": age,
                    "risk": round(min(1.0, score), 2),
                    "level": "high" if score >= 0.6 else
                             "watch" if score >= 0.3 else "low",
                    "reasons": reasons,
                    "label": "HEURISTIC (not a measurement)"})
    return sorted(out, key=lambda x: (-x["risk"], x["lane"]))


# ---------------------------------------------------------------- budget
def budget(checkins, now=None):
    """Token/$/time burn from optional cumulative per-lane fields (latest
    row per lane, so history never double-counts). Absent data -> unknown
    (None), never zero dressed as fact."""
    now = int(time.time()) if now is None else int(now)
    lanes = latest_lanes(checkins)
    dims = {"tokens": (("spent_tokens", "tokens_used", "tokens"),
                       ("budget_tokens",)),
             "usd": (("spent_usd", "cost_usd", "usd_spent"), ("budget_usd",)),
             "seconds": (("elapsed_seconds", "spent_seconds", "time_seconds"),
                         ("budget_seconds",))}
    first = min((_ts(r) for r in checkins if _ts(r)), default=None)
    window_h = max((now - first) / 3600, 1 / 60) if first else None
    out = {}
    for dim, (spent_f, budget_f) in dims.items():
        spent = [v for r in lanes.values()
                 if (v := _num(r, *spent_f)) is not None]
        caps = [v for r in lanes.values()
                if (v := _num(r, *budget_f)) is not None]
        s = sum(spent) if spent else None
        cap = sum(caps) if caps else None
        # nested budget:{tokens,usd,seconds} / spent:{...} also accepted
        for r in lanes.values():
            for nest, acc in (("spent", "s"), ("budget", "cap")):
                if isinstance(r.get(nest), dict):
                    v = _num(r[nest], dim)
                    if v is not None:
                        if acc == "s":
                            s = (s or 0) + v
                        else:
                            cap = (cap or 0) + v
        burn = s / window_h if s is not None and window_h else None
        out[dim] = {
            "spent": s, "budget": cap,
            "remaining": (cap - s) if s is not None and cap is not None
                         else None,
            "pct_used": round(100 * s / cap, 1)
                        if s is not None and cap else None,
            "burn_per_hour": round(burn, 4) if burn is not None else None,
            "hours_to_exhaust": round((cap - s) / burn, 2)
                if burn and cap is not None and s is not None and cap > s
                else (0.0 if cap is not None and s is not None and s >= cap
                      else None),
            "status": "unknown" if s is None or cap is None else
                      "over" if s >= cap else
                      "warn" if s >= 0.8 * cap else "ok",
            "lanes_reporting": len(spent)}
    out["window_hours"] = round(window_h, 3) if window_h else None
    out["label"] = "cumulative latest-per-lane; absent fields = unknown"
    return out


# ---------------------------------------------------------------- digest
def digest(events, checkins=(), now=None, limit=5):
    """Exception-only digest. No exceptions -> '' (silence). Progress,
    completions and auto-unblocks never interrupt."""
    now = int(time.time()) if now is None else int(now)
    lanes = latest_lanes(checkins)
    lines = []
    for it in queue(events, checkins, now)[:limit]:
        lines.append(f"DECIDE [{it['class']}] {it['id']}: {it['question']} "
                     f"(${it['cost_of_delay_per_hour']:,.2f}/h delay)")
    extra = len(queue(events, checkins, now)) - limit
    if extra > 0:
        lines.append(f"+{extra} more decisions")
    for k, r in sorted(lanes.items()):
        if r.get("status") in ("failed", "blocked"):
            lines.append(f"{r['status'].upper()} {k}: {r.get('note', '')}")
    cp = critical_path(checkins)
    if cp["cycle"]:
        lines.append("CYCLE " + " -> ".join(cp["cycle"]))
    for s in stall_risk(checkins, now):
        if s["level"] == "high":
            lines.append(f"STALL? {s['lane']} risk {s['risk']} "
                         f"({'; '.join(s['reasons'])}) [{s['label']}]")
    b = budget(checkins, now)
    for dim in ("tokens", "usd", "seconds"):
        if b[dim]["status"] in ("over", "warn"):
            lines.append(f"BUDGET {dim} {b[dim]['status']}: "
                         f"{b[dim]['spent']}/{b[dim]['budget']} "
                         f"({b[dim]['pct_used']}%)")
    return "\n".join(lines)


# ---------------------------------------------------------------- what-if
def what_if(events, checkins, did, choice=None, wait_hours=24, now=None):
    """Labelled read-only estimate. Runs on the log snapshot, executes
    nothing, expires with the proposal."""
    now = int(time.time()) if now is None else int(now)
    items = {i["id"]: i for i in queue(events, checkins, now)}
    it = items.get(did)
    if it is None:
        raise DecisionError(f"no pending decision {did!r}", 4)
    opt = next((o for o in it["options"] if o.get("key") == choice), None) \
        if choice else next((o for o in it["options"] if o.get("default")),
                            None)
    if choice and opt is None:
        raise DecisionError(f"unknown option {choice!r} for {did}", 2)
    cod = it["cost_of_delay_per_hour"]
    return {"id": did, "label": "ESTIMATE (not a measurement)",
            "choice": opt.get("key") if opt else None,
            "consequence": opt.get("consequence") if opt else None,
            "horizon_hours": wait_hours,
            "inputs": {"cost_of_delay_per_hour": cod,
                       "source": it["cost_of_delay_source"],
                       "rank": it["rank"]},
            "delay_cost_if_wait": round(cod * wait_hours, 2),
            "expires_ts": it["expires_ts"],
            "note": "read-only; cannot execute, reserve, send, or spend"}


# ---------------------------------------------------------------- auto-unblock
def auto_unblock_check(p, now):
    """(ok, reasons) -- every allowlist condition, fail toward human."""
    reasons = []
    action = p.get("action") or p.get("auto_action")
    if p.get("class") != "auto":
        reasons.append(f"class {p.get('class')!r} is not auto")
    if action not in AUTO_ALLOWLIST:
        reasons.append(f"action {action!r} not on allowlist "
                       f"{sorted(AUTO_ALLOWLIST)}")
    if p.get("reversible") is False:
        reasons.append("declared irreversible")
    if p.get("outward") is True:
        reasons.append("declared outward effect")
    if p.get("idempotent") is False:
        reasons.append("declared non-idempotent")
    text = f"{p.get('question', '')} {p.get('scope', '')}".lower()
    hit = [w for w in GATE_WORDS if w in text]
    # allowlisted delete-own-temp may say "temp"; gate words still refuse
    if hit:
        reasons.append(f"gate words in scope: {hit}")
    expires = _num(p, "expires_ts")
    if expires is not None and now >= expires:
        reasons.append("expired")
    attempt = int(_num(p, "attempt") or 1)
    max_attempts = int(_num(p, "max_attempts") or 3)
    if attempt > max_attempts:
        reasons.append(f"attempt {attempt} > max {max_attempts}")
    return (not reasons), reasons


def auto_unblock(path, now=None, apply=False):
    """Dry-run by default. --apply appends an auto_unblocked receipt
    (hash-chained, idempotent: already-unblocked ids are skipped) naming
    the policy and the undo. Recording the receipt is all this module
    does -- the fleet executes the allowlisted action itself."""
    now = int(time.time()) if now is None else int(now)
    events = read_rows(path)
    receipts = []
    for did, st in decision_state(events).items():
        p, latest = st["proposal"], st["latest"]
        if p is None or latest.get("event") in TERMINAL_EVENTS:
            continue
        if p.get("class") != "auto" and not (p.get("action")
                                             or p.get("auto_action")):
            continue
        ok, reasons = auto_unblock_check(p, now)
        action = p.get("action") or p.get("auto_action")
        receipt = {"id": did, "action": action, "ok": ok,
                   "reasons": reasons,
                   "undo": AUTO_ALLOWLIST.get(action),
                   "mode": "apply" if apply else "dry-run",
                   "receipt_id": f"{did}:{action}:"
                                 f"{int(_num(p, 'attempt') or 1)}"}
        if ok and apply:
            stored = append_row(path, {
                "v": 1, "id": did, "event": "auto_unblocked", "ts": now,
                "actor": f"policy:{action}", "action": action,
                "receipt_id": receipt["receipt_id"],
                "undo": AUTO_ALLOWLIST[action],
                "note": "allowlisted auto-unblock receipt; reversible"})
            receipt["hash"] = stored["hash"]
        receipts.append(receipt)
    return receipts


def undo_auto_unblock(path, did, actor="human", now=None):
    """Reverse an auto-unblock receipt by appending a superseding event
    (history is never edited)."""
    now = int(time.time()) if now is None else int(now)
    st = decision_state(read_rows(path)).get(did)
    if not st or st["latest"].get("event") != "auto_unblocked":
        raise DecisionError(f"{did!r} has no live auto-unblock to undo", 4)
    return append_row(path, {
        "v": 1, "id": did, "event": "superseded", "ts": now, "actor": actor,
        "note": f"undo of {st['latest'].get('receipt_id', did)}: "
                f"{st['latest'].get('undo', 'see receipt')}"})


# ---------------------------------------------------------------- act
def act(path, did, action, choice=None, actor="human", now=None,
        redirect_to=None, question=None, scope=None):
    """approve | reject | redirect a pending decision. Approve records
    the choice + scope_hash of exactly what was approved (a tap covers
    exactly its scope); redirect supersedes and re-proposes."""
    now = int(time.time()) if now is None else int(now)
    if action not in ("approve", "reject", "redirect"):
        raise DecisionError(f"bad action {action!r}", 2)
    st = decision_state(read_rows(path)).get(did)
    if not st or st["proposal"] is None:
        raise DecisionError(f"unknown decision {did!r}", 4)
    p, latest = st["proposal"], st["latest"]
    if latest.get("event") in TERMINAL_EVENTS:
        raise DecisionError(f"{did!r} already {latest.get('event')}", 4)
    expires = _num(p, "expires_ts")
    if expires is not None and now >= expires:
        raise DecisionError(f"{did!r} expired; re-propose, do not decide", 4)
    if action == "approve":
        keys = [o.get("key") for o in p.get("options") or []]
        if choice is None:
            choice = next((o["key"] for o in p.get("options") or []
                           if o.get("default")), None)
        if choice not in keys:
            raise DecisionError(f"choice {choice!r} not in options {keys}", 2)
        return append_row(path, {
            "v": 1, "id": did, "event": "decided", "ts": now, "actor": actor,
            "choice": choice, "scope_hash": scope_hash(p.get("scope", "")),
            "via": "decision.py act approve"})
    if action == "reject":
        return append_row(path, {
            "v": 1, "id": did, "event": "rejected", "ts": now,
            "actor": actor, "note": "rejected; nothing executed"})
    # redirect
    n = 1 + sum(1 for e in read_rows(path)
                if str(e.get("id", "")).startswith(did + "-r"))
    new_id = f"{did}-r{n}"
    append_row(path, {"v": 1, "id": did, "event": "superseded", "ts": now,
                      "actor": actor, "supersedes": did,
                      "note": f"redirected to {new_id}"
                              + (f" ({redirect_to})" if redirect_to else "")})
    new_p = {k: v for k, v in p.items()
             if k not in ("hash", "prev_hash", "event", "ts", "actor", "id")}
    new_p.update({"v": 1, "id": new_id, "event": "proposed", "ts": now,
                  "actor": actor, "supersedes": did})
    if question:
        new_p["question"] = question
    if scope:
        new_p["scope"] = scope
    if redirect_to:
        new_p["redirected_to"] = redirect_to
    return append_row(path, new_p)


# ---------------------------------------------------------------- done->next
def next_assignments(checkins, now=None):
    """done -> next: explicit next_lane/next on a done lane, plus lanes
    whose dependencies are all done and which have not started. Targets
    already working/done/needs_human/failed are never reassigned."""
    lanes = latest_lanes(checkins)
    out, seen = [], set()
    for k, r in sorted(lanes.items()):
        if r.get("status") != "done":
            continue
        nxt = r.get("next_lane") or r.get("next")
        if isinstance(nxt, str) and nxt:
            agent = r.get("next_agent") or r.get("agent")
            target = nxt if "/" in nxt else f"{agent}/{nxt}"
            if target not in seen:
                seen.add(target)
                out.append({"from": k, "agent": target.split("/")[0],
                            "lane": target.split("/", 1)[1],
                            "reason": f"{k} done, declared next"})
    for k, r in sorted(lanes.items()):
        deps = _deps(r, lanes)
        if deps and r.get("status") in ("blocked", "unknown") \
                and all(lanes.get(d, {}).get("status") == "done"
                        for d in deps) and k not in seen:
            seen.add(k)
            out.append({"from": ",".join(deps), "agent": r.get("agent"),
                        "lane": r.get("lane"),
                        "reason": "all dependencies done"})
    return [a for a in out
            if lanes.get(f"{a['agent']}/{a['lane']}", {})
            .get("status") not in ("working", "done", "needs_human",
                                   "failed")]


def apply_next(checkins_path, now=None):
    """Append working check-ins for next assignments (idempotent: a
    target already working/done is skipped by next_assignments)."""
    now = int(time.time()) if now is None else int(now)
    checkins = read_rows(checkins_path)
    seq = max((int(_num(r, "seq") or 0) for r in checkins), default=0)
    applied = []
    for a in next_assignments(checkins, now):
        seq += 1
        applied.append(append_row(checkins_path, {
            "agent": a["agent"], "lane": a["lane"], "status": "working",
            "note": f"auto-assigned: {a['reason']}", "ts": now, "seq": seq,
            "assigned_from": a["from"]}))
    return applied


# ---------------------------------------------------------------- CLI
def _emit(obj, as_json, text=None):
    if as_json:
        print(json.dumps(obj, indent=2, sort_keys=True))
    elif text is not None:
        if text:
            print(text)
    else:
        print(json.dumps(obj, sort_keys=True))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--decisions", default="decisions.jsonl")
    ap.add_argument("--checkins", default="checkins.jsonl")
    ap.add_argument("--now", type=int, default=None,
                    help="epoch seconds (default: wall clock)")
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("queue"); q.add_argument("--limit", type=int)
    sub.add_parser("critical-path")
    sub.add_parser("stall")
    sub.add_parser("budget")
    d = sub.add_parser("digest"); d.add_argument("--limit", type=int, default=5)
    au = sub.add_parser("auto-unblock")
    au.add_argument("--apply", action="store_true",
                    help="append receipts (default: dry-run, writes nothing)")
    un = sub.add_parser("undo"); un.add_argument("id")
    nx = sub.add_parser("next")
    nx.add_argument("--apply", action="store_true",
                    help="append working check-ins for assignments")
    ac = sub.add_parser("act")
    ac.add_argument("action", choices=("approve", "reject", "redirect"))
    ac.add_argument("id"); ac.add_argument("--choice")
    ac.add_argument("--actor", default="human")
    ac.add_argument("--redirect-to"); ac.add_argument("--question")
    ac.add_argument("--scope")
    wi = sub.add_parser("what-if"); wi.add_argument("id")
    wi.add_argument("--choice"); wi.add_argument("--wait-hours", type=float,
                                                 default=24)
    sub.add_parser("audit")
    a = ap.parse_args(argv)
    now = a.now if a.now is not None else int(time.time())
    try:
        events, checkins = read_rows(a.decisions), read_rows(a.checkins)
        if a.cmd == "queue":
            items = queue(events, checkins, now, a.limit)
            _emit(items, a.json, "\n".join(
                f"{i['rank_position']}. [{i['class']}] {i['id']}: "
                f"{i['question']}\n   {i['explain']}" for i in items))
        elif a.cmd == "critical-path":
            cp = critical_path(checkins)
            _emit(cp, a.json, "CYCLE " + " -> ".join(cp["cycle"])
                  if cp["cycle"] else
                  " -> ".join(cp["path"]) +
                  f"  ({cp['total_seconds']:.0f}s; {cp['label']})")
        elif a.cmd == "stall":
            rows = stall_risk(checkins, now)
            _emit(rows, a.json, "\n".join(
                f"{s['level']:5} {s['lane']} risk {s['risk']} "
                f"silent {s['age_seconds'] // 60}m "
                f"{'; '.join(s['reasons'])} [{s['label']}]" for s in rows))
        elif a.cmd == "budget":
            b = budget(checkins, now)
            _emit(b, a.json, "\n".join(
                f"{dim}: {b[dim]['status']} spent={b[dim]['spent']} "
                f"budget={b[dim]['budget']} pct={b[dim]['pct_used']} "
                f"burn/h={b[dim]['burn_per_hour']} "
                f"hours_left={b[dim]['hours_to_exhaust']}"
                for dim in ("tokens", "usd", "seconds")))
        elif a.cmd == "digest":
            text = digest(events, checkins, now, a.limit)
            _emit({"digest": text, "silent": not text}, a.json, text)
        elif a.cmd == "auto-unblock":
            recs = auto_unblock(a.decisions, now, apply=a.apply)
            _emit(recs, a.json, "\n".join(
                f"{'APPLY' if a.apply and r['ok'] else 'DRY-RUN'} "
                f"{r['id']} {r['action']} ok={r['ok']} "
                f"{'; '.join(r['reasons'])} undo: {r['undo']}"
                for r in recs) or "no auto candidates")
        elif a.cmd == "undo":
            _emit(undo_auto_unblock(a.decisions, a.id, now=now), a.json)
        elif a.cmd == "next":
            if a.apply:
                applied = apply_next(a.checkins, now)
                _emit(applied, a.json, "\n".join(
                    f"assigned {r['agent']}/{r['lane']} "
                    f"(from {r['assigned_from']})" for r in applied)
                    or "nothing to assign")
            else:
                rows = next_assignments(checkins, now)
                _emit(rows, a.json, "\n".join(
                    f"would assign {r['agent']}/{r['lane']}: {r['reason']}"
                    for r in rows) or "nothing to assign")
        elif a.cmd == "act":
            _emit(act(a.decisions, a.id, a.action, choice=a.choice,
                      actor=a.actor, now=now, redirect_to=a.redirect_to,
                      question=a.question, scope=a.scope), a.json)
        elif a.cmd == "what-if":
            w = what_if(events, checkins, a.id, a.choice, a.wait_hours, now)
            _emit(w, a.json,
                  f"{w['label']}: {w['id']} choice={w['choice']} "
                  f"wait {w['horizon_hours']}h costs "
                  f"${w['delay_cost_if_wait']:,.2f} "
                  f"(inputs {w['inputs']}); {w['note']}")
        elif a.cmd == "audit":
            v = verify_chain(events)
            _emit(v, a.json,
                  f"audit ok={v['ok']} checked={v['checked']} "
                  f"unverified_legacy={v['unverified_legacy']} "
                  f"bad_line={v['bad_line']}: {v['reason']}")
            return 0 if v["ok"] else 1
    except DecisionError as e:
        print(f"decision: {e}", file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
