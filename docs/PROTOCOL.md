# Fleet hierarchy + micro-language protocol

Rule: done → plan next → execute, never stop/idle. Below the chief,
near-zero tokens: invented micro-language, fewest bytes/tokens.
Only decisions / blockers / failures escalate, in words.

## The human surface (v0.5.0: plain words by default)

Micro is for agents. The human never has to read it: the fleet GIF
renders human-first by default — ~400 px, header in words
("6 NEED YOU" / "6 BLOCKED  4 WORKING" / "57 DONE  1 STALE"),
one named row per exception/working/stale lane (status word +
shape + `agent/lane`), done collapsed to one row, legend footer.
The coded grid (`!6 B6 W4 D57 S1` cells) is an explicit opt-in for
agent-to-agent surfaces only: `FLEET_MICRO=1` (standalone
renderer) / `FLEET_GIF_MICRO=1` (rust/ crate). Same check-ins,
same triage, two dialects — words up, micro below. Alt text
(flowchart/arch boards) likewise speaks plain words
("NEEDS 1, FAILED 1, BLOCKED 1, WORKING 5, DONE 5"), never codes.

## Hierarchy

```
5 human            decisions only, words
4 chief            words to human; micro below
3 department lead  rollups + escalations
2 program lead     rollups, routes blockers (conductor)
1 project lead     owns lanes, plans next on done
0 worker           executes, micro check-ins
```

Each level talks only to the level above/below. A level never
forwards raw worker chatter up: it forwards a rollup count, plus
escalations (`?` decision, `b` blocker it cannot clear, `f` fail).

## The loop (every lane, no idle)

1. `0w:xx` working (check in at start, then ≤15 min).
2. On done: `0d:xx=<metric>>yy` — done MUST name next lane `yy`.
   Project lead confirms/redirects; worker starts it same turn.
3. No next known → propose a question lane: `0q:xx` + spawn a
   proactive-question lane (question + answer with evidence +
   metric, or the lane dies). Motion without a metric = kill.
4. Blocked: `0b:xx!<blocker-slug>`; lead clears or escalates `^`.
5. Failed: `0f:xx!<why-slug>`; lead turns it into a rework lane.
6. Needs human: escalates level by level to chief, who asks in
   words with a named default. Nobody below chief pings the human.

## Status verbs (state up; commands down are separate, below)

| verb | char | meaning |
|---|---|---|
| `working` | `w` ▶️ | progressing; check in ≥ every ~15 min |
| `done` | `d` ✅ | finished + evidence; must name next |
| `blocked` | `b` ⛔ | cannot progress; slug = blocker |
| `failed` | `f` 💥 | failed/killed; slug = honest why |
| `needs_human` | `?` 🙋 | human decision/sign-in/word required |
| next-planned | `n` ⏭️ | next lane named |
| question | `q` 💡 | proactive-question lane |

Emoji is display-only (2–4 tokens, 3–6 bytes each); wire is ASCII.
Legacy status name `needs_human` is accepted everywhere
`needs_human` is.

## v1 byte-minimal wire (disk/GIF form, `micro.py`)

```
<level><status>:<lane>[=<metric>][><next>][!<ask>]
lane    2-char base36 code, pre-registered in micro-lanes.json
        (read-only at encode/decode; `micro.py register <lane>` explicit)
metric  bare value (87%) or k:v pairs (p:1511,r:364)
rollup  <level>:<n>w<n>d<n>b<n>f<n>?     e.g. 1:3w2d1b
escalate ^<target><status>:<lane>!<ask>  e.g. ^4?:oa!license
```

## v2 token-minimal wire (agent form, `codec.py`)

Bytes ≠ tokens: punctuation fragments under BPE, common words are
1 token, spaces merge. Measured in docs/BENCHMARKS.md.

```
oa done 87 oc            check-in: lane status metric next
of b paths               blocked + slug
w3 d2 b1                 rollup counts
? license                escalate a decision
oa G agr M 85 K 85 N oc  task: goal, metric bar, kill line, next
```

