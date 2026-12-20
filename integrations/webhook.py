#!/usr/bin/env python3
"""Slack/Discord triage webhook: post ONLY on a change into alertable state.

    # dry-run (default): prints what would happen, sends nothing,
    # and does NOT advance the dedupe state file
    python3 integrations/webhook.py --platform slack \
        --checkins checkins.jsonl

    # real send: webhook URL comes from the environment, never argv.
    # Default state is per platform (.fleet-webhook-state.slack.json /
    # .fleet-webhook-state.discord.json) so Slack and Discord dedupe
    # independently; --state overrides it (one file per channel).
    FLEET_SLACK_WEBHOOK_URL=... python3 integrations/webhook.py \
        --platform slack --checkins checkins.jsonl --send

Semantics (dedupe): the alertable signature is the sorted set of
``agent/lane:status`` for lanes in needs_human/failed/blocked. A post
happens iff that set is non-empty AND differs from the signature recorded
in the state file -- a new alertable lane, a lane escalating
blocked -> needs_human, or a lane swapping for another all post; a note
edit alone does not; resolving to clean updates the state file silently
(no "all clear" post), so a later re-alert posts again. The state file
advances only after a successful (2xx) send, or on a no-post transition;
a failed send leaves it untouched so the next run retries. A real
(--send) cycle holds an exclusive flock on ``<state>.lock`` across
load/decide/send/save, so concurrent runs cannot double-post or lose
a state advance (fcntl flock on POSIX, msvcrt lock on Windows).
Payload text is budget-truncated: every text field stays under 3000
characters (Slack block limit; Discord content/title/field limits are
tighter and honoured too), dropping lanes into the "+N more" line
rather than letting a long agent/lane/note overflow the platform.
WARNING: payload includes lane notes verbatim (truncated); use --no-notes for shared channels. Notes are truncated, control characters stripped, and mention syntax neutralized
(Slack <!channel>/@here, Discord @everyone via allowed_mentions=[]), so a
check-in note can never broadcast-ping a channel. The webhook URL is a
secret: env-only, https + platform-host allowlist, never printed, never
in error messages. Stdlib only; transport is injectable for tests.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

try:  # package import (python3 -m integrations.webhook)
    from .triage import read_checkins
except ImportError:  # direct script (python3 integrations/webhook.py)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from triage import read_checkins

PLATFORMS = ("slack", "discord")
ENV_VARS = {"slack": "FLEET_SLACK_WEBHOOK_URL",
            "discord": "FLEET_DISCORD_WEBHOOK_URL"}
_HOSTS = {"slack": {"hooks.slack.com"},
          "discord": {"discord.com", "discordapp.com",
                      "canary.discord.com", "ptb.discord.com"}}
_STATE_COLORS = {"ALERT": 0xD22323, "WARN": 0xF0D228, "OK": 0x22A046}
try:
    import fcntl
except ImportError:  # Windows: no fcntl; msvcrt byte-range lock, flock shape
    import msvcrt as _msvcrt

    class _FcntlShim:
        """flock(fd, op) over msvcrt.locking: locks byte 0 of the lock
        file (overlaps the Rust core's whole-file LockFileEx, so the
        writers still exclude each other). Contention raises
        BlockingIOError, the same signal the POSIX call sites catch;
        a blocking LOCK_EX retries until taken; LOCK_UN never raises
        (closing the handle releases the lock regardless)."""
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

        @staticmethod
        def flock(fd, op):
            raw = fd.fileno() if hasattr(fd, "fileno") else fd
            os.lseek(raw, 0, os.SEEK_SET)
            if op & _FcntlShim.LOCK_UN:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                return
            while True:
                try:
                    _msvcrt.locking(raw, _msvcrt.LK_NBLCK, 1)
                    return
                except OSError as exc:
                    if op & _FcntlShim.LOCK_NB:
                        raise BlockingIOError(
                            "lock held by another process") from exc
                    time.sleep(0.02)

    fcntl = _FcntlShim()

_MAX_LANES = 10
_MAX_NOTE = 120
_MAX_TEXT = 2999  # every payload text field stays < 3000 chars
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


class WebhookError(Exception):
    """Send/validation failure. Messages never contain the webhook URL."""


# ---------------------------------------------------------------- payloads

def _clean_note(note):
    text = _CONTROL.sub(" ", note or "").strip()
    if len(text) > _MAX_NOTE:
        text = text[:_MAX_NOTE - 1].rstrip() + "…"
    return text


def _slack_escape(text):
    # Slack mrkdwn: escaping &<> also kills <!channel> / <@U...> mentions.
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _discord_escape(text):
    # Neutralize markdown + mention syntax; allowed_mentions=[] is the
    # hard guarantee, this keeps the rendered text honest too.
    text = re.sub(r"([\\`*_~|>#])", r"\\\1", text)
    return text.replace("@everyone", "@\u200beveryone") \
               .replace("@here", "@\u200bhere")


def _truncate(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + "…"


def _summary_lines(triage, escape, notes=True):
    lines = []
    cells = triage.alertable_cells()
    for c in cells[:_MAX_LANES]:
        note = _clean_note(c["note"]) if notes else ""
        line = "%s %s/%s" % (c["status"].upper().replace("_", "-"),
                             c["agent"], c["lane"])
        if note:
            line += " — " + note
        # Escaping can expand a line several-fold (& -> &amp;); cap the
        # escaped line so agent/lane length cannot blow the budget.
        lines.append(_truncate(escape(line), 400))
    total = triage.alertable_total()  # exact incl. capped-out error rows
    if total > _MAX_LANES:
        lines.append("+%d more alertable lanes" % (total - _MAX_LANES))
    return lines


def _fit_lines(lines, total_cells, budget):
    """Join lines within ``budget`` chars, dropping tail lanes into an
    exact "+N more" suffix. ``lines`` may already end with such a
    suffix (when total_cells > _MAX_LANES); it is recomputed, never
    double-counted. Returns text of length <= budget (< 3000)."""
    body = [ln for ln in lines if not ln.startswith("+")]
    shown = len(body)
    while True:
        hidden = total_cells - shown
        parts = body[:shown]
        if hidden > 0:
            parts = parts + ["+%d more alertable lanes" % hidden]
        text = "\n".join(parts)
        if len(text) <= budget or shown == 0:
            return _truncate(text, budget)
        shown -= 1


def build_slack_payload(triage, notes=True):
    head = _truncate("fleet %s %s" % (triage.state, triage.label()), 150)
    words = _truncate(triage.words(), 500)
    lines = _summary_lines(triage, _slack_escape, notes)
    total = triage.alertable_total()
    prefix = head + " (" + words + ")"
    # Both the fallback text and the section block stay < 3000.
    body = _fit_lines(lines, total, _MAX_TEXT - len(prefix) - 1) \
        if lines else ""
    text = prefix + ("\n" + body if body else "")
    return {
        "text": _truncate(text, _MAX_TEXT),
        "blocks": [
            {"type": "header",
             "text": {"type": "plain_text", "text": head, "emoji": False}},
            {"type": "section",
             "text": {"type": "mrkdwn",
                      "text": body if body else words}},
            {"type": "context",
             "elements": [{"type": "mrkdwn", "text": words}]},
        ],
    }


def build_discord_payload(triage, notes=True):
    head = _truncate("fleet %s %s" % (triage.state, triage.label()), 256)
    words = _truncate(triage.words(), 1024)
    lines = _summary_lines(triage, _discord_escape, notes)
    total = triage.alertable_total()
    body = _fit_lines(lines, total, _MAX_TEXT) if lines else ""
    return {
        # Discord content limit is 2000, tighter than the 3000 budget.
        "content": _truncate(head + " (" + words + ")", 2000),
        "embeds": [{
            "title": head,
            "description": body if body else words,
            "color": _STATE_COLORS[triage.state],
            "fields": [{"name": "triage", "value": words,
                        "inline": False}],
        }],
        # A note must never ping: no user/role/everyone mentions parse.
        "allowed_mentions": {"parse": []},
    }


BUILDERS = {"slack": build_slack_payload, "discord": build_discord_payload}


# ------------------------------------------------------------------- dedupe

def alertable_signature(triage):
    """Sorted agent/lane:status set for alertable lanes (notes excluded).

    Past the retained error-cell cap the exact error count rides along,
    so more bad rows re-alert instead of deduping against capped cells.
    """
    sig = ["%s/%s:%s" % (c["agent"], c["lane"], c["status"])
           for c in triage.alertable_cells()]
    if triage.extra_failed:
        sig.append("error/count:%d" % triage.errors)
    return sorted(sig)


def _signature_hash(signature):
    return hashlib.sha256("\n".join(signature).encode()).hexdigest()


def load_state(path):
    """Recorded signature list, or None if no state file yet.

    A corrupt state file raises WebhookError: guessing would either spam
    the channel or swallow an alert, so fail loudly instead.
    """
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
        signature = state["signature"]
        if not isinstance(signature, list) or \
                not all(isinstance(s, str) for s in signature):
            raise ValueError("signature is not a list of strings")
        return signature
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WebhookError("cannot read dedupe state %s (%s); "
                           "fix or delete it" % (path, exc.__class__.__name__))


def default_state_path(platform):
    """Per-platform dedupe state: Slack and Discord must never share a
    state file, or whichever posts first suppresses the other."""
    if platform not in PLATFORMS:
        raise WebhookError("unknown platform %r" % (platform,))
    return ".fleet-webhook-state.%s.json" % platform


def save_state(path, signature, now):
    """Atomically record the signature. Stores lanes/status only, no notes.

    The temp file is created O_EXCL with a random name in the state
    directory (mkstemp), never a predictable path opened O_TRUNC: a
    pre-seeded symlink at a guessable temp name must not redirect the
    write onto another file. os.replace then swaps it over ``path``
    (replacing a symlinked state path itself, never its target)."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".fleet-webhook-state.",
                                dir=parent)
    try:
        os.fchmod(fd, 0o600)
        body = json.dumps({"version": 1, "signature": signature,
                           "signature_sha256": _signature_hash(signature),
                           "updated_at": now}, indent=2, sort_keys=True) + "\n"
        data = body.encode()
        while data:
            data = data[os.write(fd, data):]
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(tmp, path)
        tmp = None
    finally:
        if fd is not None:
            os.close(fd)
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


