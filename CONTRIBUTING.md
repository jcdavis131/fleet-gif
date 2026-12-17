# Contributing

fleet-gif is deliberately tiny. Contributions should keep it that way.

## Ground rules

- **Overhead is the product.** Any change that raises check-in cost
  (bytes, ms, tokens, idle drain) must come with before/after
  measurements against `docs/BENCHMARKS.md` kill lines.
- **Zero dependencies** for the grid renderer (`main.rs`, std only).
  Python parts: stdlib + Pillow only (micro/codec stdlib-only).
- **Honest state.** No fake freshness, no synthetic data dressed as
  real. Examples stay synthetic and labelled.
- **Append-only truth.** The JSONL is never edited in place by tools;
  corrections are new lines. GIFs are views, always regenerable.

## Develop

```sh
./tests/run_all.sh     # hermetic tests, synthetic state
python3 flowchart.py demo
python3 bench_tokens.py
```

Tests must not touch real `checkins.jsonl`/`fleet.gif` — use scratch
dirs and synthetic rows, like `tests/test_grid.py`.

## Good first issues (known limits, docs/HOW-IT-WORKS.md §7)

- Atomic/locked registry + sidecar writes in Python parts.
- Flowchart header title restacking.
- Real JSON parser option for `main.rs` behind a flag (keep zero-dep default).
- macOS `flock` fallback (mkdir lock) in `checkin.sh`.
