"""fleet-gif integrations: triage badge SVG + Slack/Discord webhook.

Stdlib only, no network by default. See docs/INTEGRATIONS.md.
Submodules: integrations.triage (shared SSOT reading),
integrations.badge, integrations.webhook (both runnable as
``python3 -m integrations.<name>`` or direct scripts).
"""
from .triage import Triage, parse_checkins, read_checkins

__all__ = ["Triage", "parse_checkins", "read_checkins"]
