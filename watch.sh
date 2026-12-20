#!/bin/sh
# Usage: ./watch.sh [checkins.jsonl] [watch flags...]
# Live terminal triage view (docs/WATCH.md): triage header + ACT line,
# urgency-sorted lanes, refreshes when checkins.jsonl changes.
#   j/k focus exceptions   J/K step one lane   t triage-only
#   a ack pending command (confirm first, via ./command.sh)
#   c assign prompt (note via ./command.sh)    q quit
# Builds the zero-dependency Rust core if missing/stale, then execs
# `fleet-gif-core watch`. The sibling fleet.gif is re-rendered on
# every change unless --no-render is passed. Relative paths are
# resolved from the caller's cwd, not this script's directory.
set -e
case " $* " in *" --help "*|*" -h "*) echo "usage: ./watch.sh [checkins.jsonl] [--once] [--no-render]  keys j/k/J/K t a c q (docs/WATCH.md)"; exit 0;; esac
_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

# First non-flag argument is the check-ins file; the rest are watch
# flags forwarded verbatim (argv, never shell-evaluated).
_checkins="$_dir/checkins.jsonl"
if [ $# -gt 0 ]; then
  case "$1" in
    -*) ;;
    *) _checkins=$1; shift ;;
  esac
fi

_bin="$_dir/rust/target/release/fleet-gif-core"
_stale=0
if [ ! -x "$_bin" ]; then
  _stale=1
elif [ -n "$(find "$_dir/rust/src" "$_dir/rust/Cargo.toml" -newer "$_bin" -print 2>/dev/null | head -1)" ]; then
  _stale=1
fi
if [ "$_stale" = 1 ]; then
  _cargo=$(command -v cargo || echo "$HOME/.cargo/bin/cargo")
  if [ -x "$_cargo" ]; then
    echo "watch: building fleet-gif-core (release)..." >&2
    (cd "$_dir/rust" && "$_cargo" build --release --quiet)
  elif [ ! -x "$_bin" ]; then
    echo "watch: cargo required to build rust/ core (no prebuilt $_bin)" >&2
    exit 2
  else
    echo "watch: warning: cargo not found; using possibly stale $_bin" >&2
  fi
fi

# Default command lane + identity; explicit flags later in "$@" win
# for --command-sh/--from (binary takes the last occurrence).
exec "$_bin" watch "$_checkins" --command-sh "$_dir/command.sh" "$@"
