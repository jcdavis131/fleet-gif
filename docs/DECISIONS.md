# Decisions, not status (v1 spec)

> Status: **spec + `decision.py` engine v1.** This document defines a
> decision queue that sits *above* the existing check-in log. It does
> not change the renderer, `checkin.sh`, or the check-in schema.
> `decision.py` implements the ranked queue, approve/reject/redirect,
> allowlist auto-unblock receipts, and anchored hash-chain audit; it
> never executes the decided action itself, never runs a shell, and
> never sends or spends. Examples:
> [`examples/decisions.jsonl`](../examples/decisions.jsonl) (append-only
> event log) and [`examples/queue.jsonl`](../examples/queue.jsonl)
> (derived pending queue). Every example row is synthetic and labelled
> `"synthetic": true`; synthetic terminal rows predate hash binding
> (below) and are ignored by the engine, by design.

## First principles

1. **Human attention is the scarcest resource in the fleet.** Agent
   time is parallel and cheap to add; the operator's minutes are
   serial and cannot be scaled. Every surface that asks for attention
   must pay for it: one clear question, a named default, the
   consequence of each option, and an expiry. If a message cannot say
   what decision it needs, it is status, and status does not interrupt.
2. **Decisions, not status.** Working/done/blocked is fleet state; it
   belongs in the GIF (collapsed, glanceable, exception-first). The
   human is interrupted only for a *choice only they can make* — a
   gate, a trade-off, an authorization — or an exception no rule
   covers. "FYI" is not a decision and never enters the queue.
3. **Silence is never consent.** No reply means *not decided*. A
   decision may expire, escalate, or fall back to a pre-authorized
   safe default (see allowlist), but it never silently becomes "yes"
   for a gated action.
4. **A tap covers exactly its scope.** Approving "merge PR #12" does
   not approve the next PR, a release, or a deploy. Scope is part of
   the record (below), and execution outside the recorded scope is a
   new decision.
5. **Reversibility buys autonomy; irreversibility buys a human.**
   Cheap-to-undo, local, verifiable actions can be pre-authorized.
   Irreversible or outward-facing actions cannot, however small they
   look.
6. **The log is the truth; every queue and card is a view.** Like
   check-ins, decisions are append-only JSONL. Correct a mistake by
   appending a superseding event, never by editing history.

## The two files

| file | role | mutability |
|---|---|---|
| `decisions.jsonl` | append-only event log: proposed → decided → executed → verified (or expired/rejected/superseded) | append only; latest event per `id` is current state |
| `queue.jsonl` | derived snapshot of *pending human decisions*, ranked | regenerable from the log at any time; never edited by hand, never a source of truth |

Auto-unblocks (below) are recorded in the log but never enter the
human queue — that is the point of them.

## Schema (v1)

One JSON object per line. Required on every event:

| field | meaning |
|---|---|
| `v` | schema version, `1` |
| `id` | stable decision id, unique per question (not per event) |
| `event` | `proposed` \| `decided` \| `auto_unblocked` \| `executed` \| `verified` \| `expired` \| `rejected` \| `superseded` |
| `ts` | epoch seconds of this event |
| `actor` | who/what appended it (`human`, an agent/lane id, or `policy:<name>` for auto-unblocks) |

Required on `proposed`:

| field | meaning |
|---|---|
| `question` | one sentence, answerable yes/no or by picking an option |
| `options` | list of `{key, label, consequence}`; exactly one may carry `"default": true` |
| `scope` | the exact action a "yes" authorizes: target, bounds, and what it does *not* cover |
| `class` | `gate` (always human) \| `choice` (human trade-off) \| `auto` (allowlisted, see below) |
| `evidence` | links/ids the human can check in under a minute; no evidence, no queue slot |
| `expires_ts` | after this, the proposal is stale and must be re-proposed, not decided |
| `rank` | the ranking inputs (below), recorded so the order is auditable, not vibes |

