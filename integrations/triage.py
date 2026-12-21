#!/usr/bin/env python3
"""Shared triage reading of checkins.jsonl for integrations (badge/webhook).

Stdlib only. Mirrors the Rust renderer's semantics (main.rs) so the badge,
the webhook summary, and the GIF header can never disagree:

- append-only JSONL is the SSOT; latest row per agent+lane wins, with
  ``seq`` as the authority when present (legacy rows fall back to ``ts``;
  a replayed/out-of-order older row never resurrects a lane);
- a malformed row (bad JSON, duplicate keys, bad agent/lane, bad status,
  non-positive ``ts``, over-long or torn line) is an *error row*: it counts
  as one ``failed`` plus one error, never silently dropped and never
  first-wins -- a blind board must not read green. Retained error *cells*
  are capped (``MAX_ERROR_CELLS``, the 60-cell display cap) so a corrupt
  or hostile file cannot grow memory without bound, but the ``failed``
  and ``errors`` counts stay exact at any number of bad rows;
- reading is bounded/streaming: ``read_checkins`` never slurps the file,
  it reads line by line with each line capped at ``_MAX_LINE`` bytes
  (over-long lines are consumed in fixed chunks and counted as one
  error row), so peak memory tracks distinct lanes + the error-cell
  cap, not file size;
- an empty file is one synthetic ``error/no-data`` failed cell + 1 error;
- counts: needs_human / failed / blocked / working / done, plus ``stale``
  (working silent > 900 s, a subset of working) and ``errors``;
- header state: ALERT (red) if errors, no data, any needs_human/failed,
  newest check-in > 300 s in the future, or newest check-in > 3600 s old;
  else WARN (amber) if any blocked, any stale working, or newest check-in
  > 900 s old; else OK (green). The state is always also a word, never
  color alone.
"""
import json
import re
import time

STATUSES = ("working", "done", "blocked", "needs_human", "failed", "expired")
ALERTABLE = ("needs_human", "failed", "blocked")  # webhook-worthy, triage order
_ID = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_MAX_LINE = 8192  # same cap as main.rs load_cells_err (bytes there)
MAX_ERROR_CELLS = 60  # retained error cells; counts stay exact past this
_CHUNK = 65536


class Triage:
    """One fleet snapshot: latest cell per agent+lane + derived triage.

    ``extra_failed`` is the exact number of error rows beyond the
    retained error cells (see MAX_ERROR_CELLS); it folds into the
    ``failed`` count so label/words stay exact while ``cells`` is capped.
    ``newest_ts`` may exceed every retained cell's ts when a capped-out
    error row carried the newest timestamp.
    """

    def __init__(self, cells, errors, now, extra_failed=0, newest_ts=None):
        self.cells = cells          # list of dicts: agent/lane/status/note/ts/seq
        self.errors = errors
        self.extra_failed = extra_failed
        self.now = now
        counts = {"needs_human": 0, "failed": 0, "blocked": 0,
                  "working": 0, "done": 0, "stale": 0, "expired": 0}
        for c in cells:
            counts[c["status"]] += 1
            if c["status"] == "working" and now - c["ts"] > 900:
                counts["stale"] += 1
        counts["failed"] += extra_failed
        counts["errors"] = errors
        self.counts = counts
        newest = max((c["ts"] for c in cells), default=0)
        if newest_ts is not None:
            newest = max(newest, newest_ts)
        self.newest_ts = newest
        red = (errors > 0 or not cells or newest > now + 300
               or counts["needs_human"] > 0 or counts["failed"] > 0
               or (newest > 0 and now - newest > 3600))
        amber = (counts["blocked"] > 0 or counts["expired"] > 0 or counts["stale"] > 0
                 or (newest > 0 and now - newest > 900))
        self.state = "ALERT" if red else ("WARN" if amber else "OK")

    def label(self):
        """Compact header label, same shape as the GIF: !n Fn Bn Wn Dn [Sn] [En]."""
        k = self.counts
        out = "!%d" % k["needs_human"]
        if k["failed"]:
            out += "F%d" % k["failed"]
        out += "B%dW%dD%d" % (k["blocked"], k["working"], k["done"])
        if k["stale"]:
            out += "S%d" % k["stale"]
        if k["expired"]:
            out += "X%d" % k["expired"]
        if k["errors"]:
            out += "E%d" % k["errors"]
        return out

    def words(self):
        """Full-word counts for alt text / plain-text fallbacks."""
        k = self.counts
        parts = ["%d needs-human" % k["needs_human"],
                 "%d failed" % k["failed"],
                 "%d blocked" % k["blocked"],
                 "%d working" % k["working"],
                 "%d done" % k["done"]]
        if k["stale"]:
            parts.append("%d stale" % k["stale"])
        if k["expired"]:
            parts.append("%d expired" % k["expired"])
        if k["errors"]:
            parts.append("%d error rows" % k["errors"])
        return ", ".join(parts)

    def alertable_cells(self):
        """Retained needs_human/failed/blocked cells, triage order."""
        rank = {s: i for i, s in enumerate(ALERTABLE)}
        cells = [c for c in self.cells if c["status"] in rank]
        return sorted(cells, key=lambda c: (rank[c["status"]],
                                            c["agent"], c["lane"]))

    def alertable_total(self):
        """Exact alertable count, including capped-out error rows."""
        return len(self.alertable_cells()) + self.extra_failed

    def as_dict(self):
        return {"state": self.state, "label": self.label(),
                "counts": dict(self.counts), "now": self.now,
                "newest_ts": self.newest_ts, "cells": len(self.cells),
                "error_cells_retained": sum(
                    1 for c in self.cells if c["agent"] == "error"),
                "extra_failed": self.extra_failed}


