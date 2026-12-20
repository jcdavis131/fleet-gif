#!/bin/sh
# Usage: ./decision.sh [--decisions decisions.jsonl] [--checkins checkins.jsonl]
#          queue|critical-path|stall|budget|digest|auto-unblock [--apply]|
#          next [--apply]|act approve|reject|redirect ID|what-if ID|audit|undo ID
# Thin wrapper: all logic in decision.py (pure stdlib). auto-unblock and
# next are dry-run unless --apply. Arguments pass through quoted ("$@") --
# notes/questions are inert data, never shell-evaluated.
exec python3 "$(dirname "$0")/decision.py" "$@"
