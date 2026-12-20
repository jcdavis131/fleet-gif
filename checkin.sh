#!/bin/sh
# Usage: ./checkin.sh agent lane status "note"
#   status: working|done|blocked|needs_human|failed
#   or:   ./checkin.sh --micro '0d:oa=87%>oc' [agent]  (docs/PROTOCOL.md)
# MICRO=1 also prints micro code. ARCH=1 renders pipeline board instead.
# Scale: display is capped (60 cells, exceptions grouped per band with
# exact counts), so the append below stays micro (<~900B) at 100+ lanes;
# a check-in that moves cell identities, or FLEET_COMPACT_BYTES /
# FLEET_COMPACT_FRAMES budgets, triggers a compaction full render instead.
# Append-only JSONL SSOT, monotonic seq under lock. Lock timeout/missing
# flock: row spools to checkins.spool.jsonl (never dropped) exit=3; next
# successful check-in drains spool first, seqs in spool order.
set -e; cd "$(dirname "$0")"
if [ "$1" = "--micro" ]; then
  _tmp=$(mktemp -p .); trap 'rm -f "$_tmp"' EXIT
  python3 - "$2" "${3:-agent}" > "$_tmp" <<'PY'
import micro, sys
d = micro.decode(sys.argv[1])
note = d["metric"] or d["ask"] or "micro"
if d["next"]: note += " next:" + d["next"]
if d["ask"] and d["metric"]: note += " !" + d["ask"]
sys.stdout.write("\0".join([sys.argv[2], d["lane"], d["status"], note]) + "\0")
PY
  _agent=$(tr '\0' '\n' < "$_tmp" | sed -n 1p)
  _lane=$(tr '\0' '\n' < "$_tmp" | sed -n 2p)
  _status=$(tr '\0' '\n' < "$_tmp" | sed -n 3p)
  _note=$(tr '\0' '\n' < "$_tmp" | sed -n 4p)
  set -- "$_agent" "$_lane" "$_status" "$_note"
fi
case "$3" in
  working|done|blocked|needs_human|failed) ;;
  *) echo "bad status: $3" >&2; exit 2 ;;
esac
case "$1$2" in
  *[!A-Za-z0-9._/-]*|"") echo "agent/lane: [A-Za-z0-9._/-] only" >&2; exit 2 ;;
esac
[ ${#1} -le 64 ] && [ ${#2} -le 64 ] && [ ${#4} -le 1024 ] || { echo "field too long" >&2; exit 2; }
case "$1$2" in *..*) echo "agent/lane: no .." >&2; exit 2 ;; esac
spool() {
  python3 - "$1" "$2" "$3" "$4" <<'PY'
import json, os, sys, time
row = {"agent": sys.argv[1], "lane": sys.argv[2], "status": sys.argv[3],
       "note": sys.argv[4], "ts": int(time.time()), "spooled": True}
fd = os.open("checkins.spool.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
os.write(fd, (json.dumps(row) + "\n").encode()); os.fsync(fd); os.close(fd)
PY
  echo "spooled (lock unavailable): $3 $2 -> checkins.spool.jsonl; not dropped" >&2
  exit 3
}
command -v flock >/dev/null 2>&1 || spool "$1" "$2" "$3" "$4"
exec 9>.fleet-gif.lock
flock -w "${FLEET_LOCK_TIMEOUT:-10}" 9 || spool "$1" "$2" "$3" "$4"
python3 - "$1" "$2" "$3" "$4" <<'PY'
import json, os, sys, time
rows = []
if os.path.exists("checkins.spool.jsonl"):
    for line in open("checkins.spool.jsonl", errors="replace"):
        if line.strip():
            try: rows.append(json.loads(line))
            except Exception: rows.append({"agent": "error", "lane": "spool",
                "status": "failed", "note": "corrupt spool row", "ts": int(time.time())})
rows.append({"agent": sys.argv[1], "lane": sys.argv[2], "status": sys.argv[3],
             "note": sys.argv[4], "ts": int(time.time())})
seq = 0
if os.path.exists("checkins.jsonl"):
    for line in open("checkins.jsonl", errors="replace"):
        try: seq = max(seq, int(json.loads(line).get("seq", 0)))
        except Exception: pass
with open("checkins.jsonl", "a") as fh:
    for r in rows:
        seq += 1; r.pop("spooled", None); r["seq"] = seq
        fh.write(json.dumps(r) + "\n")
    fh.flush(); os.fsync(fh.fileno())
if os.path.exists("checkins.spool.jsonl"):
    os.remove("checkins.spool.jsonl")
PY
RUSTC=$(command -v rustc || echo "$HOME/.cargo/bin/rustc")
[ -x ./fleet-gif ] && [ ./fleet-gif -nt main.rs ] || "$RUSTC" -O -o fleet-gif main.rs
if [ "$MICRO" = "1" ]; then python3 micro.py enc 0 "$3" "$2"; fi
if [ "$ARCH" = "1" ]; then exec python3 arch_fleet.py render; fi
if ! ./fleet-gif append checkins.jsonl fleet.gif "$1" "$2"; then
  printf '%s %s %s\n' "$(date +%s)" "$1" "$2" >> .render-spool
  echo "render failed; row saved, debt in .render-spool; run ./update.sh" >&2
  exit 4
fi
rm -f .render-spool
