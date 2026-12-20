# Install fleet-gif

Pick by what you need. The full product is the check-in layer plus the
renderers; the Rust core alone is just a renderer/library.

| you want | install | platforms |
|---|---|---|
| Full fleet-gif (checkins, micro wire, flowchart board) | git clone + `./install.sh` | macOS, Linux |
| Full fleet-gif via Homebrew | `brew install jcdavis131/tap/fleet-gif` — **not published yet**, see below | macOS, Linux |
| Rust core binary/library only | `cargo install --git …` today; `cargo install fleet-gif-core` after crates.io publish | macOS, Linux, Windows |
| Grid renderer only | build `main.rs` with rustc (zero crates) | macOS, Linux, Windows |

## Full install: macOS / Linux (live today)

Requirements: `rustc >= 1.70`, `python3 >= 3.8`. Pillow `>= 10.1` is
optional and only enables the flowchart/board; without it you get the
grid + micro wire and the installer says so. No sudo, no network in
the default install (the only network step is the explicit opt-in
`--with-pillow`).

```sh
git clone https://github.com/jcdavis131/fleet-gif.git && cd fleet-gif
./install.sh --dry-run   # print the plan, write nothing
./install.sh             # build renderer, seed micro-lanes.json, smoke test

./checkin.sh my-agent ingest working "reading index"
./checkin.sh other-agent publish needs_human "license decision needed"
# look at fleet.gif — red header = act now
```

- macOS has no system `flock`; the installer drops a shim at
  `./bin/flock` and you check in via `./bin/fleet-checkin` (same
  arguments; it puts the shim on PATH). `./update.sh` finds the shim
  itself. This path is CI-tested on a macOS runner.
- Install elsewhere with `./install.sh --prefix DIR`. The prefix
  gets the whole runtime: scripts (`checkin.sh`, `watch.sh`,
  `sync.py`, `bench_stress.py`, `action.yml`, …) plus the
  `examples/`, `docs/`, `integrations/`, and `rust/` trees
  (`rust/target` build output excluded), so watch/sync/integrations
  work from the prefix, not just the checkout. Existing fleet
  state (`checkins.jsonl`, `fleet.gif`, `micro-lanes.json`) is never
  overwritten, and re-running the installer is safe (idempotent).
- State lives next to the scripts by design: the directory you install
  into *is* your fleet home. Back up `checkins.jsonl`; the GIF is a
  regenerable view.

Uninstall: delete the install directory. Nothing is written outside it
(except an optional user-site Pillow from `--with-pillow`).

## Homebrew (prepared, not published yet)

A formula template lives in
[`packaging/homebrew/fleet-gif.rb`](../packaging/homebrew/fleet-gif.rb).
Once the owner publishes the tap, it will be:

```sh
brew install jcdavis131/tap/fleet-gif
fleet-gif-init ~/fleet        # seeds a fleet home you own + installs there
cd ~/fleet && ./bin/fleet-checkin my-agent ingest working "reading index"
```

`fleet-gif-init` exists because fleet state must not live in the
Homebrew Cellar: the formula installs the renderers and a seeder, your
check-in history lives in your directory, and `brew upgrade` never
touches it. Until the tap is published, use the git-clone install
above — it is the same code.

## Rust core only: cargo

Today, from git (works now, no account needed):

```sh
cargo install --git https://github.com/jcdavis131/fleet-gif fleet-gif-core
# or from a checkout:
cargo install --path rust
```

After the owner publishes to crates.io (prepared, not yet done — see
[`packaging/CRATES-IO.md`](../packaging/CRATES-IO.md)):

```sh
cargo install fleet-gif-core        # binary
# library: fleet-gif-core = "0.1"   # zero transitive dependencies
```

```sh
fleet-gif-core checkins.jsonl fleet.gif
fleet-gif-core --demo fleet.gif     # synthetic example fleet, labelled
```

Note the crate version (`0.1.x`) moves independently of the fleet-gif
product version. The core renders GIFs from check-in JSONL; it does
not include `checkin.sh`, the micro wire, or the flowchart board.

Uninstall: `cargo uninstall fleet-gif-core`.

## Windows

Honest status: **native for the Rust core + Python modules,
CI-tested for what is claimed; shell layer stays POSIX.**

Works natively (proven by the `windows` CI job on `windows-latest`):

- Grid renderer: `rustc -O -o fleet-gif.exe main.rs`, then
  `.\fleet-gif.exe checkins.jsonl fleet.gif`.
- Rust core: `cargo test --manifest-path rust/Cargo.toml`,
  `cargo install --git … fleet-gif-core`, `fleet-gif-core --demo …`,
  and **`fleet-gif-core checkin` appends, drains the spool, and
  renders** — locking is std `File::try_lock` (`LockFileEx` on
  Windows, `flock(2)` on Unix, same `.fleet-gif.lock` file either
  way), so no `flock` program is needed. Spooling (exit 3) now
  means only "lock timed out", exactly as on POSIX. Core floor:
  rustc ≥ 1.89 (`File::try_lock`); the grid renderer still builds
  on rustc ≥ 1.70.
- Python modules: `flowchart.py`, `arch_fleet.py`, `micro.py`,
  `codec.py`, `command.py`, `sync.py`, `integrations/webhook.py`
  import and lock natively (`fcntl` flock on POSIX, `msvcrt`
  byte-range lock on Windows — byte 0 of the lock file, which
  overlaps the Rust core's whole-file lock, so writers still
  exclude each other). CI runs `tests/test_windows_parity.py`
  (imports, cross-process lock contention, command/sync/flowchart/
  webhook roundtrips) plus grid/micro/codec/flowchart/mobile tests.
  Directory fsync is best-effort on Windows (no directory handles);
  the files themselves are fsynced.

Does **not** work natively today:

- `install.sh` / `checkin.sh` / `update.sh` / `watch.sh` — POSIX
  shell. Use the Rust core check-in above, or WSL/Git Bash for the
  shell layer (Git Bash combination untested).
- Live `fleet-gif-core watch` and `--keys` raw terminal mode — both
  need `stty`, absent on Windows. `watch --once` (one plain frame)
  works; live key polling does not, and `--keys` keys arrive
  line-buffered (type the key, press Enter). Rendering is unaffected.

## Verify any install (30 seconds)

```sh
# Synthetic example fleet — never your real state:
./fleet-gif examples/checkins.jsonl /tmp/demo.gif 1797523500
head -c 6 /tmp/demo.gif        # GIF89a
```

First frame is the whole story: header counts (`!n Fn Bn Wn Dn`),
exceptions first. Red header = a human is needed or a lane failed;
yellow `S` = a working lane went silent. Silence renders as a stall,
never as progress.
