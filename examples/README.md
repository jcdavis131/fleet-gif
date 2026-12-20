# Examples

Everything in this directory is **synthetic example data**, labelled as
such in the data itself. Real fleets generate their own GIFs from real
check-ins. Fixed timestamps in the commands below make the renders
reproducible byte-for-byte.

Start here:

```sh
./install.sh   # from the repo root; see docs/INSTALL.md
./fleet-gif examples/checkins.jsonl /tmp/demo.gif 1797523500
python3 flowchart.py render examples/flowchart.spec.json /tmp/board.gif
```

## Core fixtures

| file | what it is |
|---|---|
| `checkins.jsonl` | Synthetic fleet (8 lanes: 1 needs-human, 1 failed, 1 blocked, 3 working, 2 done). The installer's smoke test renders it. It is **not** the README demo source: `assets/demo.gif` renders the synthetic 36-lane fleet in `assets/demo-checkins.jsonl` (2 needs-human, 1 failed, 2 blocked, 6 working, 25 done), native 400×398 human-first in the README. |
| `flowchart.spec.json` | Architecture flowchart spec (stages → cells + sessions row). Renders the mobile board in `assets/flowchart.gif`. |
| `arch-map.json` | Same idea, wired to live lanes: cell color follows the named lane's latest check-in. |
| `micro-lanes.json` | Example lane-code registry for the micro wire. The installer seeds your real `micro-lanes.json` from this; edit the codes for your fleet. |
| `theme.json` | Example custom theme (colorblind preset; grid/glyph keys apply to the opt-in micro grid, palette to human rows). See [docs/THEMES.md](../docs/THEMES.md). |

Try the micro wire against the example registry:

```sh
FLEET_LANES=examples/micro-lanes.json python3 micro.py enc 0 done agreement 87% spec
FLEET_LANES=examples/micro-lanes.json python3 micro.py show '0d:oa=87%>oc'
```

## Adapters — `adapters/`

Per-harness check-in snippets; full guide in
[docs/ADAPTERS.md](../docs/ADAPTERS.md).

| file | harness |
|---|---|
| `adapters/claude-code.md` + `adapters/claude-settings.json` | Claude Code (CLAUDE.md snippet + optional SessionStart hook) |
| `adapters/codex.md` | Codex |
| `adapters/hermes.md` | Hermes |
| `adapters/muse.md` | Muse |
| `adapters/wrap.sh` | Any headless agent CLI: checks in `working`, then `done`/`failed` by exit code. Never invents `blocked`/`needs_human`. |

## Themes — `themes/`

The same synthetic fleet rendered in every shipped theme, so the only
variable is the theme: `dark`, `light`, `colorblind`, `high-contrast`,
`midnight`, `paper`, `terminal`, `hero` (each as `.json` config +
`.gif` render). Gallery and rationale: [themes/README.md](themes/README.md).

## Integrations — `integrations/`

Synthetic fixtures for badges, Slack/Discord webhook payloads, and
GitHub Actions workflows that render + publish the GIF. Index and
reproduction commands: [integrations/README.md](integrations/README.md).

## Sync — `sync/`

Synthetic multi-host example: one signed append-only segment per host
(`segments/host-a.jsonl` … `host-c.jsonl`), a deliberate cross-host
conflict (latest wins), and the expected `merged.jsonl`.
`DEMO-KEY-DO-NOT-USE.hex` is the all-zero demo key — anyone can forge
rows with it; never use it for a real fleet. Details:
[sync/README.md](sync/README.md).

## Rules for adding examples

- Synthetic only, labelled synthetic in the data (agent/note text),
  fixed timestamps so renders reproduce.
- No real check-ins, lane names from a real fleet, secrets, or webhook
  URLs — payload fixtures carry placeholders.
- If a fixture renders a committed asset, note the exact command that
  regenerates it.
