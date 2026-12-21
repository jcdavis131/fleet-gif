# Packaging

How fleet-gif reaches users, what is ready, and what still needs the
owner's accounts/word. Nothing in this directory has been published.
User-facing instructions: [docs/INSTALL.md](../docs/INSTALL.md).
Dry-run validation (offline, publishes nothing):
`python3 packaging/validate.py --version v2.0.0` — exit 2 =
BLOCKED-OWNER with 0 defects is the ready-to-tap signal.
Exact owner commands: [OWNER-ONE-TAP.md](OWNER-ONE-TAP.md).

| channel | status | artifact |
|---|---|---|
| git clone + `./install.sh` (macOS/Linux) | **live** | repo root |
| `cargo install --git … fleet-gif-core` / `--path rust` | **works today** | `rust/` |
| crates.io `fleet-gif-core` | prepared, **not published** | [CRATES-IO.md](CRATES-IO.md) |
| Homebrew (own tap) | template, **not published** | [homebrew/fleet-gif.rb](homebrew/fleet-gif.rb) |
| Windows native | renderer + Rust core (check-in append/spool/drain) + Python modules CI-tested; shell layer POSIX | [docs/INSTALL.md](../docs/INSTALL.md) |

## crates.io

Metadata is in `rust/Cargo.toml`; the checklist, the known
tarball-test fixture gap, and the exact owner steps are in
[CRATES-IO.md](CRATES-IO.md). Short version: fix/accept the fixture
gap, decide the crate version (currently `0.1.0`, independent of the
product's v2.0.0), `cargo login`, `cargo publish --dry-run`,
`cargo publish`, then flip the "not yet published" labels in
`docs/INSTALL.md` and `docs-site/index.html`.

## Homebrew

[homebrew/fleet-gif.rb](homebrew/fleet-gif.rb) is a template formula.
It installs the two renderers plus a `fleet-gif-init` seeder, because
fleet state (checkins.jsonl, fleet.gif) belongs in a directory the
user owns, not in the Cellar. It has **not** been through
`brew audit`/`brew test` on a Mac yet.

Owner steps:

```sh
# 1. Tag the release the formula points at, push the tag.
git tag v2.0.0 && git push origin v2.0.0

# 2. Fill in the tarball sha256 in packaging/homebrew/fleet-gif.rb:
curl -sL https://github.com/jcdavis131/fleet-gif/archive/refs/tags/v2.0.0.tar.gz \
  | shasum -a 256

# 3. Create the tap repo (one-time): github.com/jcdavis131/homebrew-tap
#    with Formula/fleet-gif.rb copied from packaging/homebrew/.
#    (homebrew-core submission is a later, separate decision; it has a
#    notability bar a new project usually does not meet yet.)

# 4. On a Mac, before announcing:
brew tap jcdavis131/tap
brew audit --strict --online jcdavis131/tap/fleet-gif
brew install --build-from-source jcdavis131/tap/fleet-gif
brew test jcdavis131/tap/fleet-gif
fleet-gif-init /tmp/fleet-smoke && ls /tmp/fleet-smoke/fleet.gif

# 5. Flip the "not yet published" labels in docs/INSTALL.md and
#    docs-site/index.html in the same change that announces the tap.
```

Users would then run:

```sh
brew install jcdavis131/tap/fleet-gif
fleet-gif-init ~/fleet
```

Per-release upkeep: bump `url`/`sha256` in the tap formula (and the
template here) for each tag; `brew bump-formula-pr` automates it once
the tap exists.

## Versioning note

Product version (tags, Homebrew) and crate version (`rust/Cargo.toml`)
move independently. That is deliberate — the core is a component with
its own semver — but say so in release notes so nobody reads
`fleet-gif-core 0.1.0` as "old".
