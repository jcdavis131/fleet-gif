# GIF89a + JSONL spec integration (v1.0.2)

Source: Google Doc "fleet-gif: GIF89a Encoder Implementation & JSONL
Ingestion Spec". Compared against the existing Rust core; only
improvements stolen, stronger existing pieces kept.

## Stolen
- **Palette 16/32/64** (`gif::palette::Palette`): power-of-two padding,
  `min_code_size`/`gct_size_field`, nearest-colour (squared Euclidean,
  skips transparent), `default_dark_32`. Doc typo fixed:
  `[1da, 54, 44]` → `[218, 54, 44]` (#da362c critical red).
  `gif::try_encode_animation_palette` encodes with any such palette.
- **LZW stack hash**: 8192-slot open-addressing table, composite
  `(prefix<<8)|byte` keys, replacing the heap `HashMap`. Same output
  stream, no per-frame allocation. (Doc's code-size bump condition
  was off by one vs the decoder lag; existing early-bump kept.)
- **Transparent dirty-rect** (disposal=1): unchanged pixels inside a
  delta rect encode as a transparent index chosen absent from the
  changed pixels, so real pixels never turn invisible. Sparse deltas
  compress as long transparent runs.
- **JSONL doc schema aliases**: `agent_id/role/task/alert/progress/
  parent_id/updated_at`, statuses `running→working`,
  `waiting|idle|stale→blocked`. Dual spelling of one field, blank
  agent, or progress outside 0..=100 is malformed (fail-visible).
- **JsonlTailer**: offset polling, partial final line held until its
  newline, truncate/rotation reset (inode on Unix), 16 MiB/poll cap,
  malformed lines counted.
- **Synthetic generator**: Xorshift64, deterministic doc-schema fleet
  (labelled synthetic; tests/demo only).
- **Staleness**: 900s threshold already in `model`; `apply_staleness`
  counts derived-stale working lanes without rewriting status.

## Declined (existing is stronger)
- Doc's substring JSON scanner: spoofable via nested objects/string
  contents, no duplicate-key/escape strictness. Existing strict
  parser kept; aliases layered on top.
- Doc's single dirty-rect: existing connected-components splitting
  kept, transparency added to both paths.
- Doc's mock render loop / `GifEncoder` state machine: existing
  renderer, decoder with allocation caps, and compaction kept.
- Doc's `Option` without type parameters and other non-compiling
  fragments: not copied.

Tests: `rust/tests/spec_doc.rs` (7 tests).
