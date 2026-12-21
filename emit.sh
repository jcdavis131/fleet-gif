#!/bin/sh
# Usage: ./emit.sh agent lane status "note" [--file checkins.jsonl]
# Rust-default heartbeat into checkins.jsonl (same SSOT as checkin.sh).
# Uses rust/target/release/fleet-gif emit only if newer than rust sources;
# otherwise labelled checkin.sh fallback. --file honored on both paths
# (fallback only supports the default file and says so).
set -e; _dir=$(dirname "$0"); cd "$_dir"
_file=checkins.jsonl
case " $* " in *" --file "*) _file=$(printf '%s' "$*" | sed 's/.*--file[= ]//;s/ .*//');; esac
_bin="rust/target/release/fleet-gif"
_fresh=0
if [ -x "$_bin" ] && [ -z "$(find rust/src rust/Cargo.toml -newer "$_bin" -print 2>/dev/null | head -1)" ]; then _fresh=1; fi
if [ "$_fresh" = 1 ]; then
  case " $* " in *" --file "*) exec "$_bin" emit "$@";; *) exec "$_bin" emit "$@" --file checkins.jsonl;; esac
fi
echo "emit: rust binary missing/stale (cd rust && cargo build --release); using checkin.sh fallback" >&2
if [ "$_file" != checkins.jsonl ]; then echo "emit: fallback cannot honor --file $_file" >&2; exit 2; fi
case "$3" in working|done|blocked|needs_human|needs-human|failed|expired) ;;
  *) echo "bad status: $3" >&2; exit 2;; esac
exec ./checkin.sh "$1" "$2" "$3" "$4"
