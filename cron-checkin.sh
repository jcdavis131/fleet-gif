#!/bin/sh
# cron-checkin.sh <job-id> <status> "<receipt note>"
# Scheduled-lane wrapper around checkin.sh (docs/CRON.md): agent is
# fixed to "cron", lane is the job id, render stdout is suppressed
# (FLEET_QUIET=1) so a cron body pays ~0 output tokens per run.
# Check-in failure is loud on stderr but never masks the job's own
# result: this wrapper exits 0 unless its own arguments are bad
# (exit 2). FLEET_HOME overrides the fleet-gif directory.
set -u
[ $# -eq 3 ] || { echo "usage: cron-checkin.sh <job-id> <status> \"<note>\"" >&2; exit 2; }
_home=${FLEET_HOME:-$(dirname "$0")}
if [ ! -x "$_home/checkin.sh" ]; then
  echo "cron-checkin: no executable $_home/checkin.sh; row NOT saved" >&2
  exit 0
fi
FLEET_QUIET=1 "$_home/checkin.sh" cron "$1" "$2" "$3" || \
  echo "cron-checkin: check-in failed (exit $?) for cron/$1 $2" >&2
exit 0
