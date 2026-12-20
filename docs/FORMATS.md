# Formats — bytes / tokens / latency / attention, measured

Eight encodings of the **same** fleet state, generated for real and
measured. Rerun: `python3 bench_formats.py` (`--json`, `--out DIR` to
keep the artifacts, `--lanes N`). Tests: `tests/test_bench_formats.py`.

## Method — measured vs estimated vs proxy (never conflated)

- **Measured:** artifact bytes (exact; deterministic at the pinned
  `--now`, byte-identical across reruns — test-asserted), GIF
  geometry/frames parsed from the file, render wall ms (median of 15;
  GIF rows include spawning the real `./fleet-gif` binary, text rows
  are in-process string builds — that asymmetry *is* the delivery
  cost), parse-back ms (regex triage extraction from the artifact as
  text; `—` = counts are not in the artifact as text, an agent must
  vision-read it or fetch something).
- **Estimated:** tokens are chars/4 (no tiktoken here; same caveat as
  `bench_tokens.py`). Text formats: source-text tokens if pasted into
  an LLM context. Binary/mixed: base64 tokens. **Vision-model image
  tokens are provider/tile-priced and are not estimated** — pixels and
  frames are reported instead. Do not quote the base64 column as what
  a vision model charges.
- **Proxy:** human attention `glance* = 0.25 + 0.09·scan_elements`
  (+0.40 for coded formats needing legend lookup), scan_elements =
  non-empty bands + named rows. **Unvalidated against humans**
  (THREE-SECOND-TEST.md is the real test); it only ranks by elements
  to scan. Frame 0 is current triage in every animated format, so no
  format pays a loop-wait.
- **Rubric:** info/8 = unweighted count of exact counts, named
  exceptions, clickable rows, machine-readable, animated alert,
  embeds in chat/email, no-JS/no-server, accessible text. The matrix
  is in `--json`; reweight it yourself. Pareto = non-dominated on
  (bytes, glance*, −info).
- **Latency caveat:** measured 2026-12-20 on a host at load ~12, so
  GIF render ms measure the host as much as the tool (human GIF
  131–169 ms across two runs at 36 lanes; 31 ms on the small real
  log). Bytes are exact regardless. Re-measure times on a quiet host
  before quoting them (same rule as BENCHMARKS.md).
- **tiny_gif_url is modelled, not live:** the URL is a deterministic
  `fleet.example` placeholder. No server was run; fetch latency,
  availability, link rot and privacy cost are unmeasured and count
  against it qualitatively below.

## Synthetic seeded fleet, 36 lanes

`2 NEEDS YOU  3 FAILED  3 BLOCKED  10 STALE  10 WORKING  8 DONE`
(18 named rows, 10 folded; synthetic, labelled as such)

| format | bytes | render ms | tok est | glance* | info/8 | Pareto |
|---|---:|---:|---:|---:|---:|---|
| terminal ANSI | 735 | 0.01 | 184 (text) | 2.41 s | 5 | ★ |
| HTML canvas | 1,864 | 0.03 | 466 (text) | 2.41 s | 4 | |
| SVG animated, clickable | 3,811 | 0.04 | 953 (text) | 2.41 s | 7 | ★ |
| micro GIF (170×224, 4f) | 15,192 | ~25 | 5,064 (b64) | 2.81 s | 4 | |
| tiny GIF + 1 short URL | 15,223 | ~25 | 5,075 (b64) | 2.81 s | 4 | |
| coords filename + alt | 15,327 | ~25 | 5,109 (b64) | 2.81 s | 7 | |
| human GIF (400×574, 4f) | 47,238 | ~131–169 | 15,746 (b64) | 2.41 s | 5 | |
| GIF + HTML overlay | 49,848 | ~131–169 | 16,616 (b64) | 2.41 s | 7 | |