Required on `decided`: `choice` (an option `key`), `via`, a human
`actor` (`human` or `human:<surface>` — a lane cannot approve itself),
and the **hash binding** to the exact proposal settled:
`proposal_hash` (content hash of the proposal row), `scope_hash`, and
`question_hash`. The same binding is required on `rejected`,
`superseded`, `expired`, `auto_unblocked`, `executed`, and `verified`.
Unbound or mismatched terminal rows are invalid: they are ignored,
reported in the queue item's `invalid_events` and in audit output, and
the decision stays pending — a forged or legacy unbound `decided`
cannot settle a gate (the human re-acts through `act`, which binds).
Required on `executed`: `idempotency_key` and `result`. Required on
`verified`: `check` (what was actually observed, not "looks fine").
Optional anywhere: `note`, `supersedes` (id this event replaces),
`synthetic` (example data).

**First proposal wins; terminal is absorbing and idempotent.** A
second `proposed` for an existing id — identical or with a different
question/scope — is refused at append and ignored if raw-written: it
can neither resurrect a decided gate nor re-scope a pending one.
Repeating the same approve/reject/redirect returns the recorded row
and appends nothing; a different act on a terminal id is refused.
Only `executed`/`verified` may follow `decided`/`auto_unblocked`, and
only an undo `superseded` naming the live receipt may follow
`auto_unblocked`. State is re-validated on fresh rows under the append
lock, so concurrent acts cannot both win.

Unknown fields are ignored by readers; unknown `event`/`class` values
are treated as `gate` — fail toward the human, never toward autonomy.

## Ranking: what the human sees first

Ranking orders the queue; it never *decides* anything, and it never
promotes a gated action into an auto-unblock. Hard filters run first:
expired, superseded, already-decided, and duplicate proposals are out
before any score is computed.

```
score = 100 × (0.35·blast + 0.25·urgency + 0.20·age + 0.20·value)
```

Each input is normalized to `[0, 1]` and recorded in `rank`:

- `blast` — share of currently-blocked lanes this decision unblocks
  (lanes unblocked ÷ lanes blocked, capped at 1). Unblocking the
  fleet beats polishing one lane.
- `urgency` — deadline pressure: `1 − (time to deadline ÷ window)`,
  clamped; no deadline → 0. A deadline invented to jump the queue is
  a defect; `evidence` must name its source.
- `age` — `min(hours waiting ÷ 24, 1)`. Old questions rise so nothing
  starves quietly; the cap stops ancient trivia from outranking a
  live gate forever.
- `value` — expected value of deciding now vs. later, as judged by
  the proposer and labelled an estimate. This is the softest input
  and therefore not the largest weight.

Tie-break, in order: earlier `expires_ts`, earlier proposal `ts`,
then `id` lexicographically — total, deterministic, reproducible from
the log alone. The human surface shows at most the top few (default
5) plus an exact count of the rest ("+7 more decisions"), mirroring
the GIF's exception rows: grouped, never dropped, never merged into
a generic bucket.

Weights are a starting heuristic, not a finding. They are versioned
with the schema; changing them re-ranks the derived queue and is
recorded as a policy event, so "why was this first?" stays answerable
for any past queue.

## Safe auto-unblock: the allowlist and the gates

An action may auto-unblock **only if every** condition holds:

- it is on a written allowlist the human approved in advance, by name;
- it is reversible, or its blast radius is provably contained
  (own temp files, own worker, own branch);
- it has no outward effect: nothing sent, shared, published, or
  charged;
- it is idempotent, bounded (count, size, time), and verifiable
  after the fact;
- the authorization has not expired and the situation matches the
  one the human approved — a novel variant is a new decision.

Typical allowlist entries: retry an idempotent read; requeue a failed
job with identical inputs (bounded attempts); clear a stale lock the
fleet itself owns; delete the fleet's own temp/scratch files; restart
a fleet-owned worker that failed its health check.

