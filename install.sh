#!/bin/sh
# fleet-gif installer — macOS / Linux, no sudo, idempotent.
#
#   git clone https://github.com/jcdavis131/fleet-gif.git && cd fleet-gif && ./install.sh
#
# Default: install in place (build ./fleet-gif, seed ./micro-lanes.json
# if absent). --prefix DIR copies the runtime there instead; existing
# state (checkins.jsonl, fleet.gif, micro-lanes.json) is never
# overwritten. --dry-run prints the plan and writes nothing.
# Symlinked prefix/destinations are refused (never write through a link).
#
# Network: the default install uses NO network. The only network step is
# the explicit opt-in --with-pillow (pip download); nothing else fetches.
#
# Dependencies (minimums enforced): rustc >= 1.70 (grid renderer, zero
# crates — always required: the binary is rebuilt from main.rs and only
# then executed, a pre-seeded ./fleet-gif is never trusted or run),
# python3 >= 3.8 (checkin/micro/codec), Pillow >= 10.1 for
# flowchart/board only (missing/old Pillow degrades to grid-only with a
# warning; --with-pillow pip-installs 'Pillow>=10.1,<12' to user site),
# flock (check-in locking; if absent, a python3 fcntl shim is installed
# to <prefix>/bin/flock and checkin.sh/update.sh route through it via
# <prefix>/bin/fleet-checkin / their own shim lookup — macOS ships no
# flock, so this is the normal macOS path). The built binary is stripped
# when strip(1) is available.
set -eu

DRY=0; QUIET=0; FORCE=0; WITH_PILLOW=0; FLOCK_SHIM=auto
PREFIX=${FLEET_GIF_PREFIX:-}
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --quiet) QUIET=1 ;;
    --force) FORCE=1 ;;
    --with-pillow) WITH_PILLOW=1 ;;
    --flock-shim) FLOCK_SHIM=yes ;;
    --prefix) shift; [ $# -gt 0 ] || { echo "--prefix needs a directory" >&2; exit 2; }; PREFIX=$1 ;;
    --prefix=*) PREFIX=${1#--prefix=} ;;
    -h|--help)
      sed -n '2,/^set -eu/p' "$0" | sed '$d; s/^# \{0,1\}//'
      echo "usage: ./install.sh [--dry-run] [--prefix DIR] [--force] [--with-pillow] [--flock-shim]"
      exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

SRC=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
if [ ! -f "$SRC/main.rs" ] || [ ! -f "$SRC/checkin.sh" ]; then
  echo "error: run install.sh from a fleet-gif checkout (main.rs not found next to it)." >&2
  echo "  git clone https://github.com/jcdavis131/fleet-gif.git && cd fleet-gif && ./install.sh" >&2
  exit 1
fi
[ -n "$PREFIX" ] || PREFIX=$SRC
case "$PREFIX" in "") echo "error: --prefix must not be empty" >&2; exit 2 ;; esac

say()  { [ "$QUIET" = 1 ] || printf '%s\n' "$*"; }
plan() { if [ "$DRY" = 1 ]; then say "dry-run: would $*"; else say "$*"; fi; }
warn() { say "warning: $*" >&2; }
die()  { say "error: $*" >&2; exit 1; }
# Refuse to write through symlinks: a pre-seeded link at the prefix or any
# destination must never redirect installs/state outside the prefix.
refuse_symlink() { # path
  if [ -L "$1" ]; then die "refusing symlinked path: $1 (remove the link or choose another --prefix)"; fi
}
refuse_symlink "$PREFIX"
if [ -e "$PREFIX" ] && [ ! -d "$PREFIX" ]; then die "install prefix is not a directory: $PREFIX"; fi
# Shell-quote a path for copy-paste instructions (spaces, quotes, $ safe).
shell_quote() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}
sha256_of() { # file -> hex digest (python3 is a hard dependency)
  "$PYTHON" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
}

