# Integrations: GitHub Action, badge, Slack/Discord webhook

Three opt-in ways to put triage where people already look. All of them
read the same append-only `checkins.jsonl` SSOT and mirror the GIF
header's semantics exactly (latest row per agent+lane, `seq` wins,
malformed rows are red error cells, stale = working silent > 900 s,
`ALERT`/`WARN`/`OK` header state). Nothing here adds a server, a daemon,
or a network call you did not ask for: the badge generator is offline,
the webhook is dry-run by default, and the Action only writes when you
explicitly turn commit-back on.

| integration | file(s) | network |
|---|---|---|
| GitHub Action | `action.yml` | artifact upload; commit-back only if enabled |
| Badge SVG | `integrations/badge.py` | none |
| Slack/Discord webhook | `integrations/webhook.py` | one POST, only on a change into alertable state, only with `--send` |

Synthetic fixtures for all three live in `examples/integrations/`
(labelled synthetic, fixed timestamp).

## 1. GitHub Action

Renders `fleet.gif` with the zero-crate Rust renderer, generates the
badge SVG, writes a triage summary to the job summary (state word +
full-word counts, never color alone), emits outputs, and uploads the
GIF/badge as a workflow artifact.

```yaml
# .github/workflows/fleet.yml in your repo
name: fleet
on:
  push:
    paths: ["checkins.jsonl"]
  schedule:
    - cron: "*/30 * * * *"   # stale lanes surface even if nobody pushes
  workflow_dispatch:
permissions:
  contents: read
jobs:
  fleet:
    runs-on: ubuntu-latest   # needs rustc + python3 on the runner
    steps:
      - uses: actions/checkout@v4
      - id: fleet
        # @v0.3 is created when the v0.3 release is tagged; until
        # that tag exists it does not resolve -- pin a full commit
        # SHA in real use (always the safer pin anyway).
        uses: jcdavis131/fleet-gif@v0.3
        with:
          checkins: checkins.jsonl
```

Full caller examples: `examples/integrations/workflow-artifact.yml`
(read-only) and `examples/integrations/workflow-commit-back.yml`.

### Inputs

| input | default | notes |
|---|---|---|
| `checkins` | `checkins.jsonl` | relative path inside the workspace; must exist |
| `output-gif` | `fleet.gif` | relative path; parent dirs are created |
| `badge` | `fleet-badge.svg` | empty string skips the badge file |
| `artifact-name` | `fleet-gif` | `[A-Za-z0-9._-]+` |
| `upload-artifact` | `"true"` | `"false"` = render only |
| `artifact-retention-days` | `"14"` | 1–90 |
| `commit-back` | `"false"` | see guards below |
| `commit-message` | `chore: update fleet.gif [skip ci]` | one line, ≤ 200 chars |
| `now` | `""` (wall clock) | epoch seconds; only for reproducible synthetic renders |

Paths are validated (plain relative paths, no `..`, no newlines or shell
metacharacters) and reach shell only through `env:`, never interpolated
into `run:` — a hostile path cannot become shell code or smuggle extra
files into the artifact. On top of the charset rules, every path is
canonicalized against the workspace: it must resolve inside the
workspace, no existing component may be a symlink, no component may be
`.git` (any case), and `checkins` / `output-gif` / `badge` must be
canonically distinct — so a symlinked directory cannot redirect the
render outside the workspace, the GIF cannot overwrite the check-ins
SSOT, and commit-back cannot stage repository internals. The
commit-back step re-checks symlink/`.git`/containment before
`git add -f`. (`actions/upload-artifact` is pinned to a full commit
SHA inside `action.yml`, not a floating tag.) Note the renderer prints lane notes to the job
log (its normal stdout), so the §3 rule applies here too: no secrets in
check-in notes, especially on public repos.

### Outputs

`state` (`ALERT`/`WARN`/`OK`), `label` (e.g. `!1F1B1W2D2`),
`needs-human`, `failed`, `blocked`, `working`, `done`, `stale`,
`errors`, `gif-path`, `badge-path`. The Action itself never fails on
`ALERT` — it annotates (`::warning::`) and lets the caller decide:

```yaml
      - name: Page on ALERT (caller's choice)
        if: steps.fleet.outputs.state == 'ALERT'
        run: echo "fleet needs a human: ${{ steps.fleet.outputs.label }}"
```

### Commit-back guards (default off)

`commit-back: "true"` additionally commits the GIF/badge to the
triggering branch, for README embeds that must stay current. It is
deliberately hard to misuse:

- requires `permissions: contents: write` in the caller workflow;
- refuses `pull_request`/`pull_request_target` events and non-branch
  refs (tags, detached HEAD) — those fail loudly, they do not guess;
- stages **only** the GIF/badge paths (`git add -f`, because `fleet.gif`
  is commonly gitignored), commits only those paths, and treats
  "unchanged" as a clean no-op;
- pushes a plain fast-forward to the triggering branch — never force.
  If the branch moved under the run, the push fails and the job is red;
  re-run instead of clobbering;
- the default message carries `[skip ci]`, and the example caller
  triggers only on `checkins.jsonl` paths, so the bot commit does not
  retrigger itself. Keep one of those two loop guards if you customize.

## 2. Badge SVG + embed snippets

```sh
python3 integrations/badge.py checkins.jsonl --out fleet-badge.svg
python3 integrations/badge.py checkins.jsonl --json   # counts to stdout
```

Two segments — `fleet` | `!1F1B1W2D2 ALERT` — colored by header state
(`ALERT` red, `WARN` amber, `OK` green, the default theme's header
colors). Color is never the only signal: the state word is in the
visible text, and the SVG carries `role="img"`, a `<title>`, and an
`aria-label` with full-word counts. It is self-contained (no external
fonts/images/scripts) and regenerable from the SSOT at any time.

