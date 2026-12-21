#!/usr/bin/env python3
"""fleet-gif decision engine v2.0.0 (docs/DECISIONS.md). Pure stdlib.

Decisions, not status: ranked human queue with cost-of-delay explain,
critical-path DAG, predictive-stall HEURISTIC, budget burn, exception-only
digest (silent when none), safe allowlisted auto-unblock (dry-run default,
--apply appends a reversible receipt; this module never executes the action
itself, never runs a shell, never sends/spends), done->next auto-assign,
approve/reject/redirect, labelled what-if estimates, hash-chain audit.

Integrity model (panel HOLD fix): the first proposal for an id wins --
a duplicate proposal can neither resurrect a terminal decision nor
re-scope a pending one. Terminal events are absorbing and idempotent:
repeating the same act returns the recorded row and appends nothing;
a different act on a terminal id is refused. Every non-proposal event
must be hash-bound to the exact proposal it claims to settle
(proposal_hash + scope_hash + question_hash); unbound or mismatched
rows are ignored as forged-looking and the decision stays in the human
queue. Auto-unblock receipts are minted only by the allowlist executor
path (auto_unblock --apply) after structured action validation, and
state derivation re-validates every receipt against its proposal.
Audit verifies the hash chain against an anchored head kept in a
separate anchor file (path + ".anchor.json", updated under the append
lock), so truncation or a whole-chain rewrite fails audit; the head
can also be printed as an external anchor to copy off-host.

Honest trusted-host limit: hashes are tamper evidence, not identity.
A lane with raw write access to the log AND the anchor file (or able
to run act / auto-unblock --apply, or import this module's privates)
can forge rows this code cannot distinguish from real ones. The
defence is separation: lanes get proposal-append only, the executor
and anchor live under a different user/permissions, and the external
anchor is copied somewhere the fleet cannot rewrite.

Back-compat: optional ranking/budget fields may be absent and unknown
fields are ignored; unknown class/event fail toward the human (gate).
Legacy terminal rows without hash binding are NOT honoured (they are
indistinguishable from forgeries): the decision resurfaces for a human
to re-act through act, which binds it. Silence is never consent:
expired proposals leave the queue and are never auto-approved.
Estimates are labelled estimates, never dressed as measurements;
absent budget/cost data reports unknown, not zero.

Ranking anti-gaming (panel K4): rank inputs and cost-of-delay are
self-reported, so rank inputs are capped to [0, 1], cost-of-delay is
capped at COD_CAP_PER_HOUR and labelled self-reported, and a proposal
without checkable evidence or a near-term expiry is demoted below
every evidenced, expiring proposal (still visible, never hidden).
Claimed urgency/age cannot bury an overdue/old item either: an
explicit deadline in the past forces urgency 1 and actual age floors
claimed age. Duplicate proposals (same question/scope/options under
new ids) are deduped to one queue slot; copies never boost the score
with claimed rank/cost, but duplicate lanes, the earliest expiry, and
deadline-derived urgency are surfaced on the representative so an
urgent copy is never hidden by a calm one.

Coverage (v2): a needs_human check-in is covered only by a pending,
unexpired proposal for the same question that actually surfaces (or
was snoozed by a human). An expired/decided proposal, or a pending
proposal about a different question, never hides a live ask -- short
or symbol asks ("?", "n", "<$5?") included: there is no content-free
ask a different question can cover. Question normalisation preserves
< > $ % (and =) as tokens, so "<$5" and ">$5", "$5" and "5%", never
normalise to the same question (coverage and dedupe alike).
Synthesized check-in cards are actionable honestly: the card command
first records the proposal (propose --from-checkin, question-hash
checked) and only then acts on the recorded id.

Auto-unblock v2: params are verified, not just declared, on the
queue/executor path -- no external or mutating GET (camelCase and
concatenated verbs and synonyms count: deleteUser, approveAll,
purge/reset/shutdown/transfer are mutations, not reads),
delete-own-temp only an own regular file under a temp dir (no
symlinks), clear-stale-lock only an own regular lock file whose
stat age meets stale_seconds. "Own" is enforced, not declared: the
path must carry the actor/lane slug as path tokens or a matching
owner file ("<path>.owner" or "<dir>/.fleet-owner" naming the
owner); an owner string that merely matches the actor proves
nothing. Expiry capped at 7d, and attempts capped globally per
canonical action fingerprint -- action + canonical target only,
actor/agent/lane and non-target params ignored, localhost aliases
(localhost/127.0.0.1/::1, default port, trailing slash, query order,
percent-encoding) canonicalised -- so new ids, renamed actors, or
alias spellings do not reset the cap. Receipt re-validation stays
structural (the temp file/lock may be gone or recreated after
execution; the slug in the path string and a surviving owner file
still re-check) plus the global attempt count.
An executed/verified row after auto_unblocked counts only from the
executor actor bound to the live receipt, so a forged executed row
cannot block undo. Ack/claim/snooze are hash-bound human events
(actor "human" or "human:<surface>"; no policy actor may snooze);
snooze defers (capped 7d), claim/ack never hide, MTTA is measured
from proposal to first ack. An expired row counts only from a human
or the allowlisted policy:expiry actor at/after expires_ts -- any
other policy:* actor, or expiry before the deadline, is ignored and
the gate stays in the queue.
"""
import argparse, hashlib, ipaddress, json, math, os, re, stat, sys
import tempfile, time, unicodedata
import urllib.parse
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
# Non-terminal human handling events: ack/claim never hide an item,
# snooze defers it (capped). Phase stays "proposed" through all three.
HANDLING_EVENTS = ("acknowledged", "ack", "claimed", "snoozed")
KNOWN_EVENTS = PENDING_EVENTS + TERMINAL_EVENTS + HANDLING_EVENTS
# Events only the validated paths in this module may mint (act,
# auto_unblock --apply, undo, ack/claim/snooze). Public append_row
# refuses them, so a lane holding the proposal-append API cannot mint
# its own receipt/decision, ack itself, or snooze its own gate away.
PRIVILEGED_EVENTS = TERMINAL_EVENTS + HANDLING_EVENTS
EXECUTOR_VIA = "decision.py auto-unblock --apply"
_EXECUTOR = object()  # in-process sentinel; see trusted-host limit above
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
# Word-boundary stems scanned over question/scope/options/evidence/
# action_params values. Negated mentions ("no sends") still refuse:
# fail toward the human, phrase auto scopes without gate words.
GATE_WORDS = ("merge", "deploy", "release", "publish", "send", "share",
              "payment", "spend", "credential", "password", "licence",
              "license", "prod", "production", "export", "push",
              "upload", "email", "message", "buy", "purchase", "charge",
              "grant", "secret", "token", "delete user")
# e-final stems drop the e before -ing/-ed (merging, charging);
# scanned over camel-split tokens, so mergePR / sendEmail /
# deleteUser hit exactly like their spaced spellings.
_GATE_RE = re.compile(
    r"\b(?:" + "|".join(
        (re.escape(w[:-1]) + r"(?:e|es|ed|ing|s)?")
        if w.endswith("e") and " " not in w
        else re.escape(w) + r"(?:s|es|ed|ing)?"
        for w in GATE_WORDS) + r")\b")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# Anti-gaming caps for self-reported ranking claims (panel K4). The
# reported value is kept on the queue item; only the capped value
# ranks, displays, and feeds what-if arithmetic.
COD_CAP_PER_HOUR = 1000.0
RANK_INPUT_CAP = 1.0
SCORE_CAP = 125.0  # 100 rank + 25 cost-of-delay bonus, hard ceiling
DEMOTION_FACTOR = 0.25
MAX_EXPIRY_HORIZON_SECONDS = 30 * 86400  # farther out = no real expiry
MAX_WAIT_HOURS = 8760.0  # what-if horizon cap (1 year)
AUTO_MAX_EXPIRY_SECONDS = 7 * 86400  # no standing auto authorisation
MAX_SNOOZE_SECONDS = 7 * 86400
MAX_CLAIM_SECONDS = 7 * 86400
# A GET/HEAD that mutates is not a read, whatever the method claims.
# Synonyms count (purge/reset/shutdown/transfer mutate just as surely
# as delete), and so do camelCase / concatenated spellings
# (deleteUser, approveAll, deleteuser): tokenisation splits camel
# humps and strong verbs are also matched as a token prefix/suffix.
_MUTATING_WORDS = ("delete", "remove", "destroy", "update", "create",
                   "insert", "modify", "mutate", "write", "set",
                   "toggle", "enable", "disable", "approve", "reject",
                   "restart", "requeue", "clear", "cancel", "execute",
                   "trigger", "start", "stop", "kill", "revoke",
                   "grant", "pay", "charge", "buy", "purchase", "send",
                   "share", "merge", "deploy", "publish", "release",
                   "upload", "push", "export", "purge", "reset",
                   "shutdown", "shut", "transfer", "wipe", "erase",
                   "drop", "truncate", "flush", "reboot", "poweroff",
                   "withdraw", "logout", "signout", "terminate", "abort",
                   "halt", "rename", "move", "expunge", "nuke",
                   "refund", "void", "drain", "unlock", "ban",
                   "suspend")
# Verb forms: e-final verbs drop the e before -ing/-ed (deleting,
# purging); transfer/ban double the final letter (transferred,
# banned/banning).
_MUTATING_RE = re.compile(
    r"^(?:" + "|".join(
        (w[:-1] + r"(?:e|es|ed|ing|s)?") if w.endswith("e")
        else (w + r"(?:s|es|ed|ing|red|ring|ped|ping|ted|ting"
                  r"|ned|ning)?")
        for w in _MUTATING_WORDS) + r")$")
# Strong verbs matched inside a concatenated token (deleteuser,
# userdelete, approveall). Ambiguous short verbs (set, start, clear,
# send, ban, drain, void...) are excluded: "settings"/"startup"/
# "banner"/"drainage" are reads until a camel hump or separator
# proves the verb (banUser / ban-user still hit via _MUTATING_WORDS).
_STRONG_MUTATING = ("delete", "approve", "purge", "reset", "shutdown",
                    "transfer", "destroy", "remove", "revoke", "cancel",
                    "execute", "trigger", "restart", "requeue", "deploy",
                    "publish", "merge", "upload", "export", "grant",
                    "purchase", "disable", "enable", "reject", "wipe",
                    "erase", "truncate", "reboot", "withdraw", "terminate",
                    "rename", "create", "refund", "unlock", "suspend",
                    "update", "insert", "modify", "release", "charge")
# Actor policy allowlists. Human = "human" or "human:<surface>"
# (a plain surface slug; "human:" and "human:lane/x" are not human).
# No policy actor may ack/claim/snooze. The only policy actor that
# may record expiry is policy:expiry, and only at/after expires_ts;
# auto-unblock policy actors are exactly policy:<allowlisted action>.
_HUMAN_ACTOR_RE = re.compile(
    r"^human(?::[A-Za-z0-9][A-Za-z0-9._-]{0,63})?$")
EXPIRY_POLICY_ACTORS = frozenset({"policy:expiry"})
POLICY_ACTORS = frozenset(
    {f"policy:{a}" for a in AUTO_ALLOWLIST} | EXPIRY_POLICY_ACTORS)


def _word_tokens(text):
    """Word tokens with camelCase humps split (deleteUser ->
    [delete, user], approveALL -> [approve, all], URLFetch ->
    [url, fetch]) and every non-alphanumeric a separator. Used for
    mutating-verb and gate-word scans so spelling cannot hide a verb."""
    if not isinstance(text, str):
        return []
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    split = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", split)
    return re.findall(r"[a-z0-9]+", split.casefold())


def _mutating_hits(text):
    """Mutating verbs named in text, however spelled: separated,
    camelCase, inflected (deleting/purging/transferred), or a strong
    verb concatenated into a longer token (deleteuser/approveall)."""
    hits = set()
    for tok in _word_tokens(text):
        if _MUTATING_RE.match(tok):
            hits.add(tok)
            continue
        for verb in _STRONG_MUTATING:
            if tok.startswith(verb) and len(tok) > len(verb) \
                    or tok.endswith(verb) and len(tok) > len(verb) + 1:
                hits.add(verb)
                break
    return sorted(hits)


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
    if path is None:
        return []
    if os.path.islink(path):
        raise DecisionError(f"refusing symlink: {path}", 4)
    if not os.path.exists(path):
        return []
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


def question_hash(question):
    return hashlib.sha256(str(question).encode("utf-8")).hexdigest()


def proposal_hash(p):
    """Content hash of the exact proposal row (options/scope/question/
    class/action_params all included). Terminal rows must carry it."""
    return row_hash(p)


def _binding(p):
    return {"proposal_hash": proposal_hash(p),
            "scope_hash": scope_hash(p.get("scope", "")),
            "question_hash": question_hash(p.get("question", ""))}


def _binding_reason(p, row):
    """None iff row is hash-bound to proposal p exactly."""
    want = _binding(p)
    for k, v in want.items():
        if row.get(k) != v:
            return (f"unbound {row.get('event')}: {k} "
                    f"{'missing' if k not in row else 'mismatch'} "
                    f"(not the proposal/scope/question on record)")
    return None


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


# ---------------------------------------------------------------- anchor
def anchor_path(path):
    return path + ".anchor.json"


def _head(rows):
    if not rows:
        return GENESIS
    return rows[-1].get("hash") or row_hash(rows[-1])


def external_anchor(rows):
    """One line to copy off-host; audit --expect-head/--expect-rows
    verifies against it even if log and anchor file are both rewritten."""
    return f"fleet-gif-anchor v1 rows={len(rows)} head={_head(rows)}"


def read_anchor(path, explicit=None):
    """Anchor dict {v, rows, head} or None if no anchor file exists.
    A corrupt anchor fails loud -- never silently treated as absent."""
    ap = explicit or anchor_path(path)
    if not os.path.exists(ap):
        if explicit:
            raise DecisionError(f"anchor file not found: {ap}", 4)
        return None
    if os.path.islink(ap):
        raise DecisionError(f"refusing symlink anchor: {ap}", 4)
    try:
        with open(ap, encoding="utf-8") as fh:
            a = _loads_strict(fh.read())
    except Exception as e:
        raise DecisionError(f"corrupt anchor {ap}: {e}", 4)
    if not isinstance(a, dict) or a.get("v") != 1 \
            or not isinstance(a.get("rows"), int) \
            or isinstance(a.get("rows"), bool) or a["rows"] < 0 \
            or not isinstance(a.get("head"), str) \
            or not _HEX64.match(a["head"]):
        raise DecisionError(f"corrupt anchor {ap}: bad shape", 4)
    return a


