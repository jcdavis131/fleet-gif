# Scheduled lanes (cron) — check-in wiring

A scheduled job is a fleet lane that only exists while it runs.
Wire it so the GIF shows its last terminal state, not a fake
"working" that ages into stale-yellow between runs.

## The pattern (copy into the cron body, ~35 tokens)

```text
Fleet check-in at END of run only:
~/fleet-gif/cron-checkin.sh <job-id> done|failed|blocked|needs_human "<one-line receipt with numbers>"
```

Rules:

- **Terminal only.** Short jobs never check in `working` at start:
  the lane would sit yellow-stale (>15 min) until the next run and
  train the human to ignore stale. Exception: a job that runs
  >15 min checks in `working` at start *and* terminal at end.
- **Lane = job id, agent = `cron`** (the wrapper fixes this), so
  the lane is findable from the scheduler and vice versa.
- **Note = receipt, not intent.** Counts/outcome of *this* run
  (`"412 rows, 0 errors"`), never "starting refresh". A failed or
  blocked run says the exact blocker/ask.
- **Never fake.** If the run did not finish, the status is
  `failed`/`blocked`, not `done`. No check-in at all beats a
  guessed one; silence + the scheduler's run history is honest.
- **Quiet by construction.** `cron-checkin.sh` sets
  `FLEET_QUIET=1`: zero stdout on success (~110 B / ~25 tokens
  saved per run vs the render line), failures still loud on
  stderr, and the wrapper never masks the job's own exit result.
- **One lane per job.** Do not fan a job out into sub-lanes;
  sub-steps belong in the note. Done lanes collapse in the
  display, so dozens of daily/weekly lanes cost no glance space.

## Which jobs to wire

| wire | skip |
|---|---|
| data refreshes, evals, collectors, digests, watchers that can fail silently | heartbeat/minutely ticks (noise; the tick *is* the signal) |
| anything whose silent death would be noticed late | pure reminders/notifications to a human |
| long-running (>15 min) jobs: start + terminal | the fleet triage job itself (it already reports the board) |

## Audit recipe (any scheduler)

1. List enabled jobs; grep their bodies for `checkin.sh` /
   `cron-checkin.sh`. Wired = mentions either.
2. For each unwired job, classify with the table above. Wiring is
   a body edit in the scheduler — this repo ships the pattern and
   helper only; it never edits your scheduler for you.
3. After wiring, the lane appears on the next run's terminal
   check-in. Verify in `checkins.jsonl` (`"agent":"cron"` rows),
   not by trusting the body text.

## Helper

```sh
./cron-checkin.sh nightly-refresh done "412 rows, 0 errors"
FLEET_HOME=~/fleet-gif ./cron-checkin.sh nightly-refresh failed "source 429"
```

Exit 2 on bad arguments; otherwise 0 (check-in failure prints to
stderr). Direct equivalent without the helper:
`FLEET_QUIET=1 ./checkin.sh cron <job-id> <status> "<note>"`.