# --- platform -------------------------------------------------------
OS=$(uname -s)
case "$OS" in
  Linux|Darwin) say "platform: $OS ($(uname -m))" ;;
  *) die "unsupported platform '$OS' — fleet-gif install supports macOS and Linux" ;;
esac

# --- dependency checks ----------------------------------------------
PYTHON=$(command -v python3 || true)
[ -n "$PYTHON" ] || die "python3 not found — install Python 3.8+ (macOS: brew install python3; Linux: your package manager), then re-run ./install.sh"
PYVER=$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
  || die "python3 $PYVER is too old — fleet-gif needs Python 3.8+"
say "python3: $PYTHON ($PYVER)"

PILLOW_SPEC='Pillow>=10.1,<12'
PILLOW=$("$PYTHON" -c 'import PIL; print(PIL.__version__)' 2>/dev/null || true)
pillow_ok() {
  [ -n "$PILLOW" ] && "$PYTHON" -c 'import PIL,sys; v=tuple(int(x) for x in PIL.__version__.split(".")[:2]); sys.exit(0 if v >= (10, 1) else 1)' 2>/dev/null
}
if pillow_ok; then
  say "Pillow: $PILLOW (flowchart/board available; need >= 10.1)"
elif [ "$WITH_PILLOW" = 1 ] && [ "$DRY" = 0 ]; then
  [ -n "$PILLOW" ] && warn "Pillow $PILLOW is too old (need >= 10.1 for sized font fallback)"
  say "Pillow: installing pinned spec to user site (this step uses the network): $PYTHON -m pip install --user '$PILLOW_SPEC'"
  if "$PYTHON" -m pip install --user "$PILLOW_SPEC" >/dev/null 2>&1 \
     && PILLOW=$("$PYTHON" -c 'import PIL; print(PIL.__version__)' 2>/dev/null) && pillow_ok; then
    say "Pillow: $PILLOW (installed to user site)"
  else
    PILLOW=""
    warn "Pillow install failed (offline or externally-managed Python?). Grid/micro still work; flowchart/board need Pillow >= 10.1: $PYTHON -m pip install --user '$PILLOW_SPEC'"
  fi
elif [ "$WITH_PILLOW" = 1 ]; then
  plan "pip install --user '$PILLOW_SPEC' (network step, --with-pillow only)"
  PILLOW=""
else
  [ -n "$PILLOW" ] && warn "Pillow $PILLOW is too old (need >= 10.1) — treating as missing for flowchart/board"
  PILLOW=""
  warn "Pillow: missing — grid/micro work without it; flowchart/board need it ($PYTHON -m pip install --user '$PILLOW_SPEC', or re-run with --with-pillow; default install uses no network)"
fi

RUSTC=$(command -v rustc || true)
[ -n "$RUSTC" ] || { [ -x "$HOME/.cargo/bin/rustc" ] && RUSTC="$HOME/.cargo/bin/rustc"; }
# Always rebuild from main.rs and compare hashes: a pre-seeded binary in
# the prefix is never executed or trusted on mtime alone.
NEED_BUILD=1
if [ -z "$RUSTC" ]; then
  die "rustc >= 1.70 not found — install Rust without sudo via https://rustup.rs (or: brew install rust), then re-run ./install.sh (an existing ./fleet-gif binary is never executed unverified)"
fi
RUSTC_VER=$("$RUSTC" --version 2>/dev/null | sed -n 's/^rustc \([0-9][0-9.]*\).*/\1/p')
[ -n "$RUSTC_VER" ] || die "cannot parse rustc version from: $RUSTC --version"
"$PYTHON" -c 'import sys; v=tuple(int(x) for x in sys.argv[1].split(".")[:2]); sys.exit(0 if v >= (1, 70) else 1)' "$RUSTC_VER" \
  || die "rustc $RUSTC_VER is too old — fleet-gif needs rustc >= 1.70"
say "rustc: $RUSTC ($RUSTC_VER; binary will be rebuilt from main.rs and hash-verified)"

