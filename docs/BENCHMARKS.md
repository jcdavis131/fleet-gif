# Benchmarks — overhead, tokens, drain, kill lines

Criteria: useful, super lightweight, track (not command) a fleet
instantly, minimal overhead / tokens / drain. If overhead exceeds
the kill lines below, the tool is motion, not progress — park it.

All measurements 2026-12-17 on the original deployment and re-verified
against this repo's staged code the same day. Synthetic fleets are
labelled synthetic; token corpora are real check-ins, aggregate only
(raw logs are not shipped in this repo).

## 1. Command + track overhead (wall time, bytes)

| operation | measured | method |
|---|---|---|
| `checkin.sh` end-to-end | **6.6 ms median, 8.6 ms p90** | 30 check-ins, 8-lane synthetic fleet, staged code |
| GIF growth per check-in | **+~360 B** (356–380 B triage-header grid appends, 2026-12-17 re-measure) | 20 appends, 12-lane synthetic fleet |
| JSONL growth per check-in | ~93 B synthetic notes; 133.2 B real corpus mean | file size / lines |
| grid full render (compaction) | 5,853 B, ~23 ms median | 12 lanes, 138×90, 20 runs |
| grid append process | ~8 ms median | 20 runs, spawn-dominated |
| flowchart base render | 76,156 B, ~463 ms median | 40 cells, 840×686, 5 runs |
| flowchart stacked update | **2,095–2,249 B, 32–93 ms** | 3 updates, same board |
| flowchart example (shipped) | base 28,714 B; updates +1,839/+1,655 B | 13 cells, 840×314, synthetic |
| binary | 4,566,880 B unstripped; **392,560 B stripped** | `rustc -O`, zero crates |
| idle drain | **0** | no daemon, server, network, or polling |

Append vs rewrite: grid check-in adds ~205 B instead of rewriting
5,853 B (29× fewer bytes); flowchart update adds ~2.1 KB instead of
76 KB (~36×). Playback cost is the trade: each stacked check-in adds
0.6 s of loop (2 frames × 30 cs) until compaction.

## 2. Message forms: prose vs JSON vs micro (bytes exact, tokens proxied)

Real corpus, n=101 check-ins, tokens via tiktoken `cl100k_base`
(proxy BPE — other tokenizers differ; ratios are the claim):

| form | bytes/msg | tok/msg | tok vs JSONL |
|---|---|---|---|
| JSONL record | 133.5 | 40.6 | 1× |
| English lane+status+note | 71.2 | 19.1 | 2.1× |
| emoji+lane | 19.3 | 7.1 | 5.7× |
| v1 micro (`0d:oa=87%>oc` shape) | 5.0 | 4.0 | 10.2× |
| v2 bare wire (lossy: drops agent/note/ts) | 8.8 | 2.1 | 19.7× bare only |
| **v2 realistic (`oa done 87 oc`)** | ~12 | **~5** | **~8× JSON, ~4× English** |

Rerun on the grown corpus, n=139: bytes exact (JSONL 133.2,
English 71.0, v1 5.0, v2 8.6, emoji 18.9). The token column in that
rerun is a chars/4 **estimate** (tiktoken absent in that
environment) — `bench_tokens.py` labels which mode it is in; do not
quote estimate-mode numbers as token measurements.

Tokenizer findings behind v2 (cl100k, measured):

1. Bytes ≠ tokens: `0d:oa=87%>oc` = 12 B but 9 tok; punctuation and
   digit clusters fragment. Chars/4 understates micro cost ~2×.
2. Common words are 1 token (`done`, `working`, `blocked`,
   `license`); abbreviating them saves bytes, not tokens.
3. Emoji is expensive: ✅2 ▶️3 ⛔3 💥2 🙋3 ⏭️4 tokens. Display-only.
4. Spaces merge into the next token: space-separated fields beat
   punctuation-joined fields on tokens, lose on bytes.
5. Lane names fragment (`needs_human` 3 tok); 2-char registry
   codes ≈1 tok. Keep the registry.
6. Bare `87` beats `87%`. Drop units the metric name implies.

Cost census (where tokens actually go): a check-in note alone was
48.6 B / 12.8 tok; report/doc files averaged 8,211 B / ~2,053 tok
(chars/4) and doc lines ~16 tok. Rule: briefs and handoffs carry
pointers + metrics; evidence stays in files, read on demand.

## 3. Versus the alternatives

- **Prose status messages**: ~71 B / 19 tok each, no queryable
  state, stalls invisible, human asks buried. fleet-gif wire is
  ~5 tok realistic with state; the human reads a GIF header, not paragraphs.
- **JSON everywhere**: 40.6 tok/msg if agents exchange records.
  fleet-gif keeps JSONL on disk as audit truth (written once,
  ~133 B) and exchanges ~5-tok realistic wire above it.
- **Dashboard server**: always-on drain, auth, hosting, another
  format to feed. fleet-gif idle cost is exactly zero and the view
  is a file that goes anywhere an image goes. The trade: no live
  push — the GIF updates when agents check in and when you look.

## 4. Kill lines (overhead ceiling)

Park the tool and say so if, in real use:

- grid append exceeds **450 B** or **50 ms median** end-to-end;
- flowchart update exceeds **5% of base bytes**;
- **<80%** of lanes check in at start + terminal over one week;
- done lanes stop naming next, or leads forward prose rollups;
- the conductor still needs chat archaeology to triage.

Adoption is the binding constraint, not bytes: a tracker nobody
feeds lies by omission, and stall colors then punish silence that
might be work. The 15/60-minute thresholds assume check-ins are
cheaper than the ping they prevent — at 6.6 ms and ~5 tokens realistic, they
are, if briefs actually require them (`SKILL.md`, `docs/ADAPTERS.md`).

## 5. Reproduce

```sh
./tests/run_all.sh        # hermetic correctness (synthetic state)
python3 bench_tokens.py   # bytes exact; tokens labelled proxy/estimate
python3 flowchart.py demo # synthetic board + 3 stacked updates, byte counts
```

## Panel hardening (2026-12-17)
Fail-visible: empty/missing/malformed/unknown/future/stale (>1h newest) =>
red header + error cell, never green. Green requires >=1 valid recent row.
Auto-compact: grid append >128 frames or >256KB, flowchart stack >64 or
>1MB (env FLEET_COMPACT_FRAMES/BYTES) => full render. Palette reserves all
status colors incl. alert red. Header carries HHMM/as-of stamp. Writes are
tmp+rename atomic; check-in flock mandatory. Realistic wire ~5 tokens.
This tool tracks; it does not command/dispatch agents.