Pareto frontier: **terminal ANSI, SVG**. Within chat/email-embeddable
formats only (SVG/canvas/ANSI don't embed there): **micro GIF, coords
filename+alt, human GIF**. Within no-JS/no-server: ANSI, SVG.

Marginal costs, measured: HTML overlay adds 2,610 B over the human
GIF; the alt-text line adds **135 B** over the micro GIF and lifts
info 4→7 (counts + top exception become machine-readable and
accessible); the URL line adds 31 B and lifts nothing measured.

## Real log (`checkins.jsonl`, 4 check-ins: 1 NEEDS YOU, 3 DONE)

Same ordering, smaller absolutes: ANSI 96 B, SVG 555 B, canvas 990 B,
micro GIF 3,210 B, tiny+URL 3,241 B, coords+alt 3,304 B, human GIF
13,888 B, overlay 14,221 B. Frontier identical: ANSI + SVG overall;
micro / coords+alt / human within embeddable. (Aggregate sizes only;
notes are never copied into artifacts.)

## Scaling (synthetic bytes, 12 / 36 / 73 lanes)

| format | 12 | 36 | 73 |
|---|---:|---:|---:|
| terminal ANSI | 361 | 735 | 758 |
| HTML canvas | 1,363 | 1,864 | 1,920 |
| SVG animated | 1,766 | 3,811 | 4,186 |
| micro GIF | 7,472 | 15,192 | 25,015 |
| coords filename + alt | 7,587 | 15,327 | 25,153 |
| human GIF | 29,442 | 47,238 | 51,063 |
| GIF + HTML overlay | 30,717 | 49,848 | 53,699 |

Text formats flatten past the 18 named-row cap (ANSI 36→73 lanes:
+3%). GIFs keep growing with canvas/cells (micro 12→73: 3.3×).

## Findings

1. **Attention is content-bound, not format-bound.** Every plain-word
   format ties on glance* (same header, same named rows); only coded
   formats pay (+0.40 s proxy legend lookup). Format choice is a
   bytes/embed/machine-readability decision, not a glance decision —
   until a human test says otherwise.
2. **SVG is 12.4× smaller than the human GIF** (3,811 vs 47,238 B)
   with strictly more info (clickable, selectable, accessible) —
   everywhere HTML/SVG is allowed to render. Chat and email strip it;
   that constraint, not merit, keeps the GIF alive.
3. **ANSI is the agent/terminal floor:** 735 B, ~184 tok est,
   parse-back 0.02 ms, exact counts as text. GIFs parse back as
   `—`: an agent receiving one must vision-read it.
4. **Alt text is the cheapest info in the system:** +135 B for
   machine-readable counts + top exception + accessibility. It should
   ride on the human GIF too, not just the micro one (info 5→7 for
   ~0.3% bytes).
5. **Filename coords are free but fragile:** chat clients rename and
   strip filenames; alt text is the durable channel. Keep both, rely
   on alt.

## Recommendation — keep 3, fold 1, kill 3

- **Keep human GIF** as the chat/email default: the only plain-word,
  animated, zero-JS format that embeds everywhere. Add the alt-text
  line (finding 4).
- **Keep SVG** for web/docs/README/dashboard: frontier format, 12.4×
  smaller, clickable + accessible.
- **Keep terminal ANSI** for terminal/agent logs: frontier format,
  smallest, parseable.
- **Fold coords+alt into the micro GIF** as its standard wrapper
  (agent/bandwidth variant); it is on the embeddable frontier and
  dominates bare micro on info for +135 B.
- **Kill HTML canvas:** dominated — bigger than ANSI, less info than
  SVG, needs JS, canvas pixels are neither accessible nor
  machine-readable.
- **Kill GIF+HTML overlay:** SVG carries the same info at ~1/13 the
  bytes. Overlay survives only in the narrow case "GIF must stay,
  HTML allowed, rows must click" — not worth a maintained format.
- **Kill tiny GIF + short URL:** dominated by bare micro on every
  measured axis (+31 B, no info gain) before counting the unmeasured
  server: hosting, fetch latency, link rot, privacy. If a dashboard
  already exists, link it from the alt text instead.