FLOCK=$(command -v flock || true)
if [ -n "$FLOCK" ] && [ "$FLOCK_SHIM" != yes ]; then
  say "flock: $FLOCK"
  FLOCK_SHIM=no
else
  FLOCK_SHIM=yes
  if [ -n "$FLOCK" ]; then say "flock: $FLOCK (shim requested anyway)"
  else say "flock: not found — will install python3 fcntl shim to $PREFIX/bin/flock"; fi
fi

say "install prefix: $PREFIX$([ "$PREFIX" = "$SRC" ] && echo ' (in place)')"

# --- file copy (prefix installs only; state never overwritten) -------
# Keep in sync with the share/fleet-gif list in
# packaging/homebrew/fleet-gif.rb (tests/test_integrations.py guards both).
RUNTIME_FILES="main.rs checkin.sh cron-checkin.sh update.sh install.sh command.py command.sh micro.py codec.py
flowchart.py arch_fleet.py theme.py bench_tokens.py bench_stress.py
sync.py watch.sh doctor.py decision.py decision.sh hotspots.py bench_decision.py bench_formats.py action.yml micro-dict.json
SKILL.md README.md LICENSE NOTICE"
# Whole trees copied recursively (rust/target and __pycache__ excluded):
# examples (themes/integrations/sync fixtures), docs, the integrations
# package, and the Rust core source watch.sh builds from.
RUNTIME_DIRS="examples docs integrations rust"
EXEC_FILES="checkin.sh cron-checkin.sh update.sh install.sh command.py command.sh micro.py codec.py flowchart.py arch_fleet.py bench_tokens.py bench_stress.py sync.py watch.sh doctor.py decision.py decision.sh hotspots.py"

