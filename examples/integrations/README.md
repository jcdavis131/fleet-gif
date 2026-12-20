# Integration examples (synthetic)

Everything in this directory is **synthetic example data**, rendered at a
fixed timestamp (`--now 1797523500`) from `synthetic-checkins.jsonl`
(1 needs-human, 1 failed, 1 blocked, 2 working, 2 done → `ALERT`).
Real fleets generate their own from real check-ins. Full guide:
[docs/INTEGRATIONS.md](../../docs/INTEGRATIONS.md).

| file | what it is |
|---|---|
| `synthetic-checkins.jsonl` | labelled synthetic SSOT the fixtures below render from |
| `badge.svg` | `integrations/badge.py` output for that file at the fixed `--now` |
| `slack-payload.json` / `discord-payload.json` | exact webhook payloads the builders produce for that file (drift-guarded by `tests/test_integrations.py`) |
| `webhook-state.example.json` | dedupe state after that alert was sent (lanes/status only, no notes, no secret) |
| `workflow-artifact.yml` | caller workflow: render + artifact, read-only token |
| `workflow-commit-back.yml` | caller workflow: render + guarded commit-back for README embeds |

Try it (dry-run: sends nothing, touches no state):

```sh
python3 integrations/badge.py examples/integrations/synthetic-checkins.jsonl \
  --now 1797523500 --out /tmp/fleet-badge.svg --json
python3 integrations/webhook.py --platform slack \
  --checkins examples/integrations/synthetic-checkins.jsonl \
  --state /tmp/fleet-webhook-state.json --now 1797523500
```

A real send needs the webhook URL in the environment (never in argv,
never committed) plus `--send`; see docs/INTEGRATIONS.md §3. There is
deliberately no example URL in this repo — not even a fake one that
looks real.