**Always a human gate, never allowlisted, whatever the score:**
merges, releases, deploys and production promotion; outward sends,
shares, and publishing; payments and any spend; deleting anything
that is not fleet-owned scratch; credentials, access grants, and
account changes; licence/legal/policy choices; exporting data to a
new destination; anything irreversible; anything whose scope grew
since approval. A tap on one of these authorizes that instance only.

Every auto-unblock appends an `auto_unblocked` event naming the
policy (`actor: "policy:<name>"`), the matched allowlist entry, and
the verification result. If verification fails, it becomes a human
decision — it does not retry itself into a bigger action.

**Receipts are minted only by the allowlist executor path**
(`decision.py auto-unblock --apply`, dry-run by default). The public
append API refuses all terminal/receipt events and caller-supplied
chain hashes, so a lane holding proposal-append cannot mint its own
receipt or decision. State derivation re-validates every receipt
against its proposal — hash binding, policy actor, executor `via`,
deterministic `receipt_id`, exact undo text, identical
`action_params`, and the proposal passing allowlist validation at
receipt time — and ignores anything else as forged-looking.

Validation is structured, not free-text. An auto proposal must carry
explicit `reversible: true`, `idempotent: true`, `outward: false`,
non-empty `evidence`, a future `expires_ts` (no standing
authorisation), bounded `attempt`/`max_attempts`, and exact
`action_params` for its allowlist entry — no missing or extra keys:

| action | `action_params` |
|---|---|
| `retry-idempotent-read` | `method` (`GET`/`HEAD` only), `target` |
| `requeue-failed-job` | `job_id`, `idempotency_key`, `inputs_hash` (sha256 hex: identical inputs, bound) |
| `clear-stale-lock` | `lock_path` (names a lock, no `..`), `owner` (the proposing lane), `stale_seconds` (60–86400) |
| `delete-own-temp` | `path` (a file under `tmp`/`temp`/`scratch`, no `..`), `owner` (the proposing lane) |
| `restart-own-worker` | `worker` (the proposing lane itself) |

Gate words (merge/deploy/send/spend/credential/… — see `GATE_WORDS`
in `decision.py`) anywhere in question, scope, options, evidence, or
`action_params` values refuse, even negated: phrase auto scopes
without them. A refused `class: "auto"` proposal — including a gate
disguised as auto — **surfaces in the human queue as a gate** with the
refusal reasons; it never hides.

## The 1-tap flow

1. **Card.** One question, the default option first, each option's
   consequence in plain words, scope and expiry visible, evidence one
   tap away. No card without a default: "what happens if I do
   nothing?" must be answerable from the card (answer: it expires;
   gated work stays stopped).
2. **Tap = decision record, not execution.** The tap appends
   `decided` with the choice and the proposal/scope/question hash
   binding. Queue items carry those hashes; the surface passes them
   back (`act --expect-scope-hash/--expect-question-hash/
   --expect-proposal-hash`) and any mismatch with the log refuses —
   a tap covers exactly the card seen, never a re-scoped question.
   Execution is a separate step that must present a matching scope;
   a mismatch stops and re-queues.
3. **Execute + verify.** Append `executed` (idempotency key, result),
   then `verified` with what was observed. "Done" without a check is
   a claim, not a verification.
4. **Undo where reversible.** If the action can be undone, the card
   and the log say how; undo is itself an appended event.
5. **Expiry.** Past `expires_ts` with no tap: append `expired`,
   re-propose only if still true, and never execute the default of a
   gated item. Batching is allowed (a digest of cards); bundling is
   not — each gated scope keeps its own tap.

## What-if: limits

A what-if ("what if we pick B?") is a read-only estimate attached to
the card. It must state its inputs, its horizon, and that it is an
estimate; it runs on copies/snapshots, never on live state; it
cannot execute, reserve, send, or spend; and its output expires with
the proposal. A what-if is only as good as its inputs — stale inputs
must be labelled stale, and a simulation result is never presented
as a measurement. If a what-if cannot be run honestly, the card says
so instead of showing a number.

## Audit

