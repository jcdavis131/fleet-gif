#!/bin/sh
# Compaction full re-render, under same lock as checkin.sh.
set -e; cd "$(dirname "$0")"
command -v flock >/dev/null 2>&1 || { echo "flock required; render debt kept" >&2; exit 3; }
exec 9>.fleet-gif.lock; flock -w "${FLEET_LOCK_TIMEOUT:-10}" 9 || { echo "lock timeout; render debt kept" >&2; exit 3; }
RUSTC=$(command -v rustc || echo "$HOME/.cargo/bin/rustc")
[ -x ./fleet-gif ] && [ ./fleet-gif -nt main.rs ] || "$RUSTC" -O -o fleet-gif main.rs
./fleet-gif checkins.jsonl fleet.gif
rm -f .render-spool