Level is implicit from channel; add `L<n>` only out of band.
Dictionary (`micro-dict.json`) abbreviates only ≥5-char frequent
domain words; new entries need corpus frequency ≥20.

## Task grammar (goal → executable lane)

Every lane brief below chief = one task line + file pointers:

```
<lane> G <outcome> M <metric bar> K <kill threshold> N <next lane>
F <owned files>  X <gates>  E <evidence path>
```

G is outcome, not activity. M/K numeric or the lane does not run.
Progress = metric movement; motion without metric = kill at rollup.

## Command verbs (intent down, cooperative — v0.2)

Check-ins report state up; `command.sh` carries intent down on the
same append-only shape (`commands.jsonl`, monotonic `seq` under
`flock`, expiry, idempotency keys). Verbs: `assign`, `ack`,
`redirect`, `kill`, `poll`, `status` — full semantics in
[docs/COMMANDS.md](COMMANDS.md). Rules that bind the protocol:

- `kill` is a cooperative stop *request*, never a process kill. The
  target polls, stops at a safe point, acks, and checks in
  (`done` / "stopped per cmd <seq>"). A target that never polls is
  never stopped; its silence renders stale — that is the escalation.
- Poll is read-only and at-least-once: dedupe on `seq`/`id`, apply in
  seq order (a later `kill`/`redirect` supersedes an earlier `assign`
  by order, not deletion). Ack is the consume, target-only, and a
  duplicate ack is idempotent.
- Commands expire (`--ttl`, default 3600 s); an unacked expired
  command is fail-visible via `status`, never silently extended.
- Trusted single host, self-asserted identity, no shell execution
  anywhere: a command note is inert data. Never wire a consumer that
  executes note text; never put secrets in notes.

Loop: `assign → poll → ack → checkin working → … → checkin done
(name next)`; `redirect → ack → checkin <to-lane> working`;
`kill → ack → stop → checkin done "stopped per cmd <seq>"`.

## Tooling

```sh
python3 micro.py enc 0 done agreement 87% spec   # 0d:oa=87%>oc
python3 micro.py dec '0d:oa=87%>oc'              # JSON
python3 micro.py show '0d:oa=87%>oc'             # ✅ agreement done =87% ⏭️spec
python3 micro.py rollup 1 working working done blocked
./checkin.sh --micro '0d:oa=87%>oc' my-agent     # decode -> JSONL + GIF
MICRO=1 ./checkin.sh my-agent lane done "note"   # also prints micro code
FLEET_MICRO=1 ./checkin.sh my-agent lane done "note"  # render micro grid (opt-in; default human words)
python3 codec.py chk agreement done 87 spec      # oa done 87 oc
python3 codec.py task agreement agreement 85 85 spec
./command.sh assign --from chief --agent worker-1 --lane ingest --note "read shard 3" --id job-42
./command.sh poll --agent worker-1        # pending commands, seq order
./command.sh ack --seq 1 --from worker-1  # consume (target only)
./command.sh kill --from chief --agent worker-1 --lane ingest --note "superseded"
./install.sh                              # one-command install (v0.2; --dry-run, --prefix DIR)
python3 flowchart.py render spec.json board.gif --mobile   # <=480px vertical, large text
python3 flowchart.py export spec.json board.png --mobile   # PNG + .alt.txt/.alt.json sidecars
```

## Brief snippet (paste into any worker brief)

```
Fleet: check in micro only. Start 0w:<lane>, done 0d:<lane>=<metric>><next>,
blocked 0b:<lane>!<slug>, failed 0f:<lane>!<slug>. Done must name next;
no next = propose question lane. Escalate only ?/b/f.
```

## Honest limits + kill criterion

- Metric/ask slugs lose nuance by design; evidence lives in lane
  report files, micro only points at state.
- Registry is a shared file: writes are locked + atomic, but
  pre-register lanes at dispatch so encode never fails closed mid-run.
- Command identity is self-asserted (trusted single host): ack-by-
  target stops accidents, not adversaries. See docs/COMMANDS.md.
- Kill: leads forwarding prose, or done lanes stop naming next,
  means the protocol is motion — chief audits rollup vs JSONL weekly.
