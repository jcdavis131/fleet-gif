# Synthetic sync example

All data here is synthetic. `DEMO-KEY-DO-NOT-USE.hex` is the all-zero
key, published on purpose so the demo verifies — **anyone can forge
rows with it; never use it for a real fleet** (docs/SYNC.md).

- `segments/host-a.jsonl`, `host-b.jsonl`, `host-c.jsonl` — one signed
  append-only segment per host. Note the deliberate conflict:
  `worker-1/ingest` is `blocked` on host-b, then `done` later on
  host-a; latest wins.
- `merged.jsonl` — expected merge output, kept **outside** `segments/`
  (merge refuses to write inside an input directory, where the output
  would be re-read as a segment).

Reproduce (timestamps are fixed in the past, hence `--now`):

```sh
python3 sync.py verify --dir examples/sync/segments \
  --key-file examples/sync/DEMO-KEY-DO-NOT-USE.hex --now 1735689600
python3 sync.py merge --dir examples/sync/segments --out /tmp/merged.jsonl \
  --key-file examples/sync/DEMO-KEY-DO-NOT-USE.hex --now 1735689600
diff /tmp/merged.jsonl examples/sync/merged.jsonl   # byte-identical
```

A group/world-readable key-file warning on stderr is expected for the
demo key. Real keys come from `sync.py keygen` (mode 0600) and are
copied to hosts out-of-band, never through the sync folder.