def _no_dupes(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key %r" % key)
        obj[key] = value
    return obj


def _valid_row(row):
    if not isinstance(row, dict):
        return False
    agent, lane, status = row.get("agent"), row.get("lane"), row.get("status")
    ts, seq = row.get("ts"), row.get("seq", 0)
    if not (isinstance(agent, str) and _ID.match(agent)):
        return False
    if not (isinstance(lane, str) and _ID.match(lane)):
        return False
    if status not in STATUSES:
        return False
    # bool is an int subclass; True is not a timestamp.
    if not isinstance(ts, int) or isinstance(ts, bool) or ts <= 0:
        return False
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        return False
    if not isinstance(row.get("note", ""), str):
        return False
    return True


def _parse_lines(lines, now):
    latest, order, errors, error_cells, newest = {}, [], 0, 0, 0
    for line in lines:
        if not line.strip():
            continue
        row = None
        if len(line) <= _MAX_LINE and line.rstrip().endswith("}"):
            try:
                row = json.loads(line, object_pairs_hook=_no_dupes)
            except ValueError:
                row = None
        if row is None or not _valid_row(row):
            errors += 1
            ts = row.get("ts") if isinstance(row, dict) else 0
            ts = ts if isinstance(ts, int) and not isinstance(ts, bool) \
                and ts > 0 else 1
            newest = max(newest, ts)
            if error_cells < MAX_ERROR_CELLS:
                error_cells += 1
                key = "error/row%d" % errors
                order.append(key)
                latest[key] = {"agent": "error", "lane": "row%d" % errors,
                               "status": "failed", "note": "bad row",
                               "ts": ts, "seq": 0}
            continue
        cell = {"agent": row["agent"], "lane": row["lane"],
                "status": row["status"], "note": row.get("note", ""),
                "ts": row["ts"], "seq": row.get("seq", 0)}
        newest = max(newest, cell["ts"])
        key = "%d:%s/%d:%s" % (len(cell["agent"]), cell["agent"],
                               len(cell["lane"]), cell["lane"])
        if key not in latest:
            order.append(key)
            latest[key] = cell
        else:
            old = latest[key]
            replace = (cell["seq"] > old["seq"]
                       if (cell["seq"] > 0 or old["seq"] > 0)
                       else cell["ts"] >= old["ts"])
            if replace:
                latest[key] = cell
    if not order:
        errors += 1
        cells = [{"agent": "error", "lane": "no-data", "status": "failed",
                  "note": "no data", "ts": 1, "seq": 0}]
        return Triage(cells, errors, now)
    return Triage([latest[k] for k in order], errors, now,
                  extra_failed=errors - error_cells, newest_ts=newest)


def parse_checkins(text, now=None):
    """Parse JSONL text -> Triage. Pure; no I/O."""
    now = int(time.time()) if now is None else int(now)
    return _parse_lines(text.splitlines(), now)


def _bounded_lines(fh):
    """Yield decoded lines, each capped at _MAX_LINE bytes.

    An over-long line yields one over-cap sentinel (counted as exactly
    one error row by the parser) and its remainder is consumed in
    fixed-size chunks, never stored. A torn final line (no newline)
    is yielded as-is, exactly as a whole-file read would see it.
    """
    while True:
        raw = fh.readline(_MAX_LINE + 2)  # cap + newline + 1 to detect over
        if not raw:
            return
        if len(raw) > _MAX_LINE + 1 and not raw.endswith(b"\n"):
            # Over-long line: drain to its newline in bounded chunks.
            blank = not raw.strip()
            while True:
                chunk = fh.readline(_CHUNK)
                if chunk.strip():
                    blank = False
                if not chunk or chunk.endswith(b"\n"):
                    break
            # main.rs skips blank lines before the length check.
            yield "" if blank else "x" * (_MAX_LINE + 1)
            continue
        yield raw.decode("utf-8", errors="replace").rstrip("\r\n")


def read_checkins(path, now=None):
    """Read a checkins file -> Triage, streaming with bounded lines.

    A missing/unreadable file raises OSError: callers fail loudly rather
    than minting a badge or a summary for a fleet they could not read.
    """
    now = int(time.time()) if now is None else int(now)
    with open(path, "rb") as fh:
        return _parse_lines(_bounded_lines(fh), now)
