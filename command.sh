#!/bin/sh
# Usage: ./command.sh [--file commands.jsonl] assign|redirect|kill|ack|poll|status ...
# Thin wrapper: all validation/locking lives in command.py. Arguments are
# passed through quoted ("$@") -- notes are inert data, never shell-evaluated.
# See docs/COMMANDS.md. kill is a cooperative stop request, not a process kill.
# SPOOF WARNING: identity is self-asserted (no auth) -- any local writer
# can forge --from or ack as the target. Trusted single host only.
exec python3 "$(dirname "$0")/command.py" "$@"