copy_if_changed() { # src dst
  refuse_symlink "$1"
  refuse_symlink "$2"
  # Refuse every existing destination ancestor down to the prefix, so a
  # symlinked intermediate directory cannot redirect a nested copy
  # (examples/themes/..., rust/src/...) outside the prefix. Ancestors
  # above the prefix are the caller's business (e.g. /tmp on macOS).
  _anc=$(dirname -- "$2")
  while :; do
    case "$_anc" in
      "$PREFIX"|"$PREFIX"/*) refuse_symlink "$_anc" ;;
      *) break ;;
    esac
    [ "$_anc" = "$PREFIX" ] && break
    _anc=$(dirname -- "$_anc")
  done
  if [ -e "$2" ] && [ ! -f "$2" ]; then die "destination exists and is not a regular file: $2"; fi
  if [ -f "$2" ] && cmp -s "$1" "$2"; then
    say "unchanged: $2"
  elif [ "$DRY" = 1 ]; then
    plan "copy $1 -> $2"
  else
    mkdir -p "$(dirname -- "$2")"
    cp -p "$1" "$2"
    say "installed: $2"
  fi
}

for f in $RUNTIME_FILES; do refuse_symlink "$SRC/$f"; done
# No symlinks anywhere in a copied tree (build output excluded): a link
# inside examples/ or rust/ must never pull outside content into the
# prefix, and copy_if_changed refuses destination links per file.
for d in $RUNTIME_DIRS; do
  [ -d "$SRC/$d" ] || continue
  refuse_symlink "$SRC/$d"
  _links=$(find "$SRC/$d" \( -path "$SRC/rust/target" -o -name __pycache__ \) -prune \
             -o -type l -print)
  [ -z "$_links" ] || die "refusing symlinks in runtime tree $SRC/$d: $_links"
done
if [ "$PREFIX" = "$SRC" ]; then
  for f in $RUNTIME_FILES; do refuse_symlink "$PREFIX/$f"; done
fi
for _p in "$PREFIX/fleet-gif" "$PREFIX/micro-lanes.json" "$PREFIX/checkins.jsonl" \
          "$PREFIX/fleet.gif" "$PREFIX/bin" "$PREFIX/bin/flock" \
          "$PREFIX/bin/fleet-checkin" "$PREFIX/examples" \
          "$PREFIX/examples/adapters" "$PREFIX/docs" \
          "$PREFIX/integrations" "$PREFIX/rust"; do
  refuse_symlink "$_p"
done
if [ "$PREFIX" != "$SRC" ]; then
  for f in $RUNTIME_FILES; do copy_if_changed "$SRC/$f" "$PREFIX/$f"; done
  for d in $RUNTIME_DIRS; do
    [ -d "$SRC/$d" ] || continue
    find "$SRC/$d" \( -path "$SRC/rust/target" -o -name __pycache__ \) -prune \
      -o -type f ! -name '*.pyc' -print |
    while IFS= read -r f; do
      copy_if_changed "$f" "$PREFIX/$d/${f#"$SRC/$d"/}"
    done
  done
  if [ "$DRY" = 0 ]; then
    for f in $EXEC_FILES; do chmod +x "$PREFIX/$f"; done
  fi
fi

# --- seed lane registry (never overwrite an existing one) -----------
refuse_symlink "$PREFIX/micro-lanes.json"
if [ -f "$PREFIX/micro-lanes.json" ]; then
  say "unchanged: $PREFIX/micro-lanes.json (existing lane registry kept)"
elif [ "$DRY" = 1 ]; then
  plan "seed $PREFIX/micro-lanes.json from examples/micro-lanes.json (edit lane codes for your fleet)"
else
  mkdir -p "$PREFIX"
  cp -p "$SRC/examples/micro-lanes.json" "$PREFIX/micro-lanes.json"
  say "seeded: $PREFIX/micro-lanes.json (edit lane codes for your fleet)"
fi
for state in checkins.jsonl fleet.gif; do
  [ -f "$PREFIX/$state" ] && say "unchanged: $PREFIX/$state (existing fleet state kept)"
done

# --- build grid renderer (identity: rebuild + hash, never trust mtime) --
refuse_symlink "$PREFIX/fleet-gif"
if [ -e "$PREFIX/fleet-gif" ] && [ ! -f "$PREFIX/fleet-gif" ]; then
  die "destination exists and is not a regular file: $PREFIX/fleet-gif"
fi
if [ "$DRY" = 1 ]; then
  plan "rebuild $PREFIX/fleet-gif from main.rs with $RUSTC -O, strip if available, sha256-compare with any existing binary (pre-seeded binary is never executed)"
else
  mkdir -p "$PREFIX"
  _srchash=$(sha256_of "$SRC/main.rs")
  _stamp="$PREFIX/.fleet-gif.buildinfo"; refuse_symlink "$_stamp"
  if [ "$FORCE" = 0 ] && [ -f "$PREFIX/fleet-gif" ] && [ -f "$_stamp" ] \
     && [ "$(sed -n 1p "$_stamp")" = "$_srchash" ] \
     && [ "$(sed -n 2p "$_stamp")" = "$(sha256_of "$PREFIX/fleet-gif")" ]; then
    say "unchanged: $PREFIX/fleet-gif (source+binary sha256 match recorded build; Mach-O builds are not byte-reproducible)"
  else
  _btmp=$(mktemp "$PREFIX/.fleet-gif.tmp.XXXXXX")
  trap 'rm -f "$_btmp"' EXIT
  say "building: $RUSTC -O -o <tmp> main.rs (zero crates; identity rebuild)"
  "$RUSTC" -O -o "$_btmp" "$SRC/main.rs"
  if command -v strip >/dev/null 2>&1; then
    strip "$_btmp" 2>/dev/null || warn "strip failed — binary left unstripped (larger than the stripped size in docs)"
  else
    warn "strip(1) not found — binary left unstripped (larger than the stripped size in docs)"
  fi
  chmod +x "$_btmp"
  _bhash=$(sha256_of "$_btmp")
  if [ "$FORCE" = 0 ] && [ -f "$PREFIX/fleet-gif" ] && cmp -s "$_btmp" "$PREFIX/fleet-gif"; then
    rm -f "$_btmp"
    say "unchanged: $PREFIX/fleet-gif (sha256 $_bhash; identical to fresh rebuild, verified before any execution)"
  else
    if [ -f "$PREFIX/fleet-gif" ]; then
      say "replacing: $PREFIX/fleet-gif (existing binary differed from fresh rebuild; it was not executed)"
    fi
    mv "$_btmp" "$PREFIX/fleet-gif"
    say "built: $PREFIX/fleet-gif ($(wc -c < "$PREFIX/fleet-gif" | tr -d ' ') bytes, sha256 $_bhash)"
  fi
  printf '%s\n%s\n' "$_srchash" "$(sha256_of "$PREFIX/fleet-gif")" > "$_stamp"
  trap - EXIT
  fi
fi

# --- flock shim + check-in wrapper -----------------------------------
write_if_changed() { # dst ; content on stdin
  _dst=$1; refuse_symlink "$_dst"; refuse_symlink "$(dirname -- "$_dst")"
  if [ -e "$_dst" ] && [ ! -f "$_dst" ]; then die "destination exists and is not a regular file: $_dst"; fi
  _tmp=$(mktemp)
  cat > "$_tmp"
  if [ -f "$_dst" ] && cmp -s "$_tmp" "$_dst"; then
    say "unchanged: $_dst"; rm -f "$_tmp"
  elif [ "$DRY" = 1 ]; then
    plan "write $_dst"; rm -f "$_tmp"
  else
    mkdir -p "$(dirname -- "$_dst")"
    cp "$_tmp" "$_dst"; chmod +x "$_dst"; rm -f "$_tmp"
    say "installed: $_dst"
  fi
}

if [ "$FLOCK_SHIM" = yes ]; then
  write_if_changed "$PREFIX/bin/flock" <<'SHIM'
#!/usr/bin/env python3
"""flock(1) subset shim for systems without util-linux flock (macOS).
Supports: flock [-n] [-w SECONDS] [-x|-s|-u] <fd>
          flock [-n] [-w SECONDS] [-x|-s] <file> [-c command | command...]
-n/--nonblock fails immediately if the lock is held; -w/--wait/
--timeout SECONDS bounds the wait (-w 0 is nonblocking); -s takes a
shared lock, -u unlocks an fd. Unknown options exit 2 (never treated
as a filename). The fd form locks the inherited open file description,
so the lock is held by the parent shell's fd after this process exits
— same semantics as util-linux flock."""
import fcntl, math, os, sys, time

def lock(fd, timeout, shared=False, unlock=False):
    op = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    if unlock:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, op | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
        except OSError:
            return False  # bad fd etc: fail, never spin forever

def main(argv):
    timeout, shared, unlock, i = None, False, False, 0
    def bad(msg):
        sys.stderr.write(f"flock shim: {msg}\n"); return 2
    while i < len(argv):
        a = argv[i]
        if a == "--":
            i += 1; break
        if a in ("-n", "--nonblock", "--non-blocking"):
            timeout = 0.0; i += 1; continue
        if a in ("-x", "-e", "--exclusive"):
            shared = False; i += 1; continue
        if a in ("-s", "--shared"):
            shared = True; i += 1; continue
        if a in ("-u", "--unlock"):
            unlock = True; i += 1; continue
        if a in ("-w", "--wait", "--timeout"):
            if i + 1 >= len(argv):
                return bad(f"{a} needs a seconds value")
            value, i = argv[i + 1], i + 2
        elif a.startswith(("--wait=", "--timeout=")):
            value, i = a.split("=", 1)[1], i + 1
        elif a.startswith("-") and len(a) > 1 and not a[1].isdigit():
            # combined short options, e.g. -nw 2, -n, -w2, -sx
            j, value = 1, None
            while j < len(a):
                ch = a[j]
                if ch == "n":
                    timeout = 0.0; j += 1
                elif ch in "xe":
                    shared = False; j += 1
                elif ch == "s":
                    shared = True; j += 1
                elif ch == "u":
                    unlock = True; j += 1
                elif ch == "w":
                    value = a[j + 1:]
                    if not value:
                        if i + 1 >= len(argv):
                            return bad("-w needs a seconds value")
                        value = argv[i + 1]; i += 1
                    j = len(a)
                else:
                    return bad(f"unknown option -{ch}")
            i += 1
            if value is None:
                continue
        else:
            break
        try:
            timeout = float(value)
        except (TypeError, ValueError):
            return bad(f"bad timeout {value!r}")
        if not math.isfinite(timeout) or timeout < 0:
            return bad(f"bad timeout {value!r}")
    rest = argv[i:]
    if not rest:
        return bad("missing fd/file")
    if rest[0].isdigit():
        if len(rest) != 1:
            return bad("fd form takes no command")
        return 0 if lock(int(rest[0]), timeout, shared, unlock) else 1
    if unlock:
        return bad("-u only applies to the fd form")
    try:
        fd = os.open(rest[0], os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as e:
        return bad(f"cannot open {rest[0]}: {e.strerror or e}")
    if not lock(fd, timeout, shared):
        return 1
    if len(rest) >= 2 and rest[1] == "-c":
        if len(rest) != 3:
            return bad("-c takes exactly one command string")
        os.execvp("sh", ["sh", "-c", rest[2]])
    if len(rest) >= 2:
        try:
            os.execvp(rest[1], rest[1:])
        except OSError as e:
            return bad(f"cannot exec {rest[1]}: {e.strerror or e}")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
SHIM
fi

write_if_changed "$PREFIX/bin/fleet-checkin" <<'WRAP'
#!/bin/sh
# fleet-checkin — checkin.sh with <prefix>/bin on PATH (flock shim).
BIN=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PATH="$BIN:$PATH" exec "$(dirname -- "$BIN")/checkin.sh" "$@"
WRAP

# --- smoke test (synthetic examples only; never touches real state) --
if [ "$DRY" = 1 ]; then
  plan "smoke-test: render examples/checkins.jsonl to a temp GIF and verify GIF89a header"
  [ "$WITH_PILLOW" = 1 ] || say "dry-run: default install uses no network (only --with-pillow fetches)."
  say "dry-run: no files written."
else
  _smoke=$(mktemp -d)
  trap 'rm -rf "$_smoke"' EXIT
  "$PREFIX/fleet-gif" "$SRC/examples/checkins.jsonl" "$_smoke/demo.gif" 1797523500 >/dev/null
  [ "$(head -c 6 "$_smoke/demo.gif")" = "GIF89a" ] || die "smoke test failed: renderer did not produce a GIF89a"
  (cd "$PREFIX" && FLEET_LANES="$PREFIX/micro-lanes.json" "$PYTHON" -c 'import micro, codec') \
    || die "smoke test failed: micro/codec do not import under $PYTHON"
  say "smoke test: PASS (synthetic examples render to GIF89a; micro/codec import)"
  say ""
  _qprefix=$(shell_quote "$PREFIX")
  say "installed. First check-in:"
  say "  cd $_qprefix && ./checkin.sh my-agent ingest working \"reading index\""
  say "  # then look at fleet.gif — header red = act, yellow S = ping, green/blue = leave alone"
  if [ "$FLOCK_SHIM" = yes ]; then
    say "  # no system flock: use ./bin/fleet-checkin ... (puts the shim on PATH);"
    say "  # ./update.sh finds ./bin/flock itself. Or: export PATH=$(shell_quote "$PREFIX/bin"):\$PATH"
  fi
  [ -n "$PILLOW" ] || say "  # Pillow missing/old: flowchart/board unavailable until Pillow >= 10.1 installed (grid works)"
fi