The log answers, for every decision: who proposed it, what evidence
they showed, what the human saw (proposal/scope/question hashes), who
decided, what executed, and what verification observed. Each appended
line is hash-chained to its predecessor, and the chain head is
**anchored**: every append updates a separate anchor file
(`<decisions>.anchor.json`: row count + head hash) under the same
lock. `decision.py audit` verifies chain *and* anchored head, so
truncating the log, rewriting the whole chain with recomputed hashes,
or extending past the anchor all fail. Audit with no anchor fails
closed (`--allow-unanchored` is the explicit chain-only escape, and
its output says truncation/rewrite is undetectable). Adopting a
legacy log: review it, run `audit --write-anchor`, and copy the
printed external anchor (`audit --print-anchor`) somewhere the fleet
cannot rewrite; later audits can verify against it directly
(`--expect-head/--expect-rows`) even if log and anchor file are both
rewritten. A corrupt anchor fails loud, never reads as absent.
Semantic invalid/forged-looking events are listed in audit output.
Appends also fail closed while an existing anchor is corrupt or
mismatched — a legit append must never re-anchor over a possibly
rewritten log and hide it; the operator reviews, then re-anchors.

That gives tamper *evidence*, not identity proof — a JSONL file
cannot prove a human tapped; the surface that records `decided` is
responsible for authenticating the human, and the log records its
claim.

## Exception-only, end to end

The steady state is silence: lanes check in, the GIF triages, done
collapses to one row, and the decision queue is empty. The human is
pulled in only by a queued decision or an exception no policy covers
(failed verification, scope mismatch, novel variant, expired gate
still blocking work). Everything else — progress, completions,
auto-unblocks — is pull, not push: visible in the GIF and the log
whenever the human looks, interruptive never.

## Migration from `needs_human` check-ins

Today a lane checks in `needs_human` with a note. That keeps working;
the decision queue layers on top:

1. A `needs_human` check-in with a decidable question becomes a
   `proposed` event (the check-in stays as the lane's status; the
   proposal carries question/options/scope/evidence).
2. Dual-write during adoption: lanes still check in as before, so
   the GIF is unchanged whether or not a proposal exists.
3. Backfill is labelled: proposals created from old check-ins carry
   `"note": "backfilled from check-in …"` and a fresh expiry — old
   asks are re-confirmed, never assumed still wanted.
4. Rollback is deleting the derived queue; the log and check-ins
   remain valid, and `needs_human` rows still render as before.
5. Schema changes bump `v`; readers accept `v:1` and treat unknown
   versions as gates (above), so a newer writer cannot smuggle
   autonomy past an older reader.

## Honest limits

- **Trusted host.** Hashes and anchors are tamper evidence, not
  authentication. A lane with raw write access to the log *and* the
  anchor file — or able to run `act` / `auto-unblock --apply`, or to
  import `decision.py` privates — can forge rows indistinguishable
  from real ones; only an external anchor copied off-host catches a
  consistent log+anchor rewrite. The defence is separation: lanes get
  proposal-append only, the executor/anchor/human surface run under
  different permissions, and the external anchor lives elsewhere.
  Within that boundary, a lane cannot mint its own receipt, resurrect
  or re-scope a gate, or truncate/rewrite the log past audit.
- **No tap UI or action executor exists yet.** `decision.py` records
  decisions and receipts; executing the decided/allowlisted action,
  and authenticating the human, belong to the calling surface.
- **Ranking is a heuristic.** `value` is a judgement, `blast` counts
  lanes not importance, and any proposer can game inputs. The
  defence is recorded inputs + evidence + audit, not a better formula.
- **The log cannot authenticate a human** (see Audit). Treat
  `decided` as a claim by the recording surface.
- **Allowlist safety depends on the list.** The conditions above are
  necessary, not sufficient; a careless allowlist entry is still a
  standing authorization, so entries expire and are reviewed like
  decisions, not config.
- **Attention math cuts both ways.** Exception-only means a wrong
  policy fails quietly. Verification events and the exact-count
  "+N more" rule exist so quiet never means invisible.
