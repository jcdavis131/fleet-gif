# crates.io prep: `fleet-gif-core`

Status: **prepared, not published.** Nothing here has been uploaded;
publishing needs the owner's crates.io account and explicit go-ahead.
User-facing install instructions live in [docs/INSTALL.md](../docs/INSTALL.md).

## What is ready

`rust/Cargo.toml` carries publish-ready metadata: description, SPDX
license (`Apache-2.0`) plus `license-file = "../LICENSE"` so the license
text lands in the tarball, repository/homepage/documentation, readme
(repo-root `README.md`), keywords, categories, and a declared
`rust-version = "1.70"` floor matching `install.sh`.

Verified locally (2026-12-20, Linux, stable toolchain):

- `cargo package --allow-dirty` — packages and verifies clean
  (29 files incl. test fixtures, ~100 KiB compressed, 2026-12-20). One expected warning: Cargo says only
  one of `license` / `license-file` is necessary. Both are kept on
  purpose; see the comment in `Cargo.toml`.
- `cargo install --path rust` — installs `fleet-gif-core`;
  `fleet-gif-core --demo out.gif` produces a `GIF89a` (synthetic fleet).
- Zero dependencies, enforced by `tests/acceptance.rs::zero_dependencies`.

## Tarball test gap (fixed v0.3)

Fixtures now live inside the crate: `rust/tests/fixtures/checkins.jsonl`
(copy of `examples/checkins.jsonl`, used by `acceptance.rs` and
`examples/size_table.rs`) and `rust/tests/fixtures/demo.gif` (copy of
`assets/demo.gif`, foreign-GIF decode test), so `cargo test` from
the packaged tarball compiles and passes — verified in
`rust/target/package/fleet-gif-core-<version>/` (see git history /
release notes for the run). Keep fixture copies in sync when the
examples change.

Also unverified: the declared MSRV (`rust-version = "1.70"`) has not
been built with a 1.70 toolchain; CI builds stable only. Either verify
once (`rustup toolchain install 1.70 && cargo +1.70 test`) or raise the
floor to a version that has been verified, before advertising it.

Name availability: a web search on 2026-12-20 found no existing
`fleet-gif-core` crate, but that is not proof the name is free. Confirm
on crates.io at publish time; first publish claims the name permanently.

## Owner publish steps (exact)

```sh
# 1. One-time: crates.io account (GitHub login), verified email,
#    then create an API token at https://crates.io/settings/tokens
#    with publish-new + publish-update scopes.
cargo login            # paste token; stored in ~/.cargo/credentials.toml

# 2. Decide the crate version. Cargo.toml currently says 0.1.0,
#    independent of the fleet-gif product version (v2.0.0). If bumping,
#    edit rust/Cargo.toml and regenerate rust/Cargo.lock in the same
#    commit (cargo update -p fleet-gif-core --precise <version> is not
#    needed; any cargo build rewrites the lock entry).

# 3. Re-verify the tarball (fixture gap fixed above), then:
cd rust
cargo test
cargo package --list          # eyeball the file list
cargo publish --dry-run

# 4. Publish (irreversible for that version; yank is the only undo).
cargo publish

# 5. Verify: https://crates.io/crates/fleet-gif-core and, after the
#    docs.rs build finishes, https://docs.rs/fleet-gif-core
#    Then smoke-test the real user path in a clean CARGO_HOME:
cargo install fleet-gif-core
fleet-gif-core --demo /tmp/fleet.gif   # synthetic fleet, GIF89a
```

After publishing, update `docs/INSTALL.md` and `docs-site/index.html`:
both currently label `cargo install fleet-gif-core` as not-yet-published,
and that label must flip in the same change that announces it.

## What users get

- `cargo install fleet-gif-core` → the `fleet-gif-core` binary
  (render a check-ins JSONL to a GIF, `--demo`, opt-in `--keys` hook).
- `fleet-gif-core = "0.1"` as a library dependency → model, ingest,
  triage, layout, GIF codec, renderer. Zero transitive dependencies.
- It is the Rust core only. The full product (checkin.sh, micro wire,
  flowchart board) installs via `install.sh` / Homebrew; see
  [docs/INSTALL.md](../docs/INSTALL.md).
