# Owner one-tap: publish Homebrew tap + crates.io

Status: **prepared, not published.** Everything checkable without your
accounts is validated by `packaging/validate.py` (dry-run, offline):
formula/crate metadata, runtime-file sync with `install.sh`,
`cargo package --list`. What remains needs you: the release tag, your
crates.io token, a Mac for `brew audit`/`brew test`, and the tap repo.
Each block below is copy-paste; stop at any failure and fix before
continuing. Publishing a crate version is irreversible (yank only);
the tap is a normal git repo you control.

Set once:

```sh
VERSION=v0.4.0          # product release tag (crate version is separate)
cd ~/workspace/fleet-gif-repo   # or your checkout of jcdavis131/fleet-gif
python3 packaging/validate.py --version "$VERSION"
# expect: verdict BLOCKED-OWNER, 0 defects (tag + sha256 + accounts only)
```

## A. Tag the release (prerequisite for Homebrew)

```sh
git status --porcelain            # must be clean
git tag "$VERSION" && git push origin "$VERSION"
```

## B. Homebrew tap

```sh
# 1. Fill the formula sha256 from the real tag tarball:
SHA=$(curl -sL "https://github.com/jcdavis131/fleet-gif/archive/refs/tags/$VERSION.tar.gz" | shasum -a 256 | cut -d' ' -f1)
python3 - "$SHA" <<'PY'
import re, sys
p = "packaging/homebrew/fleet-gif.rb"
s = open(p).read()
s2 = re.sub(r'sha256 "[0-9a-f]{64}"', f'sha256 "{sys.argv[1]}"', s)
assert s2 != s
open(p, "w").write(s2)
PY
python3 packaging/validate.py --version "$VERSION"   # sha check now PASS
git add packaging/homebrew/fleet-gif.rb
git commit -m "packaging: formula sha256 for $VERSION" && git push

# 2. One-time: create the tap repo and seed the formula.
gh repo create jcdavis131/homebrew-tap --public \
  --description "Homebrew tap for fleet-gif"
git clone https://github.com/jcdavis131/homebrew-tap /tmp/homebrew-tap
mkdir -p /tmp/homebrew-tap/Formula
cp packaging/homebrew/fleet-gif.rb /tmp/homebrew-tap/Formula/
cd /tmp/homebrew-tap && git add Formula/fleet-gif.rb \
  && git commit -m "fleet-gif $VERSION" && git push && cd -

# 3. On a Mac, before announcing (this is the unverified step):
brew tap jcdavis131/tap
brew audit --strict --online jcdavis131/tap/fleet-gif
brew install --build-from-source jcdavis131/tap/fleet-gif
brew test jcdavis131/tap/fleet-gif
fleet-gif-init /tmp/fleet-smoke && ls /tmp/fleet-smoke/fleet.gif
```

Users then run `brew install jcdavis131/tap/fleet-gif` +
`fleet-gif-init ~/fleet`. Per release: bump `url`/`sha256` in both the
tap formula and `packaging/homebrew/fleet-gif.rb`, re-run validate.
(homebrew-core is a later, separate decision — notability bar.)

## C. crates.io (`fleet-gif-core`)

```sh
# 1. One-time: crates.io account (GitHub login), verified email, token
#    with publish-new + publish-update at https://crates.io/settings/tokens
cargo login            # paste token; stored in ~/.cargo/credentials.toml

# 2. Confirm the name is free (first publish claims it permanently):
open https://crates.io/crates/fleet-gif-core   # expect: not found

# 3. Decide crate version (rust/Cargo.toml, currently 0.1.0, independent
#    of the product version). If bumping, edit it and rebuild so
#    Cargo.lock follows, in the same commit.

# 4. Dry-run, then publish (irreversible for that version):
cd rust && cargo test && cargo package --list && cargo publish --dry-run
cargo publish

# 5. Verify the real user path in a clean CARGO_HOME:
CARGO_HOME=$(mktemp -d) cargo install fleet-gif-core
fleet-gif-core --demo /tmp/fleet.gif && head -c 6 /tmp/fleet.gif   # GIF89a
# docs.rs build: https://docs.rs/fleet-gif-core
```

Known unverified item: declared MSRV (`rust-version` in
`rust/Cargo.toml`) has not been built with exactly that toolchain;
CI builds stable. Verify once (`rustup toolchain install <msrv> &&
cargo +<msrv> test`) or don't advertise the floor. Detail:
[CRATES-IO.md](CRATES-IO.md).

## D. Flip the labels (same change that announces)

Only after B3/C5 actually pass:

```sh
grep -rn "not published yet\|not yet published\|prepared, not" \
  README.md docs/INSTALL.md docs-site/ packaging/README.md
# edit each hit to the live install command; do not flip early
python3 packaging/validate.py --version "$VERSION"
```

Until then every surface keeps saying **not published yet** — that
label is the honest state, and `validate.py` exit 2
(BLOCKED-OWNER, 0 defects) is the ready-to-tap signal.