def _write_anchor(path, rows):
    """Atomically replace the anchor file. Caller holds the log lock."""
    ap = anchor_path(path)
    if os.path.islink(ap):
        raise DecisionError(f"refusing symlink anchor: {ap}", 4)
    tmp = f"{ap}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(canonical({"v": 1, "rows": len(rows),
                            "head": _head(rows)}) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, ap)
    _fsync_dir(ap)


def write_anchor(path):
    """Operator re-anchor after reviewing the log (adoption of a legacy
    log, or a crash-interrupted append). Refuses a broken chain.
    WARNING: anchoring a rewritten log legitimises the rewrite --
    compare external_anchor() against an off-host copy first."""
    with open(path + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = read_rows(path)
            v = verify_chain(rows)
            if not v["ok"]:
                raise DecisionError(
                    f"refusing to anchor broken chain: {v['reason']}", 4)
            _write_anchor(path, rows)
            return {"v": 1, "rows": len(rows), "head": _head(rows),
                    "external_anchor": external_anchor(rows)}
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _transact(path, builder, privileged=False):
    """Append transaction under the log lock.

    builder(fresh_rows) -> (rows_to_append, result); result may be a
    callable taking the stored rows. State is re-read and re-validated
    inside the lock, so act/auto-unblock cannot race a resurrect or a
    second terminal act between check and append. prev_hash anchors to
    the previous row's hash (or canonical hash of a legacy unhashed
    row, or GENESIS). The anchor file is updated in the same lock.
    """
    with open(path + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = read_rows(path)
            to_append, result = builder(rows)
            proposed_ids = {r.get("id") for r in rows
                            if r.get("event") == "proposed"}
            stored = []
            prev = _head(rows)
            for row in to_append:
                if not isinstance(row, dict):
                    raise DecisionError("row is not an object", 2)
                if "hash" in row or "prev_hash" in row:
                    raise DecisionError(
                        "caller-supplied hash/prev_hash refused: "
                        "chain fields are minted by append only", 4)
                ev = row.get("event")
                if ev is not None and ev not in KNOWN_EVENTS:
                    raise DecisionError(f"unknown event {ev!r} refused", 2)
                if ev in PRIVILEGED_EVENTS and not privileged:
                    raise DecisionError(
                        f"{ev} may only be minted by the validated "
                        f"act/auto-unblock/undo paths, not append_row", 4)
                if ev == "proposed":
                    if row.get("id") in proposed_ids:
                        raise DecisionError(
                            f"duplicate proposal for {row.get('id')!r} "
                            f"refused: first proposal wins, terminal "
                            f"decisions cannot be resurrected/re-scoped", 4)
                    proposed_ids.add(row.get("id"))
                srow = dict(row)
                srow["prev_hash"] = prev
                srow["hash"] = row_hash(srow)
                prev = srow["hash"]
                stored.append(srow)
            if stored:
                # Fail closed on a corrupt/mismatched anchor: appending
                # would re-anchor over a possibly rewritten log and
                # hide it. Operator reviews, then audit --write-anchor.
                if os.path.islink(anchor_path(path)):
                    raise DecisionError(
                        f"refusing symlink anchor: {anchor_path(path)}", 4)
                anchor = read_anchor(path)
                if anchor is not None:
                    v = verify_chain(rows, anchor=anchor)
                    if not v["ok"]:
                        # Extension past an intact anchored prefix is
                        # appendable: the builder already re-validated
                        # state semantically over those rows (a forged
                        # executed row is invalid there and must not
                        # block a human undo), and this append +
                        # re-anchor binds the extension into the chain.
                        # Truncation/rewrite of the anchored prefix
                        # still refuses -- that is the rewrite case.
                        prefix_ok = len(rows) > anchor["rows"] and \
                            verify_chain(rows[:anchor["rows"]],
                                         anchor=anchor)["ok"]
                        if not prefix_ok:
                            raise DecisionError(
                                f"refusing to append: {v['reason']}; "
                                f"review the log, then audit "
                                f"--write-anchor", 4)
                with open(path, "a", encoding="utf-8") as fh:
                    for srow in stored:
                        fh.write(canonical(srow) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                _fsync_dir(path)
                try:
                    _write_anchor(path, rows + stored)
                except OSError as e:
                    raise DecisionError(
                        f"rows appended but anchor update failed ({e}); "
                        f"audit will flag the unanchored extension -- "
                        f"review, then audit --write-anchor", 4)
            return result(stored) if callable(result) else result
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def append_row(path, row, _executor=None):
    """Append one hash-chained row under lock; returns the stored row.

    Public path is for proposals and check-ins only: privileged
    (terminal/receipt) events, caller-supplied chain fields, and
    duplicate proposals for an existing id are refused. The validated
    act/auto-unblock/undo paths pass the module sentinel.
    """
    privileged = _executor is _EXECUTOR
    return _transact(path, lambda rows: ([row], lambda st: st[0]),
                     privileged=privileged)


def verify_chain(rows, anchor=None, expected_head=None, expected_rows=None):
    """Hash-chain + anchored-head audit.

    Legacy unhashed prefix = unverified (back-compat); once hashing
    starts, a gap/tamper/reorder fails at the first bad line. With an
    anchor (dict from read_anchor, or expected_head/expected_rows from
    an external anchor), truncation, whole-chain rewrite, and
    unanchored extension all fail: row count and head must match
    exactly. Without an anchor the chain alone cannot detect those --
    anchored=False and the reason says so. Tamper evidence only -- a
    JSONL file cannot prove who acted (trusted-host limit)."""
    unverified, checked, started = 0, 0, False
    base = {"rows": len(rows), "head": _head(rows),
            "external_anchor": external_anchor(rows)}
    for i, r in enumerate(rows):
        if "hash" not in r and "prev_hash" not in r:
            if started:
                # An unhashed row bound by its hashed successor's
                # prev_hash is tamper-evident (editing it breaks the
                # successor): e.g. a forged row a human append has
                # since anchored over. An unbound unhashed row fails.
                nxt = rows[i + 1] if i + 1 < len(rows) else None
                if nxt is not None \
                        and nxt.get("prev_hash") == row_hash(r) \
                        and nxt.get("hash") == row_hash(nxt):
                    checked += 1
                    continue
                return {**base, "ok": False, "checked": checked,
                        "unverified_legacy": unverified, "bad_line": i + 1,
                        "anchored": False, "anchor_status": "unchecked",
                        "reason": "unhashed row after hash chain started"}
            unverified += 1
            continue
        started = True
        prev = GENESIS if i == 0 else (rows[i - 1].get("hash")
                                       or row_hash(rows[i - 1]))
        if r.get("prev_hash") != prev:
            return {**base, "ok": False, "checked": checked,
                    "unverified_legacy": unverified, "bad_line": i + 1,
                    "anchored": False, "anchor_status": "unchecked",
                    "reason": "prev_hash mismatch (tamper/reorder/gap)"}
        if r.get("hash") != row_hash(r):
            return {**base, "ok": False, "checked": checked,
                    "unverified_legacy": unverified, "bad_line": i + 1,
                    "anchored": False, "anchor_status": "unchecked",
                    "reason": "hash mismatch (row edited after append)"}
        checked += 1
    exp_rows = expected_rows
    exp_head = expected_head
    if anchor is not None:
        if exp_rows is not None and exp_rows != anchor["rows"] or \
                exp_head is not None and exp_head != anchor["head"]:
            return {**base, "ok": False, "checked": checked,
                    "unverified_legacy": unverified, "bad_line": None,
                    "anchored": True, "anchor_status": "conflict",
                    "reason": "anchor file and external anchor disagree"}
        exp_rows, exp_head = anchor["rows"], anchor["head"]
    if exp_rows is None and exp_head is None:
        return {**base, "ok": True, "checked": checked,
                "unverified_legacy": unverified, "bad_line": None,
                "anchored": False, "anchor_status": "missing",
                "reason": ("chain intact but UNANCHORED: truncation or "
                           "whole-chain rewrite is undetectable without "
                           "an anchor" if checked else
                           "no hashed rows yet and UNANCHORED")}
    if exp_rows is not None and len(rows) != exp_rows:
        return {**base, "ok": False, "checked": checked,
                "unverified_legacy": unverified, "bad_line": None,
                "anchored": True, "anchor_status": "mismatch",
                "reason": (f"anchored head mismatch: log has {len(rows)} "
                           f"rows, anchor has {exp_rows} "
                           f"({'truncation' if len(rows) < exp_rows else 'unanchored extension'})")}
    if exp_head is not None and base["head"] != exp_head:
        return {**base, "ok": False, "checked": checked,
                "unverified_legacy": unverified, "bad_line": None,
                "anchored": True, "anchor_status": "mismatch",
                "reason": "anchored head mismatch: head hash differs "
                          "(log rewritten or truncated)"}
    return {**base, "ok": True, "checked": checked,
            "unverified_legacy": unverified, "bad_line": None,
            "anchored": True, "anchor_status": "matched",
            "reason": "chain intact, anchored head matched"}


def audit_log(path, anchor_file=None, expected_head=None,
              expected_rows=None, allow_unanchored=False):
    """Audit a log file against its separate anchor file (or an
    external anchor). Unanchored fails unless allow_unanchored --
    ok=True must never again mean 'rewrite undetectable'. Semantic
    invalid/forged-looking events are reported, not hidden."""
    rows = read_rows(path)
    anchor = read_anchor(path, explicit=anchor_file)
    v = verify_chain(rows, anchor=anchor, expected_head=expected_head,
                     expected_rows=expected_rows)
    invalid = [{"id": did, "event": iv["event"], "reason": iv["reason"]}
               for did, st in decision_state(rows).items()
               for iv in st["invalid"]]
    v["invalid_events"] = invalid
    if not v["anchored"] and v["ok"] and not allow_unanchored:
        v = {**v, "ok": False,
             "reason": v["reason"] + "; audit fails closed -- run "
                       "audit --write-anchor after review, or pass "
                       "--allow-unanchored / an external anchor"}
    return v


# ---------------------------------------------------------------- helpers
def _num(row, *fields):
    for f in fields:
        v = row.get(f) if isinstance(row, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and math.isfinite(v):
            return float(v)
    return None


def _clamp01(v):
    return max(0.0, min(RANK_INPUT_CAP, v))


def _nonneg_num(row, *fields):
    """First finite, non-negative numeric field, else None. Negative,
    NaN, and infinite claims are absent data, never offsets (K8)."""
    for f in fields:
        v = row.get(f) if isinstance(row, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and math.isfinite(v) and v >= 0:
            return float(v)
    return None


def _finite_or_none(v):
    return v if v is not None and math.isfinite(v) else None


def _coerce_now(now):
    if now is None:
        return int(time.time())
    if isinstance(now, bool) or not isinstance(now, (int, float)) \
            or not math.isfinite(now):
        raise DecisionError(f"now must be finite epoch seconds, got {now!r}")
    return int(now)


def _check_limit(limit):
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise DecisionError(f"limit must be a non-negative integer, "
                            f"got {limit!r}")
    return limit


def _evidence_list(p):
    """Normalized evidence: non-empty strings only, deduped, capped.
    Anything else (missing, a bare string, empty entries) is no
    evidence for ranking purposes."""
    raw = p.get("evidence") if isinstance(p, dict) else None
    if not isinstance(raw, list):
        return []
    out = []
    for e in raw:
        if isinstance(e, str) and e.strip() and e.strip() not in out:
            out.append(e.strip()[:500])
        if len(out) >= 10:
            break
    return out


# Bare check-type references ("test", "ci") name a check a human can
# re-run; prose claims ("trust me, looks good") name nothing checkable.
_CHECK_TOKENS = {"test", "tests", "ci", "check", "checks", "lint",
                 "build", "log", "logs", "audit", "receipt",
                 "screenshot", "trace", "report"}
_VAGUE_EVIDENCE = {"ok", "done", "verified", "good", "fine", "yes",
                   "trust me", "looks good", "all good", "should work",
                   "works", "passed", "success", "complete"}


def evidence_checkable(entry):
    """True iff an evidence entry is a checkable reference, not prose:
    a URL, scheme:reference, path, hash, numbered id (pr-12, run_42),
    or a bare check-type token. Vague assurances are not evidence."""
    if not isinstance(entry, str):
        return False
    e = entry.strip()
    low = e.casefold()
    if not e or low in _VAGUE_EVIDENCE:
        return False
    if re.match(r"https?://[^\s/]+(?:/\S*)?$", e):
        return True
    if re.match(r"^[A-Za-z][A-Za-z0-9_-]*:\S{2,}$", e):
        return True  # scheme:reference, e.g. checkin:w/ask, ci:run-42
    if "/" in e and " " not in e:
        return True  # path-like reference
    if re.fullmatch(r"[0-9a-f]{8,64}", low):
        return True  # hash / short hash
    if " " not in e and re.search(r"\d", e) \
            and re.search(r"[-_#]", e):
        return True  # numbered id, e.g. pr-12, test_42
    return low in _CHECK_TOKENS


def _checkable_evidence(p):
    return [e for e in _evidence_list(p) if evidence_checkable(e)]


def _demotion_reasons(p, now):
    """Why a proposal ranks below evidenced, expiring proposals.
    Empty list = full ranking tier. Demotion never hides the item:
    a gate without evidence still surfaces, just not first (K4)."""
    reasons = []
    if not _evidence_list(p):
        reasons.append("missing evidence")
    elif not _checkable_evidence(p):
        reasons.append("evidence not checkable (prose/vague claim, "
                       "no reference a human can re-check)")
    expires = _num(p, "expires_ts")
    if expires is None:
        reasons.append("missing expires_ts")
    elif expires <= now:
        reasons.append("expired")
    elif expires > now + MAX_EXPIRY_HORIZON_SECONDS:
        reasons.append("expires_ts more than 30d out (no real expiry)")
    ts = _num(p, "ts")
    if ts is not None and ts > now + 300:
        reasons.append("future-dated proposal")
    return reasons


def _ts(row, default=0):
    v = _num(row, "ts")
    return int(v) if v is not None else default


def lane_key(row):
    return f"{row.get('agent', '?')}/{row.get('lane', '?')}"


def _canonical_query(query):
    """Sorted (key, value) pairs: order and +-vs-%20 spelling of the
    same query are the same target."""
    return sorted(urllib.parse.parse_qsl(
        query or "", keep_blank_values=True))


def _canonical_url_path(path):
    """Dot segments resolved, duplicate/trailing slashes folded;
    case preserved (paths are case-sensitive)."""
    segs = []
    for seg in (path or "").split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if segs:
                segs.pop()
            continue
        segs.append(seg)
    return "/" + "/".join(segs)


def _canonical_host(host):
    """Localhost aliases are one target: localhost, *.localhost,
    any loopback IP (127.0.0.1, ::1, 127.0.0.2...), 0.0.0.0."""
    host = (host or "").casefold().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") \
            or host == "0.0.0.0":
        return "localhost"
    try:
        if ipaddress.ip_address(host).is_loopback:
            return "localhost"
    except ValueError:
        pass
    return host


def _canonical_target(target):
    """Canonical read target for the attempt-cap fingerprint:
    scheme/host case, localhost alias, default port, userinfo,
    fragment, trailing slash, dot segments, query order, and
    percent-encoding spellings of the same target canonicalise to
    one string. Different host/path/query stay different."""
    if not isinstance(target, str):
        return target
    decoded = target.strip()
    for _ in range(3):
        un = urllib.parse.unquote(decoded)
        if un == decoded:
            break
        decoded = un
    decoded = decoded.split("#", 1)[0]
    if "://" in decoded:
        parts = urllib.parse.urlsplit(decoded)
        scheme = parts.scheme.casefold()
        host = _canonical_host(parts.hostname)
        try:
            port = parts.port
        except ValueError:
            port = None
        if (scheme, port) in (("http", 80), ("https", 443)):
            port = None
        authority = host + (f":{port}" if port else "")
        return (f"{scheme}://{authority}"
                f"{_canonical_url_path(parts.path)}"
                f"?{_canonical_query(parts.query)!r}")
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):(.*)$", decoded, re.S)
    if m and not re.match(r"^\d", m.group(2)):
        scheme, rest = m.group(1).casefold(), m.group(2)
        if rest.startswith("//"):
            parts = urllib.parse.urlsplit(f"{scheme}:{rest}")
            try:
                port = parts.port
            except ValueError:
                port = None
            authority = _canonical_host(parts.hostname) \
                + (f":{port}" if port else "")
            return (f"{scheme}://{authority}"
                    f"{_canonical_url_path(parts.path)}"
                    f"?{_canonical_query(parts.query)!r}")
        path, _, query = rest.partition("?")
        return (f"{scheme}:{_canonical_url_path(path)}"
                f"?{_canonical_query(query)!r}")
    path, _, query = decoded.partition("?")
    return (f"{_canonical_url_path(path)}"
            f"?{_canonical_query(query)!r}")


def _canonical_path(path):
    """Canonical filesystem target: absolute, dot segments resolved,
    /private/tmp folded to /tmp (macOS spelling of the same dir)."""
    if not isinstance(path, str):
        return path
    resolved = os.path.normpath(os.path.abspath(path))
    if resolved == "/private/tmp" \
            or resolved.startswith("/private/tmp/"):
        resolved = "/tmp" + resolved[len("/private/tmp"):]
    return resolved


def _canonical_params(action, params):
    """Target identity only. Actor/agent/lane and non-target params
    (owner, method GET-vs-HEAD, stale_seconds, idempotency_key) are
    not identity: renaming any of them must not reset the global
    attempt cap for the same action on the same target."""
    if not isinstance(params, dict):
        return params
    if action == "retry-idempotent-read":
        return {"target": _canonical_target(params.get("target"))}
    if action == "requeue-failed-job":
        inputs_hash = params.get("inputs_hash")
        return {"job_id": params.get("job_id"),
                "inputs_hash": inputs_hash.casefold()
                if isinstance(inputs_hash, str) else inputs_hash}
    if action == "clear-stale-lock":
        return {"lock_path": _canonical_path(params.get("lock_path"))}
    if action == "delete-own-temp":
        return {"path": _canonical_path(params.get("path"))}
    if action == "restart-own-worker":
        return {"worker": params.get("worker")}
    return {k: v for k, v in params.items()
            if k not in ("owner", "actor", "agent", "lane")}


def action_fingerprint(p):
    """Global attempt-cap identity for an auto action: action +
    canonical target, whatever id/actor/lane the proposal carries
    and however the target is spelled (localhost alias, default
    port, trailing slash, query order, percent-encoding). New ids,
    renamed actors, and alias spellings do not reset the cap."""
    action = p.get("action") or p.get("auto_action")
    return hashlib.sha256(canonical({
        "action": action,
        "target": _canonical_params(action, p.get("action_params")),
    }).encode("utf-8")).hexdigest()


def _declared_max_attempts(p):
    v = p.get("max_attempts", 3)
    return v if isinstance(v, int) and not isinstance(v, bool) \
        and 1 <= v <= 10 else 3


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
    """id -> {proposal, latest, events, valid, invalid, phase} in
    first-seen order, through the absorbing state machine.

    First proposal wins: duplicate proposals (resurrect/re-scope
    attempts) are invalid and ignored. Terminal phases absorb: later
    events for the id are invalid except executed/verified after
    decided/auto_unblocked and the undo supersede after
    auto_unblocked. Every non-proposal event must be hash-bound to
    the proposal and pass its transition validation
    (_event_invalid_reason, below); invalid rows never change state,
    so a forged receipt/decision leaves the gate in the human queue.
    `latest` is the latest VALID event. Ack/claim/snooze are valid
    only while pending and never change the phase: ack/claim keep the
    item visible, snooze records snooze_until for the queue to defer.
    Auto receipts are also counted globally per action fingerprint as
    the log is walked, so a receipt past the fingerprint attempt cap
    (or with a skipped/duplicated attempt number) is invalid."""
    state = {}
    fp_receipts, fp_caps = {}, {}
    for r in events:
        did = r.get("id")
        if not isinstance(did, str) or not did:
            continue
        st = state.setdefault(did, {"proposal": None, "latest": None,
                                    "events": [], "valid": [],
                                    "invalid": [], "phase": None,
                                    "ack": None, "claim": None,
                                    "snooze": None})
        st["events"].append(r)
        if st["proposal"] is not None:
            fp = action_fingerprint(st["proposal"])
            st["prior_auto_receipts"] = fp_receipts.get(fp, 0)
            st["auto_attempt_cap"] = fp_caps.get(fp)
        reason = _event_invalid_reason(st, r)
        if reason:
            st["invalid"].append({"event": r.get("event"),
                                  "reason": reason, "row": r})
            continue
        ev = r.get("event")
        if ev == "proposed":
            st["proposal"] = r
            fp = action_fingerprint(r)
            cap = _declared_max_attempts(r)
            # A later proposal cannot raise the fingerprint cap.
            fp_caps[fp] = min(fp_caps.get(fp, cap), cap)
        elif ev in ("acknowledged", "ack"):
            if st["ack"] is None:
                st["ack"] = r  # first ack is the MTTA ack
        elif ev == "claimed":
            st["claim"] = r
        elif ev == "snoozed":
            st["snooze"] = r
        elif ev == "auto_unblocked":
            fp = action_fingerprint(st["proposal"])
            fp_receipts[fp] = fp_receipts.get(fp, 0) + 1
        st["valid"].append(r)
        st["latest"] = r
        if ev not in HANDLING_EVENTS:
            st["phase"] = ev
    return state


def _valid_event(st, event):
    return next((r for r in st["valid"] if r.get("event") == event), None)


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


def _cod_detail(row, downstream=0):
    """(capped_usd_per_hour, source, reported_or_None, was_capped).

    An explicit cost-of-delay is a self-reported claim, not a
    measurement: it is labelled as such and capped at
    COD_CAP_PER_HOUR so an inflated figure cannot buy the queue
    (panel K4). Negative/NaN/infinite claims are ignored, falling
    through to the labelled downstream estimate or unknown."""
    v = _nonneg_num(row, "cost_of_delay_per_hour", "cod_per_hour",
                    "delay_cost_per_hour", "cost_of_delay")
    if v is None and isinstance(row.get("rank"), dict):
        v = _nonneg_num(row["rank"], "cost_of_delay_per_hour",
                        "cod_per_hour")
    if v is not None:
        capped = v > COD_CAP_PER_HOUR
        source = "self-reported" + (
            f" (capped at ${COD_CAP_PER_HOUR:,.0f}/h)" if capped else "")
        return min(v, COD_CAP_PER_HOUR), source, v, capped
    downstream = downstream if isinstance(downstream, (int, float)) \
        and not isinstance(downstream, bool) \
        and math.isfinite(downstream) and downstream > 0 else 0
    if downstream:
        reported = 10.0 * downstream
        capped = reported > COD_CAP_PER_HOUR
        source = "estimated: $10/h per downstream lane" + (
            f" (capped at ${COD_CAP_PER_HOUR:,.0f}/h)" if capped else "")
        return min(reported, COD_CAP_PER_HOUR), source, reported, capped
    return 0.0, "unknown (no cost field, no downstream lanes)", None, False


def cost_of_delay(row, downstream=0):
    """(capped usd_per_hour, source); see _cod_detail."""
    cod, source, _reported, _capped = _cod_detail(row, downstream)
    return cod, source


# ---------------------------------------------------------------- queue
def _deadline_urgency(p, now):
    """Urgency floor from an explicit deadline_ts (never expires_ts:
    expiry is when the ask dies, deadline is when it is due). A past
    deadline is maximally urgent whatever urgency was claimed."""
    deadline = _num(p, "deadline_ts")
    if deadline is None:
        return None
    if deadline <= now:
        return 1.0
    ts = _ts(p, now)
    if deadline > ts:
        return _clamp01(1 - (deadline - now) / (deadline - ts))
    return 0.95  # due within the proposal's own instant, still future


def _rank_inputs(p, now, lanes, down):
    """Effective rank inputs. Claimed inputs are self-reported and
    hard-capped to [0, RANK_INPUT_CAP] whatever the proposer wrote
    (99, -5, and 1e9 all land inside the cap; panel K4). Claimed
    urgency/age also cannot bury an item: explicit-deadline urgency
    and actual age are floors the claim may raise, never lower."""
    rank = p.get("rank") if isinstance(p.get("rank"), dict) else {}
    blocked = sum(1 for r in lanes.values()
                  if r.get("status") in ("blocked", "needs_human", "failed"))
    key = p.get("lane_key") or (
        f"{p['agent']}/{p['lane']}" if p.get("agent") and p.get("lane")
        else None)
    unblocks = _nonneg_num(p, "unblocks")
    if unblocks is None:
        unblocks = down.get(key, 0) if key else 0
    blast = _num(rank, "blast")
    if blast is None:
        blast = _clamp01(unblocks / blocked) if blocked else 0.0
    urgency = _num(rank, "urgency")
    if urgency is None:
        deadline = _num(p, "expires_ts")
        urgency = 0.0
        if deadline and deadline > _ts(p):
            urgency = _clamp01(1 - (deadline - now) / (deadline - _ts(p)))
    floor = _deadline_urgency(p, now)
    if floor is not None:
        urgency = max(_clamp01(urgency), floor)
    age_claim = _num(rank, "age")
    actual_age = _clamp01(max(0, now - _ts(p, now)) / 86400)
    age = actual_age if age_claim is None \
        else max(_clamp01(age_claim), actual_age)
    value = _num(rank, "value")
    if value is None:
        value = _clamp01(_num(p, "value") or 0.0)
    return {k: round(_clamp01(v), 4) for k, v in
            dict(blast=blast, urgency=urgency, age=age, value=value).items()}


def _fingerprint_stats(state):
    """(valid receipt counts, attempt caps) per action fingerprint
    across the whole log: the global attempt cap's inputs."""
    counts, caps = {}, {}
    for st in state.values():
        p = st["proposal"]
        if p is None:
            continue
        fp = action_fingerprint(p)
        cap = _declared_max_attempts(p)
        caps[fp] = min(caps.get(fp, cap), cap)
        if _valid_event(st, "auto_unblocked") is not None:
            counts[fp] = counts.get(fp, 0) + 1
    return counts, caps


def queue(events, checkins=(), now=None, limit=None,
          include_snoozed=False):
    """Ranked pending human decisions with cost-of-delay explain.

    Hard filters first: validly decided/terminal, expired (silence !=
    consent), class=auto that passes allowlist validation (a refused
    auto -- e.g. a gate disguised as auto -- surfaces as a gate, never
    hides). Unknown class/event and invalid/forged-looking terminal
    rows fail toward the human. needs_human lanes are surfaced as
    synthesized gate items unless covered by a pending, unexpired
    proposal for the same question (an expired/decided proposal or a
    different question never hides a live ask; a human-snoozed
    proposal still covers, since the human deferred that exact ask).
    Snoozed items are deferred out of the queue until snooze_until
    (include_snoozed=True shows them); ack/claim never hide.
    Score = DECISIONS.md rank score (self-reported
    inputs capped to [0, 1]) + capped cost-of-delay bonus, hard
    ceiling SCORE_CAP. A proposal without evidence or a near-term
    expiry is demoted below every evidenced, expiring proposal and
    its score is scaled by DEMOTION_FACTOR; duplicate proposals
    (same question/scope/options, new ids) collapse to one slot.
    Items carry proposal/scope/question hashes so the human surface
    can pass them back to act as expected hashes.
    """
    now = _coerce_now(now)
    limit = _check_limit(limit)
    lanes = latest_lanes(checkins)
    down = downstream_counts(lanes)
    state = decision_state(events)
    fp_counts, fp_caps = _fingerprint_stats(state)
    items, covered = [], {}
    for did, st in state.items():
        p = st["proposal"]
        if p is None:
            continue
        if st["phase"] != "proposed":
            continue  # validly terminal; invalid rows never settle it
        cls = p.get("class") if p.get("class") in ("gate", "choice", "auto") \
            else "gate"  # unknown class -> gate
        expires = _num(p, "expires_ts")
        if expires is not None and now >= expires:
            continue  # expired: re-propose, never decide stale
        note = ""
        if cls == "auto":
            fp = action_fingerprint(p)
            ok, reasons = auto_unblock_check(
                p, now, verify=True,
                prior_attempts=fp_counts.get(fp, 0),
                attempt_cap=fp_caps.get(fp))
            if ok and not st["invalid"]:
                continue  # valid auto: executor lane, not human queue;
                # it does not cover a needs_human ask either -- if the
                # lane still says it needs a human, that surfaces
            if ok:
                cls = "gate"  # forged-looking rows surface, never silent
                note = "; AUTO WITH INVALID EVENTS, surfaced as gate"
            elif not ok:
                cls = "gate"  # refused auto surfaces; never hides a gate
                note = ("; AUTO REFUSED, surfaced as gate: "
                        + "; ".join(reasons))
        if st["invalid"]:
            note += (f"; {len(st['invalid'])} invalid/forged-looking "
                     f"event(s) ignored: "
                     + "; ".join(iv["reason"] for iv in st["invalid"][:3]))
        # Pending + unexpired + surfacing (or human-snoozed): covers a
        # needs_human ask for the same question on this lane, only.
        if p.get("agent") and p.get("lane"):
            covered.setdefault(f"{p['agent']}/{p['lane']}", set()).add(
                _norm_text(p.get("question")))
        snooze_until = _num(st["snooze"], "snooze_until") \
            if st["snooze"] else None
        if snooze_until and snooze_until > now and not include_snoozed:
            continue  # human deferred this exact ask; covered above
        items.append(_queue_item(did, p, cls, now, lanes, down, note=note,
                                 invalid=st["invalid"], handling=st))
    for k, r in lanes.items():
        if r.get("status") != "needs_human":
            continue
        ask = _checkin_ask(r, k)
        norm_ask = _norm_text(ask)
        # Covered only by the same question, however short or
        # symbolic the ask ("?", "n", "<$5?"): a different pending
        # proposal on the lane never hides a live needs_human ask.
        if norm_ask in covered.get(k, ()):
            continue
        if True:
            p = {"question": ask,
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
                                     lanes, down, synthesized=True,
                                     checkin=r))
    items = _dedupe_queue(items)
    items.sort(key=lambda x: (x["ranking_demoted"], -x["score"],
                              x["expires_ts"] or 2**62, x["ts"], x["id"]))
    for i, it in enumerate(items, 1):
        it["rank_position"] = i
    return items[:limit] if limit is not None else items


def _norm_text(v):
    """Question/scope normalisation for coverage and dedupe.
    Case/punctuation/whitespace fold, but < > $ % = - and \u2260
    survive as tokens in position: "<$5" != ">$5", "$5" != "5%",
    "<5" != "5", "-5" != "5" (the minus sign is meaning, not
    punctuation), "a \u2260 b" != "a = b". ASCII "!=" folds to
    \u2260 and the unicode minus/hyphen to "-", so spelling variants
    of the same sign still match. Symbol-only asks keep their
    symbol ("<" != ">"); a bare "?" normalises to "" and so is
    covered only by a proposal whose question also normalises to
    "" -- never by a different question."""
    if not isinstance(v, str):
        return ""
    s = unicodedata.normalize("NFKC", v).casefold()\
        .replace("\u2264", " <= ").replace("\u2265", " >= ")\
        .replace("!=", " \u2260 ")\
        .replace("\u2212", "-").replace("\u2010", "-")
    s = re.sub(r"([<>$%=\-\u2260])", r" \1 ", s)
    s = re.sub(r"(?:[^\w<>$%=\-\u2260]|_)+", " ", s)
    return " ".join(s.split())


def _checkin_ask(r, lane):
    """The needs_human ask text for a check-in row: question, else
    note, stripped; a missing/whitespace-only ask falls back to
    "<lane> needs a human" (never a blank question a card cannot
    record). Queue and propose-from-checkin share this so the card's
    question hash matches what gets recorded."""
    for field in ("question", "note"):
        v = r.get(field) if isinstance(r, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    return f"{lane} needs a human"


def _score(inputs, cod, demoted):
    base = 100 * (0.35 * inputs["blast"] + 0.25 * inputs["urgency"]
                  + 0.20 * inputs["age"] + 0.20 * inputs["value"])
    bonus = 25 * cod / (cod + 50) if cod else 0.0
    score = min(base + bonus, SCORE_CAP)
    return score * DEMOTION_FACTOR if demoted else score


def _dedupe_queue(items):
    """Collapse spam copies: same normalized question + scope +
    option keys under different ids is one decision, one slot.
    The representative is the least-demoted, then gate-class, then
    earliest copy; copies are named on it and claimed rank/cost of a
    copy never boosts its score. But lane/expiry/urgency of copies
    are not hidden: duplicate lanes are listed, the representative
    carries the earliest expiry, and deadline-derived urgency (never
    claimed urgency) of the most urgent copy floors its urgency --
    a calm copy cannot bury an overdue copy of the same decision.
    Distinct scope or options stay distinct decisions."""
    groups, order = {}, []
    for it in items:
        opts = tuple(sorted(
            (_norm_text(o.get("key")), _norm_text(o.get("label")),
             _norm_text(o.get("consequence")))
            for o in it["options"] if isinstance(o, dict))) \
            if isinstance(it["options"], list) else ()
        key = (_norm_text(it["question"]), _norm_text(it["scope"]), opts)
        if not key[0]:
            key = ("", it["id"], ())  # blank questions never merge
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(it)
    out = []
    for key in order:
        group = groups[key]
        group.sort(key=lambda x: (x["ranking_demoted"],
                                  {"gate": 0, "choice": 1}.get(
                                      x["class"], 2),
                                  x["ts"], x["id"]))
        rep, dupes = group[0], group[1:]
        rep["duplicate_count"] = len(dupes)
        rep["duplicate_ids"] = [d["id"] for d in dupes[:20]]
        lanes_of = sorted({f"{d['agent']}/{d['lane']}" for d in group
                           if d.get("agent") and d.get("lane")})
        rep["duplicate_lanes"] = lanes_of
        expiries = [d["expires_ts"] for d in group if d["expires_ts"]]
        rep["earliest_expires_ts"] = min(expiries) if expiries else None
        deadline_urgency = max(
            (d.get("deadline_urgency") or 0.0 for d in group), default=0.0)
        rep["duplicate_deadline_urgency"] = round(deadline_urgency, 4)
        if dupes:
            if rep["earliest_expires_ts"] and (
                    not rep["expires_ts"]
                    or rep["earliest_expires_ts"] < rep["expires_ts"]):
                rep["expires_ts"] = rep["earliest_expires_ts"]
            if deadline_urgency > rep["rank"]["urgency"]:
                rep["rank"] = {**rep["rank"],
                               "urgency": round(deadline_urgency, 4)}
                rep["score"] = round(_score(
                    rep["rank"], rep["cost_of_delay_per_hour"],
                    rep["ranking_demoted"]), 2)
            rep["explain"] += (
                f"; {len(dupes)} duplicate proposal(s) deduped "
                f"(same question/scope/options): "
                + ", ".join(rep["duplicate_ids"])
                + (f"; lanes {', '.join(lanes_of)}" if lanes_of else "")
                + (f"; earliest expiry {rep['earliest_expires_ts']}"
                   if rep["earliest_expires_ts"] else "")
                + (f"; duplicate deadline urgency "
                   f"{deadline_urgency:.2f}"
                   if deadline_urgency else ""))
        out.append(rep)
    return out


def _queue_item(did, p, cls, now, lanes, down, synthesized=False,
                note="", invalid=(), handling=None, checkin=None):
    inputs = _rank_inputs(p, now, lanes, down)
    base = 100 * (0.35 * inputs["blast"] + 0.25 * inputs["urgency"]
                  + 0.20 * inputs["age"] + 0.20 * inputs["value"])
    key = f"{p['agent']}/{p['lane']}" if p.get("agent") and p.get("lane") \
        else None
    cod, cod_src, cod_reported, cod_capped = _cod_detail(
        p, down.get(key, 0) if key else 0)
    bonus = 25 * cod / (cod + 50) if cod else 0.0
    demotion = _demotion_reasons(p, now)
    score = _score(inputs, cod, bool(demotion))
    wait_h = max(0.0, (now - _ts(p, now)) / 3600)
    explain = (f"score {score:.1f} = rank {base:.1f} "
               f"(blast {inputs['blast']:.2f} urgency {inputs['urgency']:.2f} "
               f"age {inputs['age']:.2f} value {inputs['value']:.2f}; "
               f"self-reported, capped) "
               f"+ cost-of-delay bonus {bonus:.1f}; "
               f"delay costs ${cod:,.2f}/h ({cod_src}); "
               f"waiting {wait_h:.1f}h ~= ${cod * wait_h:,.2f} so far"
               + (f"; DEMOTED below evidenced/expiring items "
                  f"(score x{DEMOTION_FACTOR}): {'; '.join(demotion)}"
                  if demotion else "")
               + ("; synthesized from needs_human check-in; record it "
                  "first (propose --from-checkin), then act"
                  if synthesized else "") + note)
    expires = _num(p, "expires_ts")
    handling = handling or {}
    ack, claim, snooze = (handling.get("ack"), handling.get("claim"),
                          handling.get("snooze"))
    snooze_until = _num(snooze, "snooze_until") if snooze else None
    checkable = _checkable_evidence(p)
    return {"id": did, "class": cls,
            "question": p.get("question") if isinstance(
                p.get("question"), str) else "",
            "options": p.get("options") if isinstance(
                p.get("options"), list) else [],
            "scope": p.get("scope") if isinstance(p.get("scope"), str)
            else "",
            "evidence": _evidence_list(p),
            "evidence_checkable": bool(checkable),
            "checkable_evidence": checkable,
            "expires_ts": int(expires) if expires and expires > 0 else None,
            "deadline_ts": int(_num(p, "deadline_ts"))
                           if _num(p, "deadline_ts") else None,
            "deadline_urgency": round(_deadline_urgency(p, now) or 0.0, 4),
            "ts": _ts(p, now), "score": round(score, 2),
            "rank": inputs,
            "rank_source": "self-reported (capped to [0, 1]); "
                           "deadline/age floors applied",
            "ranking_demoted": bool(demotion),
            "demotion_reasons": demotion,
            "duplicate_count": 0, "duplicate_ids": [],
            "duplicate_lanes": [], "earliest_expires_ts": None,
            "duplicate_deadline_urgency": 0.0,
            "acknowledged": ack is not None,
            "acked_by": ack.get("actor") if ack else None,
            "ack_ts": _ts(ack) if ack else None,
            "claimed_by": claim.get("actor") if claim else None,
            "claim_until": int(_num(claim, "claim_until"))
                           if claim and _num(claim, "claim_until")
                           else None,
            "snoozed": bool(snooze_until and snooze_until > now),
            "snoozed_until": int(snooze_until) if snooze_until else None,
            "checkin_ts": _ts(checkin, now) if checkin else None,
            "propose_from_checkin": key if synthesized else None,
            "agent": p.get("agent") if isinstance(p.get("agent"), str)
            else None,
            "lane": p.get("lane") if isinstance(p.get("lane"), str)
            else None,
            "cost_of_delay_per_hour": cod,
            "cost_of_delay_reported_per_hour": cod_reported,
            "cost_of_delay_capped": cod_capped,
            "cost_of_delay_source": cod_src,
            "waiting_hours": round(wait_h, 3),
            "delay_cost_so_far": round(cod * wait_h, 2),
            "explain": explain, "synthesized": synthesized,
            **_binding(p),
            "invalid_events": [{"event": iv["event"],
                                "reason": iv["reason"]} for iv in invalid]}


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
def _safe_total(values):
    """Sum, or None if the total overflows to non-finite: an
    unrepresentable total is unknown, never inf/NaN in output (K8)."""
    if not values:
        return None
    try:
        return _finite_or_none(math.fsum(values))
    except OverflowError:
        return None


def budget(checkins, now=None):
    """Token/$/time burn from optional cumulative per-lane fields (latest
    row per lane, so history never double-counts). Absent data -> unknown
    (None), never zero dressed as fact. Negative, NaN, and infinite
    spent/budget claims are ignored as absent -- they never offset
    real lanes or fabricate a percentage (panel K8). A lane reporting
    both flat and nested forms counts once (flat wins)."""
    now = _coerce_now(now)
    lanes = latest_lanes(checkins)
    dims = {"tokens": (("spent_tokens", "tokens_used", "tokens"),
                       ("budget_tokens",)),
             "usd": (("spent_usd", "cost_usd", "usd_spent"), ("budget_usd",)),
             "seconds": (("elapsed_seconds", "spent_seconds", "time_seconds"),
                         ("budget_seconds",))}
    stamps = [t for r in checkins if 0 < (t := _ts(r)) <= now]
    first = min(stamps, default=None)
    window_h = max((now - first) / 3600, 1 / 60) \
        if first is not None and first < now else None
    out = {}
    for dim, (spent_f, budget_f) in dims.items():
        spent, caps = [], []
        for r in lanes.values():
            s = _nonneg_num(r, *spent_f)
            if s is None and isinstance(r.get("spent"), dict):
                s = _nonneg_num(r["spent"], dim)
            if s is not None:
                spent.append(s)
            cap = _nonneg_num(r, *budget_f)
            if cap is None and isinstance(r.get("budget"), dict):
                cap = _nonneg_num(r["budget"], dim)
            if cap is not None:
                caps.append(cap)
        s, cap = _safe_total(spent), _safe_total(caps)
        burn = _finite_or_none(s / window_h) \
            if s is not None and window_h else None
        pct = _finite_or_none(100 * s / cap) \
            if s is not None and cap else None
        hours = _finite_or_none((cap - s) / burn) \
            if burn and cap is not None and s is not None and cap > s \
            else None
        out[dim] = {
            "spent": s, "budget": cap,
            "remaining": _finite_or_none(cap - s)
                         if s is not None and cap is not None else None,
            "pct_used": round(pct, 1) if pct is not None else None,
            "burn_per_hour": round(burn, 4) if burn is not None else None,
            "hours_to_exhaust": round(hours, 2) if hours is not None
                else (0.0 if cap is not None and s is not None
                      and ((cap > 0 and s >= cap) or (cap == 0 and s > 0))
                      else None),
            "status": "unknown" if s is None or cap is None else
                      "over" if (cap == 0 and s > 0)
                      or (cap > 0 and s >= cap) else
                      "warn" if cap > 0 and s >= 0.8 * cap else "ok",
            "lanes_reporting": len(spent)}
    out["window_hours"] = round(window_h, 3) if window_h else None
    out["label"] = ("cumulative latest-per-lane; absent/invalid fields "
                    "= unknown")
    return out


# ---------------------------------------------------------------- digest
def digest(events, checkins=(), now=None, limit=5):
    """Exception-only digest. No exceptions -> '' (silence). Progress,
    completions and auto-unblocks never interrupt."""
    now = _coerce_now(now)
    limit = _check_limit(limit)
    if limit is None:
        limit = 5
    lanes = latest_lanes(checkins)
    lines = []
    items = queue(events, checkins, now)
    for it in items[:limit]:
        label = it["cost_of_delay_source"]
        lines.append(f"DECIDE [{it['class']}] {it['id']}: {it['question']} "
                     f"(${it['cost_of_delay_per_hour']:,.2f}/h delay, "
                     f"{label})"
                     + (f" [demoted: {'; '.join(it['demotion_reasons'])}]"
                        if it["ranking_demoted"] else ""))
    extra = len(items) - limit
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
            pct = b[dim]["pct_used"]
            lines.append(f"BUDGET {dim} {b[dim]['status']}: "
                         f"{b[dim]['spent']}/{b[dim]['budget']}"
                         + (f" ({pct}%)" if pct is not None else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- what-if
def what_if(events, checkins, did, choice=None, wait_hours=24, now=None):
    """Labelled read-only estimate. Runs on the log snapshot, executes
    nothing, expires with the proposal. wait_hours must be finite,
    non-negative, and within MAX_WAIT_HOURS: NaN/infinite/negative
    horizons are refused, never multiplied into a NaN estimate that
    would poison JSON output (panel K8)."""
    now = _coerce_now(now)
    if isinstance(wait_hours, bool) \
            or not isinstance(wait_hours, (int, float)) \
            or not math.isfinite(wait_hours) \
            or not 0 <= wait_hours <= MAX_WAIT_HOURS:
        raise DecisionError(
            f"wait_hours must be finite and within "
            f"[0, {MAX_WAIT_HOURS:g}], got {wait_hours!r}", 2)
    items = {i["id"]: i for i in queue(events, checkins, now,
                                       include_snoozed=True)}
    it = items.get(did)
    if it is None:
        raise DecisionError(f"no pending decision {did!r}", 4)
    options = [o for o in it["options"] if isinstance(o, dict)]
    opt = next((o for o in options if o.get("key") == choice), None) \
        if choice else next((o for o in options if o.get("default")),
                            None)
    if choice and opt is None:
        raise DecisionError(f"unknown option {choice!r} for {did}", 2)
    cod = it["cost_of_delay_per_hour"]
    delay = _finite_or_none(cod * wait_hours)
    if delay is None:  # unreachable under the caps; fail honest anyway
        raise DecisionError("delay estimate is not finite", 2)
    return {"id": did, "label": "ESTIMATE (not a measurement)",
            "choice": opt.get("key") if opt else None,
            "consequence": opt.get("consequence") if opt else None,
            "horizon_hours": wait_hours,
            "inputs": {"cost_of_delay_per_hour": cod,
                       "cost_of_delay_reported_per_hour":
                           it["cost_of_delay_reported_per_hour"],
                       "cost_of_delay_capped":
                           it["cost_of_delay_capped"],
                       "source": it["cost_of_delay_source"],
                       "rank": it["rank"],
                       "ranking_demoted": it["ranking_demoted"],
                       "demotion_reasons": it["demotion_reasons"]},
            "delay_cost_if_wait": round(delay, 2),
            "expires_ts": it["expires_ts"],
            "note": "read-only; cannot execute, reserve, send, or spend"}


# ---------------------------------------------------------------- auto-unblock
def _own_ids(p):
    own = {p.get("actor"), p.get("lane")}
    if p.get("agent") and p.get("lane"):
        own.add(f"{p['agent']}/{p['lane']}")
    return {x for x in own if isinstance(x, str) and x}


def _slug(v):
    return re.sub(r"[^a-z0-9]+", "-", v.casefold()).strip("-") \
        if isinstance(v, str) else ""


def _own_slugs(p, owner=None):
    """Namespace slugs that prove a temp/lock path is the proposer's
    own: the full actor slug, the agent/lane slug, the lane slug,
    and the declared owner's slug (a/x -> a-x, lane ask -> ask).
    The agent alone is too broad (shared by every lane) and the
    owner string alone proves nothing -- the slug must be in the
    path, or an owner file must name the owner (see below)."""
    slugs = {_slug(p.get("actor")), _slug(p.get("lane")),
             _slug(owner)}
    if p.get("agent") and p.get("lane"):
        slugs.add(_slug(f"{p['agent']}/{p['lane']}"))
    return {x for x in slugs if x}


def _path_has_slug(path, slugs):
    """True iff a slug's tokens appear consecutively in the path
    tokens: /tmp/a-x/scratch, /tmp/a/x/scratch, and
    /tmp/a-x-scratch.bin all carry slug a-x; /tmp/ax/ and
    /tmp/a/other/x do not."""
    tokens = _word_tokens(path.replace("/", " "))
    for slug in slugs:
        parts = slug.split("-")
        n = len(parts)
        if any(tokens[i:i + n] == parts
               for i in range(len(tokens) - n + 1)):
            return True
    return False


def _owner_file_reasons(path, own, field):
    """[] iff an owner file names one of the own ids: "<path>.owner"
    beside the file, or ".fleet-owner" in its directory, containing
    exactly an own id (actor / lane / agent/lane) on its first line.
    A symlink owner file proves nothing. The file must survive
    execution for receipt re-validation to keep passing -- delete
    the temp/lock, keep the owner file."""
    parent = os.path.dirname(os.path.abspath(path))
    candidates = [path + ".owner"]
    # A directory owner file claims its directory: never a shared
    # temp root or the filesystem root (that would claim every
    # lane's files there), only a directory of one's own.
    if parent != os.sep and parent not in _temp_roots():
        candidates.append(os.path.join(parent, ".fleet-owner"))
    present = []
    for cand in candidates:
        try:
            st = os.lstat(cand)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            present.append(f"{field} owner file {cand} is not a "
                           f"regular file (symlink owner file "
                           f"proves nothing)")
            continue
        if hasattr(os, "geteuid") \
                and st.st_uid not in (os.getuid(), os.geteuid()):
            present.append(f"{field} owner file {cand} owned by "
                           f"uid {st.st_uid}, not this user")
            continue
        try:
            with open(cand, encoding="utf-8", errors="strict") as fh:
                lines = fh.read(512).splitlines()
            named = lines[0].strip() if lines else ""
        except (OSError, UnicodeDecodeError) as e:
            present.append(f"{field} owner file {cand} "
                           f"unreadable: {e}")
            continue
        if named in own:
            return []
        present.append(f"{field} owner file {cand} names "
                       f"{named!r}, not the proposing lane "
                       f"{sorted(own)} (not own)")
    if present:
        return present
    return [f"{field} {path} carries no actor/lane slug in its path "
            f"and no owner file ({' or '.join(candidates)}) naming "
            f"the owner; an owner string matching the actor proves "
            f"nothing (own only)"]


def _own_path_reasons(p, path, owner, field):
    """Own-path proof for delete-own-temp / clear-stale-lock: slug
    in path (structural, re-checkable from the receipt alone) or a
    matching owner file on disk. Neither -> refused, both modes."""
    if _path_has_slug(path, _own_slugs(p, owner)):
        return []
    return _owner_file_reasons(path, _own_ids(p), field)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def _temp_roots():
    roots = []
    for r in (tempfile.gettempdir(), "/tmp", "/var/tmp", "/private/tmp"):
        for cand in (os.path.normpath(r), os.path.realpath(r)):
            if cand not in roots:
                roots.append(cand)
    return roots


def _under(path, root):
    path, root = os.path.normpath(path), os.path.normpath(root)
    return path == root or path.startswith(root + os.sep)


def _parent_symlink(path, stop_at=None):
    """First symlinked parent component of path, walking up to (but
    not including) stop_at, or to the filesystem root."""
    parent = os.path.dirname(os.path.abspath(path))
    stop = os.path.normpath(stop_at) if stop_at else os.sep
    while parent != stop and parent != os.sep:
        try:
            if stat.S_ISLNK(os.lstat(parent).st_mode):
                return parent
        except OSError:
            return None
        parent = os.path.dirname(parent)
    return None


def _stat_reasons(path, field, now, verify, min_age=None, own_uid=False):
    """Filesystem verification for delete-own-temp / clear-stale-lock.
    Structural mode (verify=False, receipt re-validation) refuses only
    provably-bad present state -- a symlink, a directory, a too-young
    lock -- and ignores a file recreated after `now` (the receipt
    time), since execution may have removed/recreated it. Verified
    mode (queue/executor) additionally requires the file to exist
    right now as an own regular file meeting the age floor."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return [f"{field} not verified: {path} does not exist"] \
            if verify else []
    except OSError as e:
        return [f"{field} not verified: cannot stat {path}: {e}"]
    if not verify and now is not None and st.st_mtime > now:
        return []  # recreated after the receipt; not this receipt's file
    reasons = []
    if stat.S_ISLNK(st.st_mode):
        reasons.append(f"{field} {path} is a symlink (refused: "
                       f"regular file only, no symlink)")
    elif not stat.S_ISREG(st.st_mode):
        reasons.append(f"{field} {path} is not a regular file")
    if verify and now is not None and st.st_mtime > now:
        reasons.append(f"{field} {path} is future-dated "
                       f"(mtime after now; age unverifiable)")
    if min_age is not None and now is not None \
            and now - st.st_mtime < min_age:
        reasons.append(
            f"{field} {path} age {max(0, int(now - st.st_mtime))}s "
            f"< stale_seconds {min_age:g} by stat mtime "
            f"(not stale yet)")
    if own_uid and hasattr(os, "geteuid") \
            and st.st_uid not in (os.getuid(), os.geteuid()):
        reasons.append(f"{field} {path} owned by uid {st.st_uid}, "
                       f"not this user (own temp only)")
    return reasons


def _read_target_reasons(target):
    """retry-idempotent-read target: internal, read-only, verified by
    shape. No external GET (any non-local host), no mutating GET
    (mutating verb in path/query, however encoded), no credentials,
    no file/other schemes. A method label alone proves nothing."""
    reasons = []
    decoded = target
    for _ in range(3):
        un = urllib.parse.unquote(decoded)
        if un == decoded:
            break
        decoded = un
    # CamelCase/concatenated/synonym verbs count: deleteUser,
    # approveAll, purge, reset, shutdown, transfer all mutate.
    hit = _mutating_hits(decoded)
    if hit:
        reasons.append(f"target names a mutating operation {hit} "
                       f"(mutating GET refused; read-only only)")
    if "://" in decoded:
        parts = urllib.parse.urlsplit(decoded)
        if parts.scheme not in ("http", "https"):
            reasons.append("target URL scheme is not http/https")
        host = (parts.hostname or "").casefold()
        local = host in ("localhost", "127.0.0.1", "::1") \
            or host.endswith((".local", ".internal"))
        if not local:
            reasons.append(f"target host {host or '?'} is external "
                           f"(no external GET auto-unblock)")
        if parts.username or parts.password:
            reasons.append("target URL carries credentials")
        if parts.fragment:
            reasons.append("target URL carries a fragment")
    elif decoded.startswith("//"):
        reasons.append("protocol-relative target is external "
                       "(no external GET auto-unblock)")
    else:
        m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", decoded)
        if m and m.group(1).casefold() not in (
                "read", "lane", "status", "check", "health"):
            reasons.append(f"target scheme {m.group(1)!r} is not an "
                           f"internal read reference")
        elif not m and not decoded.startswith("/") \
                and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*",
                                     decoded.split("?")[0]):
            reasons.append("target is not an internal read reference")
    if "?" in decoded:
        for k, _v in urllib.parse.parse_qsl(
                decoded.split("?", 1)[1], keep_blank_values=True):
            if k.casefold() in ("token", "password", "secret",
                                "api_key", "apikey", "auth",
                                "credential", "credentials"):
                reasons.append(f"target query carries credential "
                               f"parameter {k!r}")
    return reasons


def _action_params_reasons(p, action, now=None, verify=False):
    """Structured per-action validation: the receipt authorises exactly
    these params, so params are where blast radius is bounded. Unknown
    or missing keys refuse -- a novel variant is a human decision.
    verify=True (queue/executor path) additionally stats the
    filesystem targets; structural mode refuses provably-bad state."""
    params = p.get("action_params")
    if not isinstance(params, dict):
        return ["action_params missing/not an object (structured "
                "target required; free-text scope authorises nothing)"]
    spec = {
        "retry-idempotent-read": {"method", "target"},
        "requeue-failed-job": {"job_id", "idempotency_key", "inputs_hash"},
        "clear-stale-lock": {"lock_path", "owner", "stale_seconds"},
        "delete-own-temp": {"path", "owner"},
        "restart-own-worker": {"worker"},
    }[action]
    reasons = []
    if set(params) != spec:
        reasons.append(f"action_params keys {sorted(params)} != "
                       f"required {sorted(spec)} for {action}")
        return reasons
    own = _own_ids(p)

    def _clean_str(v, field, maxlen=512):
        if not isinstance(v, str) or not v or len(v) > maxlen \
                or any(c.isspace() or ord(c) < 32 for c in v):
            reasons.append(f"{field} must be a non-empty string "
                           f"without whitespace/control, <={maxlen} chars")
            return False
        return True

    if action == "retry-idempotent-read":
        if str(params["method"]).upper() not in ("GET", "HEAD"):
            reasons.append(f"method {params['method']!r} is not a "
                           f"read-only GET/HEAD")
        if _clean_str(params["target"], "target"):
            reasons += _read_target_reasons(params["target"])
    elif action == "requeue-failed-job":
        if not isinstance(params["job_id"], str) \
                or not NAME.match(params["job_id"]):
            reasons.append("job_id is not a plain identifier")
        _clean_str(params["idempotency_key"], "idempotency_key", 128)
        if not isinstance(params["inputs_hash"], str) \
                or not _HEX64.match(params["inputs_hash"]):
            reasons.append("inputs_hash must be sha256 hex (identical "
                           "inputs, bound)")
    elif action == "clear-stale-lock":
        lp = params["lock_path"]
        stale = params["stale_seconds"]
        stale_ok = isinstance(stale, (int, float)) \
            and not isinstance(stale, bool) and 60 <= stale <= 86400
        if _clean_str(lp, "lock_path"):
            if ".." in lp.split("/"):
                reasons.append("lock_path contains ..")
            if "lock" not in lp.rsplit("/", 1)[-1]:
                reasons.append("lock_path basename does not name a lock")
            # Verified by stat: an own regular lock file, no symlink
            # in the path, whose mtime age meets stale_seconds; and
            # own by slug-in-path or owner file, not by declaration.
            reasons += _stat_reasons(
                lp, "lock_path", now, verify,
                min_age=stale if stale_ok else None, own_uid=True)
            reasons += _own_path_reasons(p, lp, params["owner"],
                                         "lock_path")
            lp_abs = os.path.abspath(lp)
            stop = next((r for r in _temp_roots()
                         if _under(lp_abs, r)), None)
            link = _parent_symlink(lp, stop_at=stop)
            if link:
                reasons.append(f"lock_path parent {link} is a symlink")
        if params["owner"] not in own:
            reasons.append(f"lock owner {params['owner']!r} is not the "
                           f"proposing lane {sorted(own)} (own locks only)")
        if not stale_ok:
            reasons.append("stale_seconds must be within [60, 86400]")
    elif action == "delete-own-temp":
        path = params["path"]
        if _clean_str(path, "path"):
            segs = [x for x in path.split("/") if x not in ("", ".")]
            if ".." in segs:
                reasons.append("path contains ..")
            if os.path.isabs(path):
                resolved = os.path.normpath(path)
                root = next((r for r in _temp_roots()
                             if _under(resolved, r)
                             and resolved != r), None)
                if root is None:
                    reasons.append(
                        "path is not a file under the system temp "
                        "directory (own temp only; a tmp segment "
                        "elsewhere does not qualify)")
            elif segs and segs[0] in ("tmp", "temp", "scratch", ".tmp") \
                    and len(segs) >= 2:
                root = os.path.join(os.getcwd(), segs[0])
                resolved = os.path.normpath(
                    os.path.join(os.getcwd(), path))
                if not _under(resolved, root):
                    reasons.append("path escapes its temp directory")
            else:
                root, resolved = None, path
                reasons.append("path is not a file under a "
                               "tmp/temp/scratch directory (own temp only)")
            if root is not None and ".." not in segs:
                # Verified by stat: own regular file, no symlink
                # (final component or any parent below the temp root).
                reasons += _stat_reasons(resolved, "path", now, verify,
                                         own_uid=True)
                link = _parent_symlink(resolved, stop_at=root)
                if link:
                    reasons.append(f"path parent {link} is a symlink")
                if verify and os.path.lexists(resolved) \
                        and not any(_under(os.path.realpath(resolved), r)
                                    for r in _temp_roots() + [root]):
                    reasons.append("path resolves outside the temp "
                                   "directory (symlink escape)")
            # Own by slug-in-path or owner file, not by declaration:
            # any lane can write owner == its own actor string.
            reasons += _own_path_reasons(p, path, params["owner"],
                                         "path")
        if params["owner"] not in own:
            reasons.append(f"temp owner {params['owner']!r} is not the "
                           f"proposing lane {sorted(own)} (own temp only)")
    elif action == "restart-own-worker":
        if params["worker"] not in own:
            reasons.append(f"worker {params['worker']!r} is not the "
                           f"proposing lane {sorted(own)} (own worker only)")
    return reasons


def auto_unblock_check(p, now, verify=False, prior_attempts=None,
                       attempt_cap=None):
    """(ok, reasons) -- every allowlist condition, fail toward human.
    Explicit declarations required: absence of reversible/idempotent/
    outward evidence is a refusal, not a pass. verify=True stats the
    filesystem params (queue/executor path); structural mode is for
    receipt re-validation. prior_attempts/attempt_cap enforce the
    global per-fingerprint attempt cap when the caller has the log."""
    reasons = []
    action = p.get("action") or p.get("auto_action")
    if p.get("class") != "auto":
        reasons.append(f"class {p.get('class')!r} is not auto")
    if action not in AUTO_ALLOWLIST:
        reasons.append(f"action {action!r} not on allowlist "
                       f"{sorted(AUTO_ALLOWLIST)}")
    else:
        reasons += _action_params_reasons(p, action, now=now,
                                          verify=verify)
    if not isinstance(p.get("actor"), str) or not p["actor"]:
        reasons.append("proposer actor missing")
    if not isinstance(p.get("question"), str) or not p["question"].strip():
        reasons.append("question missing")
    if not isinstance(p.get("scope"), str) or not p["scope"].strip():
        reasons.append("scope missing")
    if p.get("reversible") is not True:
        reasons.append("reversible is not explicitly true")
    if p.get("outward") is not False:
        reasons.append("outward is not explicitly false")
    if p.get("idempotent") is not True:
        reasons.append("idempotent is not explicitly true")
    evidence = p.get("evidence")
    if not isinstance(evidence, list) or not evidence \
            or not all(isinstance(e, str) and e for e in evidence):
        reasons.append("evidence must be a non-empty list of strings")
    elif not _checkable_evidence(p):
        reasons.append("evidence not checkable (no reference a human "
                       "can re-check)")
    text = " ".join(_word_tokens(" ".join(_strings(
        [p.get("question"), p.get("scope"), p.get("options"),
         p.get("evidence"), p.get("action_params")]))))
    hit = sorted(set(_GATE_RE.findall(text)))
    if hit:
        reasons.append(f"gate words in question/scope/options/evidence/"
                       f"action_params: {hit}")
    expires = _num(p, "expires_ts")
    if expires is None:
        reasons.append("expires_ts missing (no standing auto authorisation)")
    elif now >= expires:
        reasons.append("expired")
    elif expires - now > AUTO_MAX_EXPIRY_SECONDS:
        reasons.append("expires_ts more than 7d out "
                       "(auto expiry cap 7d; no standing authorisation)")
    ts = _num(p, "ts")
    if ts is not None and ts > now + 300:
        reasons.append("future-dated proposal")
    if ts is not None and expires is not None \
            and expires - ts > AUTO_MAX_EXPIRY_SECONDS:
        reasons.append("expiry window from proposal ts exceeds 7d "
                       "(auto expiry cap 7d)")
    attempt, max_attempts = p.get("attempt", 1), p.get("max_attempts", 3)
    attempt_ok = all(isinstance(x, int) and not isinstance(x, bool)
                     for x in (attempt, max_attempts)) \
        and 1 <= attempt <= max_attempts <= 10
    if not attempt_ok:
        reasons.append(f"attempt/max_attempts {attempt!r}/"
                       f"{max_attempts!r} outside 1<=attempt<=max<=10")
    elif prior_attempts is not None:
        cap = attempt_cap if isinstance(attempt_cap, int) \
            and not isinstance(attempt_cap, bool) else max_attempts
        cap = min(cap, max_attempts, 10)
        if prior_attempts >= cap:
            reasons.append(
                f"global attempt cap reached for this action "
                f"fingerprint: {prior_attempts} prior receipt(s) "
                f">= cap {cap} (new proposal ids do not reset it)")
        elif attempt != prior_attempts + 1:
            reasons.append(
                f"attempt {attempt} != prior global receipts + 1 "
                f"({prior_attempts + 1}) for this action fingerprint "
                f"(attempts are counted globally, not per id)")
    return (not reasons), reasons


def _receipt_id(p):
    action = p.get("action") or p.get("auto_action")
    return (f"{p.get('id')}:{action}:{p.get('attempt', 1)}:"
            f"{proposal_hash(p)[:16]}")


def _receipt_invalid_reason(p, row, prior_attempts=None,
                            attempt_cap=None):
    """Re-validate an auto_unblocked row against its proposal. Only
    receipts the executor path could have minted -- bound hashes,
    policy actor, executor via, deterministic receipt_id, exact undo,
    identical action_params, proposal passing allowlist validation at
    receipt time -- settle a decision. Anything else is forged-looking
    and ignored (trusted-host limit: a byte-perfect forgery by a raw
    log writer is indistinguishable; see module docstring)."""
    action = row.get("action")
    if action not in AUTO_ALLOWLIST:
        return f"auto_unblocked action {action!r} not on allowlist"
    if action != (p.get("action") or p.get("auto_action")):
        return "auto_unblocked action != proposed action"
    if row.get("actor") != f"policy:{action}":
        return "auto_unblocked actor is not the allowlist policy"
    if row.get("via") != EXECUTOR_VIA:
        return "auto_unblocked not minted by the allowlist executor path"
    if row.get("receipt_id") != _receipt_id(p):
        return "auto_unblocked receipt_id mismatch"
    if row.get("undo") != AUTO_ALLOWLIST[action]:
        return "auto_unblocked undo mismatch"
    if row.get("action_params") != p.get("action_params"):
        return "auto_unblocked action_params != proposed action_params"
    ts = _num(row, "ts")
    if ts is None:
        return "auto_unblocked ts missing"
    # Structural re-validation only: the verified filesystem state
    # (temp file, lock) may legitimately be gone/recreated after
    # execution. The global attempt count still applies.
    ok, reasons = auto_unblock_check(
        p, int(ts), prior_attempts=prior_attempts,
        attempt_cap=attempt_cap)
    if not ok:
        return "auto_unblocked proposal fails allowlist validation: " \
            + "; ".join(reasons)
    return None


def _is_human_actor(actor):
    """Allowlisted human actor shapes only: "human" or
    "human:<surface>" with a plain surface slug. "human:",
    "human:lane/x", and every policy:* actor are not human -- in
    particular no policy actor may ack/claim/snooze a gate away.
    fullmatch, not match: "$" alone lets "human\n" / "human:cam\n"
    through as human."""
    return isinstance(actor, str) \
        and _HUMAN_ACTOR_RE.fullmatch(actor) is not None


def _event_invalid_reason(st, r):
    """None iff r is a valid transition from st. See decision_state."""
    ev = r.get("event")
    if ev == "proposed":
        if st["proposal"] is None:
            return None
        p = st["proposal"]
        if r.get("question") == p.get("question") \
                and r.get("scope") == p.get("scope"):
            return "duplicate proposal ignored (first proposal wins)"
        return ("duplicate proposal with different question/scope "
                "ignored: cannot resurrect or re-scope "
                f"{r.get('id')!r} (first proposal wins)")
    if ev not in KNOWN_EVENTS:
        return f"unknown event {ev!r} ignored (fail toward human)"
    p = st["proposal"]
    if p is None:
        return f"{ev} without a prior proposal ignored"
    reason = _binding_reason(p, r)
    if reason:
        return reason + "; ignored, decision stays pending"
    phase = st["phase"]
    if ev in HANDLING_EVENTS:
        if phase != "proposed":
            return f"{ev} after terminal {phase} ignored (absorbing)"
        if not _is_human_actor(r.get("actor")):
            return f"{ev} actor is not human (a lane cannot ack/" \
                   f"claim/snooze its own gate)"
        ts = _num(r, "ts")
        if ts is None:
            return f"{ev} without ts ignored"
        if _num(p, "ts") is not None and ts < _num(p, "ts"):
            return f"{ev} before proposal ts ignored"
        expires = _num(p, "expires_ts")
        if expires is not None and ts >= expires:
            return f"{ev} at/after expiry ignored"
        if ev == "snoozed":
            until = _num(r, "snooze_until")
            if until is None or not ts <= until \
                    <= ts + MAX_SNOOZE_SECONDS:
                return "snoozed snooze_until outside [ts, ts+7d] ignored"
        if ev == "claimed":
            until = _num(r, "claim_until")
            if until is not None and not ts < until \
                    <= ts + MAX_CLAIM_SECONDS:
                return "claimed claim_until outside (ts, ts+7d] ignored"
        return None
    if ev in ("decided", "rejected", "expired", "auto_unblocked"):
        if phase != "proposed":
            return f"{ev} after terminal {phase} ignored (absorbing)"
    elif ev == "superseded":
        if phase == "auto_unblocked":
            receipt = _valid_event(st, "auto_unblocked")
            if r.get("undo_of") != receipt.get("receipt_id"):
                return "superseded undo does not name the live receipt"
        elif phase != "proposed":
            return f"superseded after terminal {phase} ignored (absorbing)"
    elif ev in ("executed", "verified"):
        # After an auto-unblock, only the executor actor bound to the
        # live receipt may report execution/verification. A forged
        # executed row (lane actor, no/wrong receipt binding) is
        # invalid and cannot block undo of the receipt.
        receipt = _valid_event(st, "auto_unblocked")
        if receipt is not None and phase in (
                "auto_unblocked", "executed", "verified"):
            action = receipt.get("action")
            if r.get("actor") != f"policy:{action}" \
                    or r.get("via") != EXECUTOR_VIA \
                    or r.get("receipt_id") != receipt.get("receipt_id"):
                return (f"{ev} after auto_unblocked is not bound to "
                        f"the live receipt by the executor actor "
                        f"(policy:{action} + via + receipt_id); "
                        f"ignored, undo remains available")
        if ev == "executed":
            if phase not in ("decided", "auto_unblocked"):
                return f"executed from {phase} ignored"
            if not isinstance(r.get("idempotency_key"), str) \
                    or not r["idempotency_key"]:
                return "executed without idempotency_key ignored"
            if "result" not in r:
                return "executed without result ignored"
        else:
            if phase not in ("decided", "auto_unblocked", "executed"):
                return f"verified from {phase} ignored"
            if not isinstance(r.get("check"), str) or not r["check"]:
                return "verified without check ignored"
    if ev == "decided":
        keys = [o.get("key") for o in p.get("options") or []
                if isinstance(o, dict)]
        if r.get("choice") not in keys:
            return f"decided choice {r.get('choice')!r} not in options"
        if not _is_human_actor(r.get("actor")):
            return "decided actor is not human (lane cannot approve itself)"
        if not isinstance(r.get("via"), str) or not r["via"]:
            return "decided without via ignored"
        expires, ts = _num(p, "expires_ts"), _num(r, "ts")
        if expires is not None and ts is not None and ts >= expires:
            return "decided at/after expiry ignored (silence != consent)"
    elif ev in ("rejected", "superseded"):
        if not _is_human_actor(r.get("actor")):
            return f"{ev} actor is not human"
    elif ev == "expired":
        # Allowlist, not prefix: only a human or policy:expiry may
        # record expiry, and only at/after expires_ts. Any other
        # policy:* actor (policy:whatever a lane invents), or an
        # expiry stamped before the deadline, is ignored and the
        # gate stays pending -- expiry must not hide a live ask.
        if not (_is_human_actor(r.get("actor"))
                or r.get("actor") in EXPIRY_POLICY_ACTORS):
            return ("expired actor is not human or the allowlisted "
                    "policy:expiry actor")
        expires, ts = _num(p, "expires_ts"), _num(r, "ts")
        if expires is None:
            return "expired without expires_ts ignored (no deadline, "                   "nothing to expire)"
        if ts is None or ts < expires \
                or (_num(p, "ts") is not None and ts < _num(p, "ts")):
            return ("expired before expires_ts ignored (silence is "
                    "not consent and the deadline has not passed)")
    elif ev == "auto_unblocked":
        return _receipt_invalid_reason(
            p, r, prior_attempts=st.get("prior_auto_receipts", 0),
            attempt_cap=st.get("auto_attempt_cap"))
    return None


def auto_unblock(path, now=None, apply=False):
    """Allowlist executor path. Dry-run by default (writes nothing).
    --apply re-validates every candidate against fresh state under
    the append lock and appends hash-bound auto_unblocked receipts
    (idempotent: already-settled ids are not candidates). Recording
    the receipt is all this module does -- the fleet executes the
    allowlisted action itself, with exactly the validated params."""
    now = int(time.time()) if now is None else int(now)

    def candidates(events):
        state = decision_state(events)
        fp_counts, fp_caps = _fingerprint_stats(state)
        out = []
        for did, st in state.items():
            p = st["proposal"]
            if p is None or st["phase"] != "proposed":
                continue
            if p.get("class") != "auto" and not (p.get("action")
                                                 or p.get("auto_action")):
                continue
            fp = action_fingerprint(p)
            prior = fp_counts.get(fp, 0)
            ok, reasons = auto_unblock_check(
                p, now, verify=True, prior_attempts=prior,
                attempt_cap=fp_caps.get(fp))
            snooze_until = _num(st["snooze"], "snooze_until") \
                if st["snooze"] else None
            if snooze_until and snooze_until > now:
                ok = False
                reasons = reasons + [
                    f"snoozed by a human until {int(snooze_until)}; "
                    f"executor defers"]
            if ok:
                # Count this batch's receipts too: duplicate pending
                # copies in one apply cannot each spend attempt N.
                fp_counts[fp] = prior + 1
            action = p.get("action") or p.get("auto_action")
            out.append((p, {"id": did, "action": action, "ok": ok,
                            "reasons": reasons,
                            "undo": AUTO_ALLOWLIST.get(action),
                            "mode": "apply" if apply else "dry-run",
                            "receipt_id": _receipt_id(p),
                            "action_fingerprint": fp,
                            "prior_attempts": prior,
                            "attempt_cap": fp_caps.get(fp),
                            **_binding(p)}))
        return out

    if not apply:
        return [rec for _, rec in candidates(read_rows(path))]

    def builder(events):
        rows, receipts = [], []
        for p, rec in candidates(events):
            receipts.append(rec)
            if rec["ok"]:
                action = rec["action"]
                rows.append({
                    "v": 1, "id": rec["id"], "event": "auto_unblocked",
                    "ts": now, "actor": f"policy:{action}",
                    "action": action,
                    "action_params": p.get("action_params"),
                    "receipt_id": rec["receipt_id"],
                    "undo": AUTO_ALLOWLIST[action], "via": EXECUTOR_VIA,
                    **_binding(p),
                    "note": "allowlisted auto-unblock receipt; reversible"})

        def result(stored):
            by_id = {r["id"]: r for r in stored}
            for rec in receipts:
                if rec["id"] in by_id:
                    rec["hash"] = by_id[rec["id"]]["hash"]
            return receipts
        return rows, result

    return _transact(path, builder, privileged=True)


def undo_auto_unblock(path, did, actor="human", now=None):
    """Reverse an auto-unblock receipt by appending a bound superseding
    event (history is never edited). Idempotent: repeating the undo
    returns the recorded supersede and appends nothing. A forged
    executed/verified row is invalid in state derivation (only the
    executor actor bound to the live receipt counts), so it cannot
    block undo; a genuine executor-bound executed row does."""
    now = int(time.time()) if now is None else int(now)
    if not _is_human_actor(actor):
        raise DecisionError("undo actor must be human", 4)

    def builder(events):
        st = decision_state(events).get(did)
        if not st or st["proposal"] is None:
            raise DecisionError(f"unknown decision {did!r}", 4)
        receipt = _valid_event(st, "auto_unblocked")
        if st["phase"] == "superseded" and receipt is not None:
            undo = _valid_event(st, "superseded")
            if undo.get("undo_of") == receipt.get("receipt_id"):
                return [], undo  # idempotent repeat
        if st["phase"] != "auto_unblocked" or receipt is None:
            raise DecisionError(
                f"{did!r} has no live auto-unblock to undo", 4)
        return [{"v": 1, "id": did, "event": "superseded", "ts": now,
                 "actor": actor, "undo_of": receipt.get("receipt_id"),
                 **_binding(st["proposal"]),
                 "note": f"undo of {receipt.get('receipt_id', did)}: "
                         f"{receipt.get('undo', 'see receipt')}"}], \
            lambda stored: stored[0]

    return _transact(path, builder, privileged=True)


# ---------------------------------------------------------------- propose
def _validate_proposal(p, now):
    """Shape-check a proposal before recording it. Returns a clean
    copy; refuses anything act/auto-unblock could not later bind."""
    if not isinstance(p, dict):
        raise DecisionError("proposal must be an object", 2)
    p = dict(p)
    did = p.get("id")
    if not isinstance(did, str) or not did or len(did) > 200 \
            or any(c.isspace() or ord(c) < 32 for c in did):
        raise DecisionError(f"proposal id {did!r} must be a non-empty "
                            f"string without whitespace/control", 2)
    for field in ("question", "scope"):
        if not isinstance(p.get(field), str) or not p[field].strip():
            raise DecisionError(f"proposal {field} missing", 2)
    options = p.get("options")
    if not isinstance(options, list) or not options:
        raise DecisionError("proposal options must be a non-empty list", 2)
    keys = []
    clean_options = []
    for o in options:
        if not isinstance(o, dict) or not isinstance(o.get("key"), str) \
                or not o["key"] or any(c.isspace() for c in o["key"]):
            raise DecisionError(f"option {o!r} needs a plain key", 2)
        if o["key"] in keys:
            raise DecisionError(f"duplicate option key {o['key']!r}", 2)
        keys.append(o["key"])
        clean_options.append({
            "key": o["key"],
            "label": o.get("label") if isinstance(o.get("label"), str)
                     and o["label"] else o["key"],
            "consequence": o.get("consequence")
                           if isinstance(o.get("consequence"), str)
                           else "",
            **({"default": True} if o.get("default") else {})})
    p["options"] = clean_options
    cls = p.get("class", "gate")
    if cls not in ("gate", "choice", "auto"):
        raise DecisionError(f"proposal class {cls!r} not in "
                            f"gate/choice/auto", 2)
    p["class"] = cls
    if not isinstance(p.get("actor"), str) or not p["actor"]:
        p["actor"] = (f"{p['agent']}/{p['lane']}"
                      if p.get("agent") and p.get("lane") else "human")
    evidence = p.get("evidence", [])
    if not isinstance(evidence, list) \
            or not all(isinstance(e, str) for e in evidence):
        raise DecisionError("proposal evidence must be a list of "
                            "strings", 2)
    for field in ("expires_ts", "deadline_ts", "ts"):
        if field in p and p[field] is not None \
                and _num(p, field) is None:
            raise DecisionError(f"proposal {field} must be epoch "
                                f"seconds", 2)
    for field in ("agent", "lane"):
        if field in p and p[field] is not None \
                and not isinstance(p[field], str):
            raise DecisionError(f"proposal {field} must be a string", 2)
    expires = _num(p, "expires_ts")
    if expires is not None and now >= expires:
        raise DecisionError("proposal already expired; do not record "
                            "a stale ask", 4)
    p.update({"v": 1, "event": "proposed",
              "ts": int(_num(p, "ts") or now)})
    for k in ("hash", "prev_hash", "proposal_hash", "scope_hash",
              "question_hash", "receipt_id", "undo", "undo_of", "via"):
        p.pop(k, None)
    return p


def _same_proposal(a, b):
    fields = ("question", "scope", "options", "agent", "lane", "class")
    return all(a.get(f) == b.get(f) for f in fields)


def propose(path, proposal, now=None):
    """Record a proposal (the propose CLI). Idempotent for the exact
    same id+question+scope+options+lane: returns the recorded
    proposal and appends nothing, so a card's propose-then-act chain
    is safe to re-run. A different question/scope under an existing
    id is refused (first proposal wins, never re-scoped)."""
    now = _coerce_now(now)
    p = _validate_proposal(proposal, now)

    def builder(events):
        st = decision_state(events).get(p["id"])
        if st is not None and st["proposal"] is not None:
            if _same_proposal(st["proposal"], p):
                return [], st["proposal"]
            raise DecisionError(
                f"{p['id']!r} already proposed with a different "
                f"question/scope; refusing to re-scope", 4)
        return [p], lambda stored: stored[0]

    return _transact(path, builder)


def propose_from_checkin(path, checkins, lane, now=None,
                         expected_question_hash=None):
    """Record the synthesized needs_human ask for agent/lane as a
    real proposal, so act can settle it. The question is read from
    the latest check-in at record time and, when the card passes
    expected_question_hash, must still match what the human saw.
    Re-asking the same lane later (new check-in ts) mints a versioned
    id (checkin:agent/lane#2, ...) instead of resurrecting the old
    decided proposal; re-running for the same check-in is idempotent.
    checkins may be a path or a list of rows."""
    now = _coerce_now(now)
    rows = read_rows(checkins) if isinstance(checkins, str) else checkins
    r = latest_lanes(rows).get(lane)
    if r is None or r.get("status") != "needs_human":
        raise DecisionError(
            f"{lane!r} is not currently needs_human; nothing to "
            f"record", 4)
    question = _checkin_ask(r, lane)
    if expected_question_hash is not None \
            and expected_question_hash != question_hash(question):
        raise DecisionError(
            f"{lane!r} ask changed since the card was shown "
            f"(question hash mismatch); re-read the queue, do not "
            f"decide an unseen question", 4)
    checkin_ts = _ts(r, now)
    expires = _num(r, "expires_ts")
    if expires is None or expires <= now:
        expires = now + 86400
    base = {
        "question": question,
        "scope": f"check-in ask from {lane}; recorded from "
                 f"needs_human check-in",
        "options": [{"key": "done", "label": "Handled",
                     "consequence": "lane may proceed", "default": True},
                    {"key": "hold", "label": "Hold",
                     "consequence": "lane stays waiting"}],
        "class": "gate", "evidence": [f"checkin:{lane}"],
        "agent": r.get("agent"), "lane": r.get("lane"),
        "actor": lane, "expires_ts": int(expires),
        "synthesized_from_checkin": lane, "checkin_ts": checkin_ts}
    for f in ("cost_of_delay_per_hour", "deadline_ts", "value"):
        if f in r:
            base[f] = r[f]

    def builder(events):
        state = decision_state(events)
        for st in state.values():
            p0 = st["proposal"]
            if p0 is not None \
                    and p0.get("synthesized_from_checkin") == lane \
                    and p0.get("checkin_ts") == checkin_ts \
                    and p0.get("question") == question:
                return [], p0  # same check-in: idempotent
        did = f"checkin:{lane}"
        n = 2
        while did in state and state[did]["proposal"] is not None:
            did = f"checkin:{lane}#{n}"
            n += 1
        p = _validate_proposal({**base, "id": did}, now)
        return [p], lambda stored: stored[0]

    return _transact(path, builder)


# ------------------------------------------------------- ack/claim/snooze
def _handling(path, did, event, actor, now, extra, idempotent=None):
    if not _is_human_actor(actor):
        raise DecisionError(
            f"{event} actor must be human (a lane cannot ack/claim/"
            f"snooze its own gate)", 4)

    def builder(events):
        st = decision_state(events).get(did)
        if not st or st["proposal"] is None:
            raise DecisionError(f"unknown decision {did!r}", 4)
        if idempotent is not None:
            existing = idempotent(st)
            if existing is not None:
                return [], existing
        if st["phase"] != "proposed":
            raise DecisionError(f"{did!r} already {st['phase']}", 4)
        expires = _num(st["proposal"], "expires_ts")
        if expires is not None and now >= expires:
            raise DecisionError(f"{did!r} expired; re-propose", 4)
        return [{"v": 1, "id": did, "event": event, "ts": now,
                 "actor": actor, **extra,
                 **_binding(st["proposal"])}], \
            lambda stored: stored[0]

    return _transact(path, builder, privileged=True)


def ack_decision(path, did, actor="human", now=None, note=None):
    """Acknowledge a pending decision. Never hides it; the first ack
    is the MTTA ack and repeats are idempotent."""
    now = _coerce_now(now)
    extra = {"note": note} if note else {}
    return _handling(path, did, "acknowledged", actor, now, extra,
                     idempotent=lambda st: st["ack"])


acknowledge = ack_decision


def claim_decision(path, did, actor="human", now=None, until=None,
                   hours=None):
    """Claim a pending decision for a human. Never hides it. An
    active claim by someone else refuses; the same actor re-claiming
    is idempotent. Claim expiry is capped at 7d."""
    now = _coerce_now(now)
    if until is None and hours is not None:
        until = now + int(hours * 3600)
    if until is not None and not now < until <= now + MAX_CLAIM_SECONDS:
        raise DecisionError("claim until must be within (now, now+7d]", 2)
    extra = {"claim_until": int(until)} if until else {}

    def idempotent(st):
        claim = st["claim"]
        if claim is None:
            return None
        claim_until = _num(claim, "claim_until")
        active = claim_until is None or claim_until > now
        if active and claim.get("actor") != actor:
            raise DecisionError(
                f"{did!r} already claimed by {claim.get('actor')!r}",
                4)
        return claim if active else None

    return _handling(path, did, "claimed", actor, now, extra,
                     idempotent=idempotent)


def snooze_decision(path, did, actor="human", now=None, until=None,
                    hours=None, reason=None, clear=False):
    """Snooze a pending decision until a capped time (default 1h,
    max 7d): the queue defers it, the log keeps it, expiry still
    applies. clear=True unsnoozes. Re-snoozing updates the time."""
    now = _coerce_now(now)
    if clear:
        until = now
    elif until is None:
        until = now + int((hours if hours is not None else 1) * 3600)
    if not now <= until <= now + MAX_SNOOZE_SECONDS:
        raise DecisionError("snooze until must be within "
                            "[now, now+7d]", 2)
    extra = {"snooze_until": int(until)}
    if reason:
        extra["reason"] = reason

    def idempotent(st):
        snooze = st["snooze"]
        if snooze is not None \
                and _num(snooze, "snooze_until") == until:
            return snooze
        return None

    return _handling(path, did, "snoozed", actor, now, extra,
                     idempotent=idempotent)


def mtta(events, now=None):
    """Mean/median time to acknowledge: proposal ts -> first valid
    ack ts, per decision. Unacked pending items are counted with
    their oldest age; absent acks report None, never zero."""
    now = _coerce_now(now)
    state = decision_state(events)
    durations, unacked_ages = [], []
    for st in state.values():
        p = st["proposal"]
        if p is None:
            continue
        if st["ack"] is not None:
            ack_ts, prop_ts = _ts(st["ack"]), _num(p, "ts")
            if prop_ts is not None and prop_ts <= ack_ts <= now:
                durations.append(ack_ts - prop_ts)
        elif st["phase"] == "proposed":
            expires = _num(p, "expires_ts")
            if expires is None or now < expires:
                unacked_ages.append(max(0, now - _ts(p, now)))
    durations.sort()
    n = len(durations)
    median = None
    if n:
        median = durations[n // 2] if n % 2 else \
            (durations[n // 2 - 1] + durations[n // 2]) / 2
    return {"acked": n,
            "mean_seconds": round(sum(durations) / n, 2) if n else None,
            "median_seconds": median,
            "min_seconds": durations[0] if n else None,
            "max_seconds": durations[-1] if n else None,
            "unacked_pending": len(unacked_ages),
            "oldest_unacked_seconds": max(unacked_ages)
                                      if unacked_ages else None,
            "label": "proposal ts to first ack ts; unacked pending "
                     "counted separately, never as zero"}


# ---------------------------------------------------------------- act
def act(path, did, action, choice=None, actor="human", now=None,
        redirect_to=None, question=None, scope=None,
        expected_scope_hash=None, expected_question_hash=None,
        expected_proposal_hash=None):
    """approve | reject | redirect a pending decision, hash-bound.

    The human surface passes the hashes from the card it displayed
    (queue items carry them); any mismatch with the proposal on
    record refuses -- a tap covers exactly the scope/question seen.
    Terminal acts are idempotent: repeating the same approve/reject/
    redirect returns the recorded row and appends nothing (no
    resurrect, no double-decide); a different act on a terminal id
    is refused. Validation re-runs on fresh state under the lock."""
    now = int(time.time()) if now is None else int(now)
    if action not in ("approve", "reject", "redirect"):
        raise DecisionError(f"bad action {action!r}", 2)
    if not _is_human_actor(actor):
        raise DecisionError(
            "act actor must be human (a lane cannot decide its own "
            "gate); the recording surface authenticates the human", 4)

    def builder(events):
        st = decision_state(events).get(did)
        if not st or st["proposal"] is None:
            raise DecisionError(f"unknown decision {did!r}", 4)
        p, phase = st["proposal"], st["phase"]
        binding = _binding(p)
        for label, expected, actual in (
                ("scope", expected_scope_hash, binding["scope_hash"]),
                ("question", expected_question_hash,
                 binding["question_hash"]),
                ("proposal", expected_proposal_hash,
                 binding["proposal_hash"])):
            if expected is not None and expected != actual:
                raise DecisionError(
                    f"{did!r} {label} hash mismatch: card showed "
                    f"{expected}, log holds {actual}; re-read the "
                    f"queue, do not decide a re-scoped question", 4)
        # terminal idempotency / absorbing check
        if phase != "proposed":
            decided = _valid_event(st, "decided")
            if action == "approve" and decided is not None:
                if choice is None or choice == decided.get("choice"):
                    return [], decided
                raise DecisionError(
                    f"{did!r} already decided {decided.get('choice')!r}; "
                    f"cannot re-decide {choice!r}", 4)
            if action == "reject" and phase == "rejected":
                return [], _valid_event(st, "rejected")
            if action == "redirect" and phase == "superseded":
                sup = _valid_event(st, "superseded")
                new_id = sup.get("redirected_to_id")
                new_st = decision_state(events).get(new_id or "")
                if new_st and new_st["proposal"] is not None:
                    np = new_st["proposal"]
                    if (question is None or question == np.get("question")) \
                            and (scope is None or scope == np.get("scope")) \
                            and (redirect_to is None
                                 or redirect_to == np.get("redirected_to")):
                        return [], np
                raise DecisionError(
                    f"{did!r} already redirected to {new_id!r} with "
                    f"different terms", 4)
            raise DecisionError(f"{did!r} already {phase}", 4)
        expires = _num(p, "expires_ts")
        if expires is not None and now >= expires:
            raise DecisionError(
                f"{did!r} expired; re-propose, do not decide", 4)
        if action == "approve":
            keys = [o.get("key") for o in p.get("options") or []
                    if isinstance(o, dict)]
            chosen = choice
            if chosen is None:
                chosen = next((o["key"] for o in p.get("options") or []
                               if isinstance(o, dict) and o.get("default")),
                              None)
            if chosen not in keys:
                raise DecisionError(
                    f"choice {chosen!r} not in options {keys}", 2)
            return [{"v": 1, "id": did, "event": "decided", "ts": now,
                     "actor": actor, "choice": chosen, **binding,
                     "via": "decision.py act approve"}], \
                lambda stored: stored[0]
        if action == "reject":
            return [{"v": 1, "id": did, "event": "rejected", "ts": now,
                     "actor": actor, **binding,
                     "note": "rejected; nothing executed"}], \
                lambda stored: stored[0]
        # redirect: supersede + re-propose atomically, new id from
        # fresh state under the lock
        n = 1 + sum(1 for e in events
                    if str(e.get("id", "")).startswith(did + "-r"))
        new_id = f"{did}-r{n}"
        new_p = {k: v for k, v in p.items()
                 if k not in ("hash", "prev_hash", "event", "ts", "actor",
                              "id", "proposal_hash", "scope_hash",
                              "question_hash", "receipt_id", "undo",
                              "undo_of", "via")}
        new_p.update({"v": 1, "id": new_id, "event": "proposed",
                      "ts": now, "actor": actor, "supersedes": did})
        if question:
            new_p["question"] = question
        if scope:
            new_p["scope"] = scope
        if (question or scope) and new_p.get("class") == "auto":
            new_p["class"] = "gate"  # re-scoped auto is a new human gate
        if redirect_to:
            new_p["redirected_to"] = redirect_to
        return [{"v": 1, "id": did, "event": "superseded", "ts": now,
                 "actor": actor, "supersedes": did,
                 "redirected_to_id": new_id, **binding,
                 "note": f"redirected to {new_id}"
                         + (f" ({redirect_to})" if redirect_to else "")},
                new_p], lambda stored: stored[1]

    return _transact(path, builder, privileged=True)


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
    target already working/done is skipped by next_assignments).
    Assignments are computed on fresh state under the append lock."""
    now = int(time.time()) if now is None else int(now)

    def builder(checkins):
        seq = max((int(_num(r, "seq") or 0) for r in checkins), default=0)
        rows = []
        for a in next_assignments(checkins, now):
            seq += 1
            rows.append({
                "agent": a["agent"], "lane": a["lane"], "status": "working",
                "note": f"auto-assigned: {a['reason']}", "ts": now,
                "seq": seq, "assigned_from": a["from"]})
        return rows, lambda stored: stored

    return _transact(checkins_path, builder)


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
    q.add_argument("--include-snoozed", action="store_true")
    pr = sub.add_parser("propose",
                        help="record a proposal (idempotent for the "
                             "exact same id/question/scope), or record "
                             "a needs_human check-in ask with "
                             "--from-checkin agent/lane")
    pr.add_argument("--id"); pr.add_argument("--question")
    pr.add_argument("--scope"); pr.add_argument("--agent")
    pr.add_argument("--lane"); pr.add_argument("--actor")
    pr.add_argument("--class", dest="cls", default="gate",
                    choices=("gate", "choice", "auto"))
    pr.add_argument("--option", action="append", default=[],
                    help="key|label|consequence (repeatable; first "
                         "is the default)")
    pr.add_argument("--evidence", action="append", default=[])
    pr.add_argument("--expires-ts", type=int)
    pr.add_argument("--expires-in", type=int,
                    help="seconds from now (default 86400)")
    pr.add_argument("--deadline-ts", type=int)
    pr.add_argument("--cost-of-delay-per-hour", type=float)
    pr.add_argument("--action")
    pr.add_argument("--action-params-json")
    pr.add_argument("--attempt", type=int)
    pr.add_argument("--max-attempts", type=int)
    pr.add_argument("--reversible", action="store_true")
    pr.add_argument("--idempotent", action="store_true")
    pr.add_argument("--outward", action="store_true",
                    help="declare outward (auto proposals must not)")
    pr.add_argument("--from-checkin", metavar="AGENT/LANE")
    pr.add_argument("--expect-question-hash")
    pr.add_argument("--print-id", action="store_true",
                    help="print only the recorded proposal id")
    for verb in ("ack", "claim", "snooze"):
        hp = sub.add_parser(verb)
        hp.add_argument("id"); hp.add_argument("--actor",
                                               default="human")
        if verb == "ack":
            hp.add_argument("--note")
        if verb == "claim":
            hp.add_argument("--until", type=int)
            hp.add_argument("--hours", type=float)
        if verb == "snooze":
            hp.add_argument("--until", type=int)
            hp.add_argument("--hours", type=float)
            hp.add_argument("--reason")
            hp.add_argument("--clear", action="store_true")
    sub.add_parser("mtta", help="mean/median time to acknowledge")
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
    ac.add_argument("--expect-scope-hash")
    ac.add_argument("--expect-question-hash")
    ac.add_argument("--expect-proposal-hash")
    wi = sub.add_parser("what-if"); wi.add_argument("id")
    wi.add_argument("--choice"); wi.add_argument("--wait-hours", type=float,
                                                 default=24)
    aud = sub.add_parser("audit")
    aud.add_argument("--anchor", help="anchor file (default: "
                     "<decisions>.anchor.json)")
    aud.add_argument("--expect-head", help="external anchor head hash")
    aud.add_argument("--expect-rows", type=int,
                     help="external anchor row count")
    aud.add_argument("--allow-unanchored", action="store_true",
                     help="chain-only audit (truncation/rewrite "
                          "undetectable); default fails closed")
    aud.add_argument("--write-anchor", action="store_true",
                     help="operator: anchor current head after review "
                          "(compare the printed external anchor first)")
    aud.add_argument("--print-anchor", action="store_true",
                     help="print only the external anchor line to "
                          "copy off-host")
    a = ap.parse_args(argv)
    now = a.now if a.now is not None else int(time.time())
    try:
        events, checkins = read_rows(a.decisions), read_rows(a.checkins)
        if a.cmd == "queue":
            items = queue(events, checkins, now, a.limit,
                          include_snoozed=a.include_snoozed)
            text = "\n".join(
                f"{i['rank_position']}. [{i['class']}] {i['id']}: "
                f"{i['question']}\n   {i['explain']}" for i in items)
            if a.limit is not None and len(items) >= a.limit:
                total = len(queue(events, checkins, now,
                                  include_snoozed=a.include_snoozed))
                if total > len(items):
                    text += (f"\n+{total - len(items)} more decisions "
                             f"(showing {len(items)} of {total})")
            _emit(items, a.json, text)
        elif a.cmd == "propose":
            if a.from_checkin:
                row = propose_from_checkin(
                    a.decisions, checkins, a.from_checkin, now=now,
                    expected_question_hash=a.expect_question_hash)
            else:
                if not a.id or not a.question or not a.scope:
                    raise DecisionError(
                        "propose needs --id, --question, --scope "
                        "(or --from-checkin agent/lane)", 2)
                options = []
                for raw in a.option:
                    parts = raw.split("|")
                    options.append({
                        "key": parts[0],
                        "label": parts[1] if len(parts) > 1 else parts[0],
                        "consequence": parts[2] if len(parts) > 2 else "",
                        **({"default": True} if not options else {})})
                if not options:
                    options = [{"key": "yes", "label": "Yes",
                                "consequence": "proceed",
                                "default": True},
                               {"key": "no", "label": "No",
                                "consequence": "do not proceed"}]
                proposal = {
                    "id": a.id, "question": a.question,
                    "scope": a.scope, "options": options,
                    "class": a.cls, "evidence": a.evidence,
                    "expires_ts": a.expires_ts if a.expires_ts
                                  else now + (a.expires_in or 86400)}
                for key, val in (("agent", a.agent), ("lane", a.lane),
                                 ("actor", a.actor),
                                 ("deadline_ts", a.deadline_ts),
                                 ("cost_of_delay_per_hour",
                                  a.cost_of_delay_per_hour),
                                 ("action", a.action),
                                 ("attempt", a.attempt),
                                 ("max_attempts", a.max_attempts)):
                    if val is not None:
                        proposal[key] = val
                if a.action_params_json:
                    try:
                        proposal["action_params"] = _loads_strict(
                            a.action_params_json)
                    except Exception as e:
                        raise DecisionError(
                            f"--action-params-json is not valid "
                            f"JSON: {e}", 2)
                if a.cls == "auto":
                    proposal.update({
                        "reversible": bool(a.reversible),
                        "idempotent": bool(a.idempotent),
                        "outward": bool(a.outward)})
                row = propose(a.decisions, proposal, now=now)
            if a.print_id and not a.json:
                print(row["id"])
            else:
                _emit(row, a.json)
        elif a.cmd == "ack":
            _emit(ack_decision(a.decisions, a.id, actor=a.actor,
                               now=now, note=a.note), a.json)
        elif a.cmd == "claim":
            _emit(claim_decision(a.decisions, a.id, actor=a.actor,
                                 now=now, until=a.until,
                                 hours=a.hours), a.json)
        elif a.cmd == "snooze":
            _emit(snooze_decision(a.decisions, a.id, actor=a.actor,
                                  now=now, until=a.until,
                                  hours=a.hours, reason=a.reason,
                                  clear=a.clear), a.json)
        elif a.cmd == "mtta":
            m = mtta(events, now)
            _emit(m, a.json,
                  f"MTTA mean={m['mean_seconds']}s "
                  f"median={m['median_seconds']}s acked={m['acked']} "
                  f"unacked_pending={m['unacked_pending']} "
                  f"oldest_unacked={m['oldest_unacked_seconds']}s "
                  f"({m['label']})")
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
                      question=a.question, scope=a.scope,
                      expected_scope_hash=a.expect_scope_hash,
                      expected_question_hash=a.expect_question_hash,
                      expected_proposal_hash=a.expect_proposal_hash),
                  a.json)
        elif a.cmd == "what-if":
            w = what_if(events, checkins, a.id, a.choice, a.wait_hours, now)
            _emit(w, a.json,
                  f"{w['label']}: {w['id']} choice={w['choice']} "
                  f"wait {w['horizon_hours']}h costs "
                  f"${w['delay_cost_if_wait']:,.2f} "
                  f"(inputs {w['inputs']}); {w['note']}")
        elif a.cmd == "audit":
            if a.write_anchor:
                write_anchor(a.decisions)
            v = audit_log(a.decisions, anchor_file=a.anchor,
                          expected_head=a.expect_head,
                          expected_rows=a.expect_rows,
                          allow_unanchored=a.allow_unanchored)
            if a.print_anchor and not a.json:
                print(v["external_anchor"])
            else:
                _emit(v, a.json,
                      f"audit ok={v['ok']} anchored={v['anchored']} "
                      f"checked={v['checked']} "
                      f"unverified_legacy={v['unverified_legacy']} "
                      f"bad_line={v['bad_line']} "
                      f"invalid_events={len(v['invalid_events'])}: "
                      f"{v['reason']}\n{v['external_anchor']}")
            return 0 if v["ok"] else 1
    except DecisionError as e:
        print(f"decision: {e}", file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
