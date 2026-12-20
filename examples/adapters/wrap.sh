#!/bin/sh
# wrap.sh — run any agent CLI as a fleet lane (Codex/Hermes/Claude/…).
#
#   examples/adapters/wrap.sh <agent> <lane> -- <command> [args...]
#   FLEET_GIF_HOME=/path/to/fleet-gif examples/adapters/wrap.sh codex ingest -- codex exec "fix the parser"
#
# Checks in `working` before the command, `done` on exit 0, `failed`
# (with the exit code) otherwise, and exits with the command's code.
# It never invents `blocked`/`needs_human` — only the agent knows
# that; a wrapped agent that needs a human must check in itself.
# Long runs: the agent should re-check `working` every ~15 min, or
# the cell correctly reads stalled. Polling commands (command.sh
# poll/ack, docs/COMMANDS.md) is likewise the agent's job — wrap.sh
# cannot ack a kill it does not understand.
#
# Check-in failure is VISIBLE, never swallowed: a
# WARNING goes to stderr, the command still runs (board down must not
# block work), a non-zero command code still wins, but a successful
# command whose check-in failed exits 3 so automation sees the fleet
# was blind instead of reading a clean green.
set -u
AGENT=${1:?usage: wrap.sh <agent> <lane> -- <command> [args...]}
LANE=${2:?usage: wrap.sh <agent> <lane> -- <command> [args...]}
shift 2
[ "${1:-}" = "--" ] && shift
[ $# -gt 0 ] || { echo "wrap.sh: no command given" >&2; exit 2; }

HOME_DIR=${FLEET_GIF_HOME:-$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)}
CHECKIN="$HOME_DIR/checkin.sh"
# Prefer the wrapper that puts the flock shim on PATH (macOS).
[ -x "$HOME_DIR/bin/fleet-checkin" ] && CHECKIN="$HOME_DIR/bin/fleet-checkin"

checkin_failed=0
checkin() {  # status note
  if ! "$CHECKIN" "$AGENT" "$LANE" "$1" "$2"; then
    echo "wrap.sh: WARNING check-in failed ($AGENT $LANE $1); fleet board may be blind" >&2
    checkin_failed=1
  fi
}

checkin working "started: $1"
"$@"
code=$?
if [ "$code" = 0 ]; then
  checkin done "exit 0: $1"
else
  checkin failed "exit $code: $1"
fi
if [ "$code" = 0 ] && [ "$checkin_failed" = 1 ]; then
  exit 3
fi
exit "$code"