@contextlib.contextmanager
def _state_lock(path):
    """Exclusive flock on ``<state>.lock`` for one send cycle.

    Held across load/decide/send/save so two concurrent runs cannot
    both observe "changed" and double-post, or interleave state
    writes. The lock file is opened O_NOFOLLOW where available: a
    pre-seeded symlink must not redirect locking onto another file.
    Windows locks via msvcrt (see the fcntl shim at module top)."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    lock_path = path + ".lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise WebhookError("cannot open state lock %s (%s); "
                           "fix or delete it"
                           % (lock_path, exc.__class__.__name__))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def decide(triage, previous):
    """-> (action, signature). action: send | no-change | clean.

    ``previous`` is the recorded signature, or None on first run (a
    first-run alertable fleet posts: unknown -> alertable is a change).
    ``clean`` covers both first-run-clean and resolved-to-clean: record
    the empty signature, post nothing.
    """
    signature = alertable_signature(triage)
    if not signature:
        return "clean", signature
    if previous is not None and sorted(previous) == signature:
        return "no-change", signature
    return "send", signature


# ---------------------------------------------------------------- transport

def validate_webhook_url(platform, url):
    """https + platform host allowlist; returns url or raises WebhookError.

    The URL is a secret and is never echoed in the error.
    """
    if platform not in PLATFORMS:
        raise WebhookError("unknown platform %r" % (platform,))
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme != "https" or parts.hostname not in _HOSTS[platform]:
        raise WebhookError(
            "%s webhook URL must be https on %s (from $%s); refusing"
            % (platform, "/".join(sorted(_HOSTS[platform])), ENV_VARS[platform]))
    if parts.username or parts.password:
        raise WebhookError("webhook URL must not embed credentials")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx surfaces as HTTPError, never followed with the secret


def default_transport(url, body, headers, timeout):
    """POST bytes -> HTTP status int. Raises WebhookError (URL-free)."""
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            resp.read(4096)
            return resp.status
    except urllib.error.HTTPError as exc:
        raise WebhookError("webhook POST failed: HTTP %d" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WebhookError("webhook POST failed: %s"
                           % exc.__class__.__name__)


def send_payload(platform, url, payload, transport=None, timeout=10):
    """Validate + POST one payload. Returns HTTP status; raises on failure."""
    validate_webhook_url(platform, url)
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json",
               "User-Agent": "fleet-gif-webhook/0.3"}
    status = (transport or default_transport)(url, body, headers, timeout)
    if not (200 <= int(status) < 300):
        raise WebhookError("webhook POST failed: HTTP %d" % int(status))
    return int(status)


# ---------------------------------------------------------------------- run

def run(platform, checkins, state_path, send=False, url=None,
        transport=None, now=None, notes=True):
    """One dedupe cycle -> result dict (never contains the webhook URL).

    Dry-run (send=False) reports ``would-send`` with the payload and
    leaves the state file untouched -- including on a clean fleet.
    A real send advances the state file only after a 2xx;
    clean/no-change transitions record state without posting (clean)
    or leave it as-is (no-change). The whole send cycle runs under
    the state flock (see _state_lock); dry-run takes no lock and
    writes nothing.
    """
    if platform not in PLATFORMS:
        raise WebhookError("unknown platform %r" % (platform,))
    if send:
        with _state_lock(state_path):
            return _run_cycle(platform, checkins, state_path, True,
                              url, transport, now, notes)
    return _run_cycle(platform, checkins, state_path, False,
                      url, transport, now, notes)


def _run_cycle(platform, checkins, state_path, send, url, transport, now, notes):
    triage = read_checkins(checkins, now=now)
    previous = load_state(state_path)
    action, signature = decide(triage, previous)
    result = {"platform": platform, "state": triage.state,
              "label": triage.label(), "counts": dict(triage.counts),
              "signature": signature}
    if action == "clean":
        if send and previous != []:
            save_state(state_path, [], triage.now)
        result["action"] = "clean-no-post"
        return result
    if action == "no-change":
        result["action"] = "no-change"
        return result
    payload = BUILDERS[platform](triage, notes=notes)
    if not send:
        result["action"] = "would-send"
        result["payload"] = payload
        return result
    if not url:
        raise WebhookError("--send needs $%s set (env only, never argv)"
                           % ENV_VARS[platform])
    result["http_status"] = send_payload(platform, url, payload,
                                         transport=transport)
    save_state(state_path, signature, triage.now)
    result["action"] = "sent"
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--platform", choices=PLATFORMS, required=True)
    ap.add_argument("--checkins", default="checkins.jsonl")
    ap.add_argument("--state", default=None,
                    help="dedupe state file (default: per platform, "
                         ".fleet-webhook-state.<platform>.json; "
                         "lanes/status only, no notes)")
    ap.add_argument("--send", action="store_true",
                    help="actually POST (default: dry-run, state untouched)")
    ap.add_argument("--no-notes", action="store_true",
                    help="omit lane notes from payload (shared channels)")
    ap.add_argument("--now", type=int, default=None,
                    help="epoch seconds for stale/state math (default: now)")
    args = ap.parse_args(argv)
    state = args.state or default_state_path(args.platform)
    url = os.environ.get(ENV_VARS[args.platform]) if args.send else None
    try:
        result = run(args.platform, args.checkins, state,
                     send=args.send, url=url, now=args.now, notes=not args.no_notes)
    except FileNotFoundError:
        print("webhook: cannot read %s" % args.checkins, file=sys.stderr)
        return 2
    except WebhookError as exc:
        print("webhook: %s" % exc, file=sys.stderr)
        return 3
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