Embed it next to the GIF. The badge is only as fresh as the last render,
so pair it with the Action's commit-back (or your own render cron) —
a stale badge that says `OK` is worse than no badge.

Reading is bounded/streaming (line-capped, never a whole-file slurp);
retained error cells cap at 60 while `failed`/`errors` counts in the
badge, webhook label, and `+N more` suffix stay exact past the cap.

Markdown (committed badge + GIF in the same repo):

```md
![fleet triage badge: state word and counts in image](fleet-badge.svg)
![fleet grid: triage header counts, urgency-sorted cells](fleet.gif)
```

HTML (explicit size, same alt-text rule — describe the image, do not
bake in counts that will go stale):

```html
<img src="fleet-badge.svg" height="20"
     alt="fleet triage badge: ALERT/WARN/OK state word and lane counts">
```

Raw URL from another repo/README (replace owner/repo/branch):

```md
![fleet triage badge](https://raw.githubusercontent.com/OWNER/REPO/main/fleet-badge.svg)
```

There is no hosted badge endpoint: no server means the badge is a file
you render, exactly like the GIF. If you need a live URL, commit-back
to a branch and use the raw URL above.

## 3. Slack / Discord webhook

Posts a triage summary **only when the alertable set changes** — a lane
entering `needs_human`/`failed`/`blocked`, escalating
(`blocked → needs_human`), or swapping for another alertable lane.
Note edits alone do not post. Resolving to clean posts nothing (no
"all clear" spam) but resets the dedupe state, so a later re-alert
posts again. The first run against an already-alertable fleet posts:
unknown → alertable is a change.

```sh
# Dry-run (default): prints action + payload JSON, sends nothing,
# and does NOT advance the dedupe state file.
python3 integrations/webhook.py --platform slack \
  --checkins checkins.jsonl

# Real send: URL from the environment only, never argv, never committed.
export FLEET_SLACK_WEBHOOK_URL='<from your secret store>'
python3 integrations/webhook.py --platform slack \
  --checkins checkins.jsonl --send

export FLEET_DISCORD_WEBHOOK_URL='<from your secret store>'
python3 integrations/webhook.py --platform discord \
  --checkins checkins.jsonl --send
```

Run it on the same cadence as your check-ins (cron, CI schedule, or
after `checkin.sh`): dedupe makes frequent runs safe. The default
state file is **per platform** — `.fleet-webhook-state.slack.json` /
`.fleet-webhook-state.discord.json` — because Slack and Discord must
dedupe independently (a shared file would let whichever posts first
suppress the other). Override with `--state PATH`, one file per
channel. A `--send` cycle holds an exclusive flock on
`<state>.lock` across load/decide/send/save, so concurrent runs
cannot double-post (POSIX; on Windows there is no `fcntl`, the cycle
is unlocked — run one at a time). Dry-run takes no lock and writes
nothing, including on a clean fleet. Exit codes: `0` sent /
would-send / no-change / clean, `2` checkins unreadable, `3`
webhook/state failure.

### Dedupe + failure semantics

| situation | action | state file |
|---|---|---|
| alertable set changed, `--send`, 2xx | `sent` | advanced to the new signature |
| alertable set changed, dry-run | `would-send` (+ payload) | untouched |
| alertable set unchanged | `no-change` | untouched |
| clean (incl. resolved, first-run clean) | `clean-no-post` | recorded as empty |
| send fails (non-2xx, network, bad URL) | exit 3, error on stderr | untouched — next run retries |
| state file corrupt | exit 3 | untouched — fix or delete it; never guessed |

The state file stores only `agent/lane:status` strings, a hash, and a
timestamp — no notes, no secret — and is written atomically at mode
0600 via an `O_EXCL` random temp file in the state directory (never a
predictable temp path a pre-seeded symlink could redirect). Payloads
list at most 10 alertable lanes (`+N more` after that), notes
truncated to 120 chars, and every payload text field is
budget-truncated to under 3000 characters (Slack's block limit;
Discord's tighter content/title/field limits honoured too) — long
agent/lane names or escape expansion drop tail lanes into the exact
`+N more` count instead of overflowing the platform.

### Secrets and note safety

- The webhook URL is a secret. It is read from
  `$FLEET_SLACK_WEBHOOK_URL` / `$FLEET_DISCORD_WEBHOOK_URL` only,
  validated as https on the platform's host (`hooks.slack.com`;
  `discord.com` and friends), never printed, and never included in
  error messages. There is no example URL in this repo. In CI, pass it
  from your secret store as an env var; do not commit it, do not put it
  in argv (visible in `ps`/history).
- Notes leave your host in the payload. Keep secrets and private detail
  out of check-in notes if you enable this — the same rule as any chat
  post. Truncation limits volume, not sensitivity.
- A note cannot ping the channel: Slack `<!channel>`/`<@…>` syntax is
  escaped, Discord sends `allowed_mentions: {parse: []}` and escapes
  `@everyone`/`@here`/markdown. Control characters are stripped.
- Redirects are not followed (a 3xx is a failure), the POST times out
  at 10 s, and there is no built-in retry — the dedupe state not
  advancing *is* the retry, on your next scheduled run.

Creating the webhook: Slack — an incoming-webhook app bound to one
channel; Discord — channel settings → Integrations → Webhooks. Either
way you get one URL; treat it like a password and rotate it if it leaks.

## 4. What is deliberately not here

No hosted badge service, no "all clear" posts, no per-check-in firehose,
no chat commands back into the fleet (command verbs stay local and
cooperative — docs/COMMANDS.md), and no real webhook URL or token
anywhere in the repo, tests included: payload builders are unit-tested
with a mock transport and no test performs a network send.
