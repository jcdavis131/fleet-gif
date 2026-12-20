# Watch: live terminal triage (`watch.sh`)

The GIF is the glanceable view; `watch` is the same triage story in
the terminal you already have open, refreshing as check-ins land.
Line 1 is the header (tier word + exact counts + `HHMMZ` stamp),
line 2 names the first exception to act on, rows below are
urgency-sorted (`needs_human → failed → blocked → stale → working →
done`, identity order inside a band) with glyph + status word + age
+ note. Color reinforces; it never carries the signal alone.

```text
ALERT !1 F1 B1 W3 D2  1603Z  lanes=8 exc=3  checkins.jsonl
ACT demo/publish needs_human 2m license decision
  ! status       agent/lane                age  note
> ! needs_human  demo/publish                 2m  license decision
  F failed       demo/predict                 1m  greedy dead end
  B blocked      demo/fanout                  3m  paths truncated
  W working      demo/curate                  6m  training
  ...
showing 1-8 of 8

j/k exceptions  J/K lane  t triage  a ack  c assign  r refresh  q quit
```

The human 3-second comprehension test is **not yet run**
(docs/THREE-SECOND-TEST.md) — for the GIF or for this view. The
layout above is built to that bar; it is not claimed to meet it.

## Run it

```sh
./watch.sh                          # ./checkins.jsonl, builds rust/ core if stale
./watch.sh path/to/checkins.jsonl   # relative paths resolve from your cwd
./watch.sh --once                   # one plain-text frame, exit 0 (scripts/logs)
./watch.sh --from chief             # identity for assigns (or FLEET_WATCH_FROM)
./watch.sh --no-render              # don't re-render the sibling fleet.gif
./watch.sh --no-color               # or NO_COLOR=1
```

Direct binary form (same flags): `fleet-gif-core watch
[checkins.jsonl] [--out GIF] [--command-sh PATH] [--from NAME]
[--interval-ms N] [--now EPOCH] [--once] [--no-color] [--no-render]
[--frames N] [--width N] [--height N]`.

- Live watch needs a terminal on stdin+stdout and `stty` (raw mode
  with a read timeout is how it polls keys and file without
  threads or dependencies). Without a tty it refuses and points at
  `--once`; it never spews escape codes into a pipe.
- `--once` prints one plain frame (no ANSI, no GIF write) and exits
  0 even when the fleet is ALERT — alert is data, not failure. A
  missing check-ins file renders the red `E1` no-lanes frame.
- `--now` freezes the clock (tests/replay); ages stop moving.
- Refresh: the file's mtime+length are polled every
  `--interval-ms` (default 250, effective floor ~100ms from `stty`
  VTIME granularity). Ages redraw once a second so stale crossings
  show without a file change. No daemon, no watcher service.
- Unless `--no-render`, the sibling `fleet.gif` (or `--out`) is
  full-rendered on start and on every change, so the GIF and the
  terminal never disagree. The render is freshness-guarded: it
  renders unlocked, then renames only if the check-ins file still
  matches the rendered snapshot under the `.fleet-gif.lock` flock
  — a check-in that landed (and rendered) mid-render is never
  buried under watch's stale GIF; watch re-renders fresh instead
  (same guard on the Rust `checkin` render). A render failure
  shows in the status line and watching continues.
- Cursor focus is tracked by agent+lane across refreshes: a
  re-sort never silently moves you to a different lane.

## Keys

| Key | Action |
|---|---|
| `j` / `k` (or ↓/↑) | Focus next/previous **exception** (needs/failed/blocked/stale); clamps, never wraps. With no exceptions, walks all lanes |
| `J` / `K` | Step one lane |
| `g` / `G` | First / last lane |
| `t` | Triage-only filter (exceptions only) on/off |
| `Enter` | Toggle expanded detail for the focused lane |
| `a` | Ack the oldest pending command for the focused lane (confirm first) |
| `c` | Assign prompt for the focused lane: type note, Enter sends, Esc cancels |
| `r` | Refresh now (re-read + re-render) |
| `q` / Ctrl-C / Ctrl-D | Quit (terminal always restored, panic included) |

There is no global keyboard hook: watch reads only its own stdin
while focused, same rule as `render --keys` (docs/RUST-CORE.md).

## Ack / assign via `command.sh` (safe by construction)

Watch does not implement command verbs. `a`/`c` delegate to
`command.sh` (default: sibling of the check-ins file; `watch.sh`
passes the repo's) as an **argv array — never a shell** — so a note
is inert data however shell-like it looks:

- `a` runs `command.sh poll --agent <a> --lane <l>`, shows the
  oldest pending command (seq, kind, from, note, pending count),
  and waits. Only `y`/Enter runs `command.sh ack --seq N --from
  <agent> --lane <l>`; `n`/Esc cancels. Nothing is acked on the
  first keypress, and a seq watch could not parse exactly is never
  acked.
- `c` opens a prompt naming the target lane; Enter runs
  `command.sh assign --from <you> --agent <a> --lane <l> --note
  <typed> --id watch-<pid>-<now>-<n>`. Empty/overlong notes are
  refused in the prompt. Esc cancels.
- If `command.sh` is missing or not executable, `a`/`c` say so in
  the status line and do nothing else.
- Command execution is synchronous (the view pauses while
  `command.sh` runs; its lock timeout is 10s). Failures show the
  first stderr line in the status line; watch keeps running.

> **⚠ Identity is self-asserted** (docs/COMMANDS.md): acking from
> watch acks *as the target agent*, because only the target may
> ack. Only ack commands for lanes you own or operate. The confirm
> screen repeats this. Trusted single host only.

## Safety details

- Every file-derived string (agent, lane, note, command output,
  path) is sanitized before display: C0/C1 control characters
  (ESC and the C1 CSI included) become `·`, so a check-in note
  cannot inject terminal escape sequences — the marker is
  visible, never a silent deletion. Bidi/format (Cf) characters
  are stripped: they are invisible by design and exist only to
  reorder or hide surrounding text (Trojan-Source). Stripping
  ZWJ/ZWNJ can split an emoji sequence or joined word into its
  parts; that is the price of a display that cannot be reordered.
- Rows truncate to terminal width with `…`; header counts and
  status words never truncate. Width is measured in terminal
  cells (wide/fullwidth/emoji glyphs = 2, combining marks and
  variation selectors = 0, approximate wcwidth with no
  dependencies), so wide glyphs do not overflow narrow terminals.
- No display cap: the terminal scrolls (`showing x-y of N`), unlike
  the GIF's 64-cell cap. Header counts are exact either way.
- Raw mode is restored on quit, on error, and on panic unwind
  (`TerminalGuard` drop); a PTY test proves tty flags return to
  canonical+echo after `q`.

## Honest limits

- Polling, not inotify: a change shows within one interval
  (~100–250ms), not instantly.
- `a` acks only the oldest pending command per confirm; acking a
  backlog is one confirm per command, by design.
- Assign has no `--ttl`/`--require-known` flags in watch; use
  `command.sh` directly for those. A failed assign that actually
  landed (e.g. lock timeout after append) can duplicate if you
  re-send — check `command.sh poll` first.
- Windows: `watch --once` is CI-tested; live watch needs `stty`
  (POSIX), so raw key polling is unavailable there. Locking itself
  is std `File::try_lock` on every platform.
