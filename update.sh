#!/bin/sh
# Compaction full re-render, under same lock as checkin.sh.
# Re-sorts triage order, regroups at scale (60-cell cap), refreshes every
# cell's stale/freshness state and the header stamp. Bounded canvas at
# any fleet size; run occasionally or when append reports compaction.
#
# Locking: the installer shim at ./bin/flock if present (macOS path —
# no PATH setup needed), else system flock, else exit 3 with render
# debt kept. Binary identity: ./fleet-gif is rebuilt from main.rs to a
# temp file and hash-compared; a pre-seeded binary is never executed
# unverified (rustc >= 1.70 required, as in install.sh).
set -e; cd "$(dirname "$0")"
if [ -x ./bin/flock ]; then
  FLOCK=./bin/flock
elif command -v flock >/dev/null 2>&1; then
  FLOCK=flock
else
  echo "flock required (no system flock, no ./bin/flock shim; run ./install.sh); render debt kept" >&2
  exit 3
fi
for _p in ./fleet-gif ./bin ./bin/flock ./.fleet-gif.lock ./fleet.gif; do
  if [ -L "$_p" ]; then
    echo "refusing symlinked $_p; render debt kept" >&2; exit 3
  fi
done
exec 9>.fleet-gif.lock
"$FLOCK" -w "${FLEET_LOCK_TIMEOUT:-10}" 9 || { echo "lock timeout; render debt kept" >&2; exit 3; }
RUSTC=$(command -v rustc || echo "$HOME/.cargo/bin/rustc")
if [ ! -x "$RUSTC" ]; then
  echo "rustc >= 1.70 required to verify ./fleet-gif identity; render debt kept" >&2
  exit 3
fi
_tmp=$(mktemp ./.fleet-gif.tmp.XXXXXX)
trap 'rm -f "$_tmp"' EXIT
"$RUSTC" -O -o "$_tmp" main.rs
if command -v strip >/dev/null 2>&1; then strip "$_tmp" 2>/dev/null || true; fi
chmod +x "$_tmp"
if [ -f ./fleet-gif ] && cmp -s "$_tmp" ./fleet-gif; then
  rm -f "$_tmp"  # identical to fresh rebuild: verified, keep existing
else
  mv "$_tmp" ./fleet-gif  # differed/absent: replace, never ran the old one
fi
trap - EXIT
./fleet-gif checkins.jsonl fleet.gif
rm -f .render-spool
