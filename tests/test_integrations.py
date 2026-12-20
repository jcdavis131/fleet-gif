#!/usr/bin/env python3
"""Integrations counterexamples: triage semantics mirror main.rs, badge
is text-not-color-alone, webhook posts only on alertable change with a
mock transport (no real network sends, no secrets anywhere)."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from integrations.triage import parse_checkins, read_checkins
from integrations.badge import badge_svg, STATE_COLORS
from integrations import webhook as W

NOW = 1_800_000_000
EX = os.path.join(ROOT, "examples", "integrations")
EX_NOW = 1797523500


def row(agent="a", lane="l", status="working", note="n", ts=NOW - 60, seq=None):
    r = {"agent": agent, "lane": lane, "status": status, "note": note, "ts": ts}
    if seq is not None:
        r["seq"] = seq
    return json.dumps(r)


def triage(*lines, now=NOW):
    return parse_checkins("\n".join(lines) + "\n", now=now)


# ---------------------------------------------------------- triage semantics
t = triage(row(lane="x", status="done"), row(lane="y", status="working"))
assert t.state == "OK" and t.label() == "!0B0W1D1", t.as_dict()
assert triage(row(status="blocked")).state == "WARN"
assert triage(row(status="needs_human")).state == "ALERT"
assert triage(row(status="failed")).state == "ALERT"
# stale working (>900s) warns; newest >3600s old alerts; future alerts
assert triage(row(ts=NOW - 901)).counts["stale"] == 1
assert triage(row(ts=NOW - 901)).state == "WARN"
assert triage(row(status="done", ts=NOW - 3601)).state == "ALERT"
assert triage(row(ts=NOW + 301)).state == "ALERT"
assert triage(row(ts=NOW + 300)).state == "OK"
# latest per agent+lane: seq is authority, replay never resurrects
t = triage(row(status="failed", seq=5), row(status="done", seq=3))
assert t.counts["failed"] == 1 and t.counts["done"] == 0, t.as_dict()
t = triage(row(status="failed", seq=3), row(status="done", seq=5))
assert t.counts["done"] == 1 and t.state == "OK", t.as_dict()
t = triage(row(status="failed", ts=NOW - 10), row(status="done", ts=NOW - 20))
assert t.counts["failed"] == 1  # legacy: older ts does not replace
# a/b + c != a + b/c (length-prefixed key, as in main.rs)
t = triage(row(agent="a/b", lane="c"), row(agent="a", lane="b/c"))
assert len(t.cells) == 2
# malformed rows are red error cells, never dropped, never first-wins
for bad in ('{"agent":"a","lane":"l","status":"done","status":"needs_human",'
            '"note":"x","ts":%d}' % (NOW - 60),          # duplicate keys
            row(status="exploded"), row(agent="a b"), row(agent=""),
            row(ts=0), row(ts=True), "not json", '{"agent":"a"', "x" * 9000):
    t = triage(row(lane="ok", status="done"), bad)
    assert t.state == "ALERT" and t.counts["errors"] == 1, (bad, t.as_dict())
    assert t.counts["failed"] == 1 and t.counts["done"] == 1, t.as_dict()
# empty file: no-data error cell, red, honest
t = parse_checkins("", now=NOW)
assert t.state == "ALERT" and t.counts["errors"] == 1
assert t.cells[0]["lane"] == "no-data"
# label/words carry every count, exact at scale
t = triage(*[row(lane="l%d" % i, status="done") for i in range(1234)])
assert "D1234" in t.label() and "1234 done" in t.words(), t.label()

# error-cell cap: retained cells bounded, failed/errors counts exact
from integrations.triage import MAX_ERROR_CELLS
t = parse_checkins("\n".join(["bad row"] * 5000) + "\n", now=NOW)
assert len(t.cells) == MAX_ERROR_CELLS, len(t.cells)
assert t.counts["failed"] == 5000 and t.counts["errors"] == 5000, t.as_dict()
assert "F5000" in t.label() and "E5000" in t.label(), t.label()
assert "5000 failed" in t.words() and t.alertable_total() == 5000
assert "+4990 more alertable lanes" in W.build_slack_payload(t)["text"]
assert "error/count:5000" in W.alertable_signature(t)
# bounded read: an over-long line is one error, later rows still read,
# an over-long blank line is skipped (main.rs order), torn tail counts
with tempfile.TemporaryDirectory() as d:
    chk = os.path.join(d, "checkins.jsonl")
    with open(chk, "wb") as fh:
        fh.write(b"x" * 200000 + b"\n")
        fh.write((row(lane="ok", status="done") + "\n").encode())
        fh.write(b" " * 20000 + b"\n")
        fh.write(b"bad-no-newline")
    t = read_checkins(chk, now=NOW)
    assert t.counts["errors"] == 2 and t.counts["failed"] == 2, t.as_dict()
    assert t.counts["done"] == 1 and t.state == "ALERT", t.as_dict()

# --------------------------------------------------------------------- badge
for status, state in (("done", "OK"), ("blocked", "WARN"),
                      ("needs_human", "ALERT")):
    svg = badge_svg(triage(row(status=status)))
    root = ET.fromstring(svg)
    assert root.get("role") == "img"
    assert state in root.get("aria-label"), svg
    assert state in svg and STATE_COLORS[state] in svg  # word AND color
    assert "<script" not in svg and "href" not in svg
svg = badge_svg(triage(row(status="blocked")))  # WARN yellow -> black ink
assert 'fill="#000000"' in svg, svg
svg = badge_svg(triage(row(status="done")), label='<fleet & "x">')
ET.fromstring(svg)  # label escaped, still well-formed
assert "<fleet" not in svg and "&lt;fleet" in svg
big = badge_svg(triage(*[row(lane="l%d" % i, status="done")
                         for i in range(1234)]))
small = badge_svg(triage(row(status="done")))
assert int(ET.fromstring(big).get("width")) > int(ET.fromstring(small).get("width"))

# ------------------------------------------------------------ payload builders
evil = triage(
    row(lane="pub", status="needs_human", note="<!channel> @everyone <@U1> `x`"),
    row(lane="pred", status="failed", note="y" * 300),
    row(lane="fan", status="blocked", note="paths"))
slack = W.build_slack_payload(evil)
assert slack["text"].startswith("fleet ALERT !1F1B1W0D0"), slack["text"]
assert "<!channel>" not in json.dumps(slack) and "&lt;!channel&gt;" in slack["text"]
assert "NEEDS-HUMAN a/pub" in slack["text"]
assert slack["blocks"][0]["text"]["text"] == "fleet ALERT !1F1B1W0D0"
assert "…" in slack["text"] and "y" * 200 not in slack["text"]  # truncated
discord = W.build_discord_payload(evil)
assert discord["allowed_mentions"] == {"parse": []}
assert "@everyone" not in discord["content"]
assert "@\u200beveryone" in discord["embeds"][0]["description"]
assert discord["embeds"][0]["color"] == 0xD22323
assert discord["content"].startswith("fleet ALERT")
# lane cap: 12 alertable -> 10 lines + "+2 more"
many = triage(*[row(lane="l%02d" % i, status="blocked") for i in range(12)])
assert "+2 more alertable lanes" in W.build_slack_payload(many)["text"]
assert W.build_slack_payload(many)["text"].count("BLOCKED") == 10

# ------------------------------------------------------------- dedupe + send
SLACK_URL = "https://hooks.slack.com/example-path"  # mock transport only


class MockTransport:
    def __init__(self, status=200):
        self.calls = []
        self.status = status

    def __call__(self, url, body, headers, timeout):
        self.calls.append((url, json.loads(body), headers, timeout))
        return self.status


with tempfile.TemporaryDirectory() as d:
    chk = os.path.join(d, "checkins.jsonl")
    state = os.path.join(d, "state.json")

    def write(*lines):
        with open(chk, "w") as fh:
            fh.write("\n".join(lines) + "\n")

    def run(send=True, transport=None, url=SLACK_URL):
        return W.run("slack", chk, state, send=send, url=url,
                     transport=transport, now=NOW)

    mock = MockTransport()
    write(row(status="done"))
    r = run(transport=mock)                       # first-run clean
    assert r["action"] == "clean-no-post" and mock.calls == [], r
    assert json.load(open(state))["signature"] == []

    write(row(status="blocked", note="paths"))
    r = run(send=False, transport=mock)           # dry-run: no send...
    assert r["action"] == "would-send" and "payload" in r, r
    assert mock.calls == []
    assert json.load(open(state))["signature"] == []  # ...state untouched

    r = run(transport=mock)                       # change into blocked
    assert r["action"] == "sent" and r["http_status"] == 200, r
    assert len(mock.calls) == 1
    url, body, headers, timeout = mock.calls[0]
    assert url == SLACK_URL and headers["Content-Type"] == "application/json"
    assert "BLOCKED a/l" in body["text"]
    assert stat.S_IMODE(os.stat(state).st_mode) == 0o600
    assert json.load(open(state))["signature"] == ["a/l:blocked"]
    assert "paths" not in open(state).read()      # no notes in state file

    write(row(status="blocked", note="different note, same lane"))
    r = run(transport=mock)                       # note-only change
    assert r["action"] == "no-change" and len(mock.calls) == 1, r

    write(row(status="needs_human", note="decide"))
    r = run(transport=mock)                       # escalation posts
    assert r["action"] == "sent" and len(mock.calls) == 2, r

    write(row(status="done"))
    r = run(transport=mock)                       # resolve: silent reset
    assert r["action"] == "clean-no-post" and len(mock.calls) == 2, r
    assert json.load(open(state))["signature"] == []

    write(row(status="failed", note="boom"))
    failing = MockTransport(status=500)
    try:
        run(transport=failing)                    # failed send...
        raise AssertionError("expected WebhookError")
    except W.WebhookError as exc:
        assert SLACK_URL not in str(exc)
    assert json.load(open(state))["signature"] == []  # ...state untouched
    r = run(transport=mock)                       # retry on next run sends
    assert r["action"] == "sent" and len(mock.calls) == 3, r

    def exploding(url, body, headers, timeout):
        raise W.WebhookError("webhook POST failed: URLError")
    write(row(lane="other", status="blocked"))
    try:
        run(transport=exploding)
        raise AssertionError("expected WebhookError")
    except W.WebhookError:
        pass
    assert json.load(open(state))["signature"] == ["a/l:failed"]

    with open(state, "w") as fh:
        fh.write("{corrupt")
    try:
        run(transport=mock)
        raise AssertionError("expected WebhookError on corrupt state")
    except W.WebhookError:
        pass

# URL validation: https + platform host, secret never echoed
for platform, url in (("slack", "http://hooks.slack.com/example"),
                      ("slack", "https://evil.example/example"),
                      ("discord", "https://hooks.slack.com/example"),
                      ("slack", "https://user:pass@hooks.slack.com/example"),
                      ("slack", ""), ("teams", SLACK_URL)):
    try:
        W.validate_webhook_url(platform, url)
        raise AssertionError("accepted %r %r" % (platform, url))
    except W.WebhookError as exc:
        assert not url or url not in str(exc), exc
assert W.validate_webhook_url("discord", "https://discord.com/example")

# ------------------------------------------------------------------ CLI paths
with tempfile.TemporaryDirectory() as d:
    chk = os.path.join(d, "checkins.jsonl")
    with open(chk, "w") as fh:
        fh.write(row(status="needs_human") + "\n")
    state = os.path.join(d, "state.json")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("FLEET_") or not k.endswith("_WEBHOOK_URL")}
    p = subprocess.run([sys.executable, os.path.join(ROOT, "integrations",
                                                     "webhook.py"),
                        "--platform", "slack", "--checkins", chk,
                        "--state", state, "--now", str(NOW)],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["action"] == "would-send"
    assert not os.path.exists(state)              # dry-run wrote nothing
    p = subprocess.run([sys.executable, os.path.join(ROOT, "integrations",
                                                     "webhook.py"),
                        "--platform", "slack", "--checkins", chk,
                        "--state", state, "--now", str(NOW), "--send"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 3 and "FLEET_SLACK_WEBHOOK_URL" in p.stderr, p
    out = os.path.join(d, "badge.svg")
    p = subprocess.run([sys.executable, os.path.join(ROOT, "integrations",
                                                     "badge.py"),
                        chk, "--out", out, "--now", str(NOW), "--json"],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["state"] == "ALERT"
    assert "ALERT" in open(out).read()
    p = subprocess.run([sys.executable, os.path.join(ROOT, "integrations",
                                                     "badge.py"),
                        os.path.join(d, "nope.jsonl")],
                       capture_output=True, text=True)
    assert p.returncode == 2, p                   # missing SSOT fails loud

# ------------------------------------------------- examples are drift-guarded
ex = read_checkins(os.path.join(EX, "synthetic-checkins.jsonl"), now=EX_NOW)
assert ex.label() == "!1F1B1W2D2" and ex.state == "ALERT", ex.as_dict()
assert open(os.path.join(EX, "badge.svg")).read() == badge_svg(ex)
assert json.load(open(os.path.join(EX, "slack-payload.json"))) == \
    W.build_slack_payload(ex)
assert json.load(open(os.path.join(EX, "discord-payload.json"))) == \
    W.build_discord_payload(ex)
assert json.load(open(os.path.join(EX, "webhook-state.example.json")))["signature"] \
    == W.alertable_signature(ex)

# ------------------------------------------- action.yml guards (text-level)
action = open(os.path.join(ROOT, "action.yml")).read()
assert "using: composite" in action
assert re.search(r"commit-back:.*?default: \"false\"", action, re.S)
# upload-artifact pinned to a full SHA (v4 tag, resolved 2026-12-20),
# never a floating tag.
assert action.count("actions/upload-artifact@"
                    "ea165f8d65b6e75b540449e92b4886f43607fa02") == 2
assert "upload-artifact@v" not in action
# canonical containment / distinct paths / .git denial / symlink refusal
for guard in ("realpath", "commonpath", "islink", '".git"',
              "distinct paths", "GITHUB_WORKSPACE"):
    assert guard in action, guard
assert "pull_request" in action and "refs/heads/" in action
assert "[skip ci]" in action and "git push origin" in action
assert "--force" not in action and "push -f" not in action
# inputs never interpolated into run: shell (env:/if:/with: only)
for line in action.splitlines():
    if "${{ inputs." in line:
        # env:/if:/with: lines, plus bare artifact-path list entries
        # (charset-validated in the render step: no newline smuggling)
        assert re.match(r"\s*(if:|with:|name:|path:|retention-days:|"
                        r"overwrite:|[A-Z_]+:|\$\{\{ inputs\.)", line), line
wf = open(os.path.join(EX, "workflow-artifact.yml")).read()
assert "contents: read" in wf and 'commit-back: "true"' not in wf
wf = open(os.path.join(EX, "workflow-commit-back.yml")).read()
assert 'commit-back: "true"' in wf and "contents: write" in wf

# --------------------------------------- webhook budget / state hardening
# Payload budget: huge agent/lane/note + escape expansion must keep
# every text field < 3000 (Discord content <= 2000, title <= 256).
huge = triage(*[row(agent="a" * 300, lane="l%d" % i + "&" * 200,
                    status="needs_human", note="&<>" * 60)
                for i in range(12)])


def all_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from all_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from all_strings(v)


for payload in (W.build_slack_payload(huge), W.build_discord_payload(huge)):
    assert all(len(x) < 3000 for x in all_strings(payload)), payload
    assert "more alertable lanes" in json.dumps(payload)
disc = W.build_discord_payload(huge)
assert len(disc["content"]) <= 2000
assert len(disc["embeds"][0]["title"]) <= 256
assert len(disc["embeds"][0]["fields"][0]["value"]) <= 1024
slk = W.build_slack_payload(huge)
assert len(slk["blocks"][0]["text"]["text"]) <= 150

# Per-platform default state: Slack must never suppress Discord.
assert W.default_state_path("slack") == ".fleet-webhook-state.slack.json"
assert W.default_state_path("discord") == ".fleet-webhook-state.discord.json"
assert W.default_state_path("slack") != W.default_state_path("discord")

with tempfile.TemporaryDirectory() as d:
    chk = os.path.join(d, "checkins.jsonl")
    with open(chk, "w") as fh:
        fh.write(row(status="done") + "\n")
    # CLI dry-run on a clean fleet writes nothing at all (no state,
    # no lock), and --send records only that platform's default file.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("FLEET_") or not k.endswith("_WEBHOOK_URL")}
    cli = [sys.executable, os.path.join(ROOT, "integrations", "webhook.py"),
           "--platform", "slack", "--checkins", chk, "--now", str(NOW)]
    p = subprocess.run(cli, capture_output=True, text=True, env=env, cwd=d)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["action"] == "clean-no-post"
    assert os.listdir(d) == ["checkins.jsonl"], os.listdir(d)
    p = subprocess.run(cli + ["--send"], capture_output=True, text=True,
                       env=env, cwd=d)
    assert p.returncode == 0, p.stderr
    assert os.path.exists(os.path.join(
        d, ".fleet-webhook-state.slack.json"))
    assert not os.path.exists(os.path.join(
        d, ".fleet-webhook-state.discord.json"))

    # save_state temp is O_EXCL/random: a pre-seeded symlink at the old
    # predictable temp name is never followed onto its target.
    state = os.path.join(d, "state.json")
    victim = os.path.join(d, "victim.txt")
    with open(victim, "w") as fh:
        fh.write("untouched")
    os.symlink(victim, state + ".tmp%d" % os.getpid())
    W.save_state(state, ["a/l:blocked"], NOW)
    assert open(victim).read() == "untouched"
    assert json.load(open(state))["signature"] == ["a/l:blocked"]
    assert stat.S_IMODE(os.stat(state).st_mode) == 0o600
    # no mkstemp leftover (the per-platform state/lock files are fine)
    assert not [f for f in os.listdir(d)
                if f.startswith(".fleet-webhook-state.")
                and not f.endswith((".json", ".json.lock"))], os.listdir(d)

    # State lock is held across send: a nonblocking flock attempt from
    # inside the transport must fail; after the cycle it succeeds.
    import fcntl
    with open(chk, "w") as fh:
        fh.write(row(lane="other", status="blocked") + "\n")
    lock_seen = []

    def probing_transport(url, body, headers, timeout):
        fd = os.open(state + ".lock", os.O_RDWR)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                lock_seen.append("free")
                fcntl.flock(fd, fcntl.LOCK_UN)
            except BlockingIOError:
                lock_seen.append("held")
        finally:
            os.close(fd)
        return 200

    r = W.run("slack", chk, state, send=True, url=SLACK_URL,
              transport=probing_transport, now=NOW)
    assert r["action"] == "sent" and lock_seen == ["held"], (r, lock_seen)
    fd = os.open(state + ".lock", os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # free again
    os.close(fd)
    # A symlinked lock file is refused, never followed.
    os.unlink(state + ".lock")
    os.symlink(victim, state + ".lock")
    try:
        W.run("slack", chk, state, send=True, url=SLACK_URL,
              transport=MockTransport(), now=NOW)
        raise AssertionError("expected WebhookError on symlinked lock")
    except W.WebhookError:
        pass
    assert open(victim).read() == "untouched"

# ------------------------------ install prefix / brew runtime lists (K4)
install_sh = open(os.path.join(ROOT, "install.sh")).read()
brew = open(os.path.join(ROOT, "packaging", "homebrew",
                         "fleet-gif.rb")).read()
for item in ("sync.py", "watch.sh", "bench_stress.py", "action.yml",
             "integrations", "rust", "examples"):
    assert item in install_sh, ("install.sh missing", item)
    assert item in brew, ("brew formula missing", item)
assert "rust/target" in install_sh  # build output excluded from prefix

# ------------------------------------------------------------ no secrets, ever
secret_re = re.compile("hooks\\.slack\\.com/" + "services/|"
                       "discord(app)?\\.com/" + "api/webhooks/")
owned = [os.path.join(ROOT, "action.yml"),
         os.path.join(ROOT, "docs", "INTEGRATIONS.md")]
for base in (os.path.join(ROOT, "integrations"), EX):
    owned += [os.path.join(base, f) for f in os.listdir(base)
              if os.path.isfile(os.path.join(base, f))]
for path in owned:
    assert not secret_re.search(open(path, errors="replace").read()), path

print("test_integrations PASS")
