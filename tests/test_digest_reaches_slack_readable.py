"""Markdown that never got converted, on the path most companies actually use.

Alex writes Markdown - `**bold**`, `## headings`, `| tables |` - because that is what the
web chat renders and what every model reaches for. Slack and WhatsApp only rhyme with it:
bold is ONE asterisk in both, neither has headings, neither has tables.

Both platforms had a converter. The bug was where it was applied:

  * `slack_service._send_blocking` converts on the bot-token path and did NOT on the
    Pipedream fallback - and a bot token speaks for exactly ONE workspace, so every other
    company was on the unconverted branch. The digest arrived showing literal `**asterisks**`
    and `## hashes`, which reads as broken software rather than as emphasis.
  * `whatsapp_format` handled headings, bullets, bold and links but never tables, so a
    Markdown table went through pipes-and-all.

Neither raised. Both look like the feature working, from the sending side.
"""

from __future__ import annotations

import pytest

from app.messaging.adapters.whatsapp_format import to_whatsapp
from app.services.social import slack_service


_TABLE = (
    "| Metric | Now | Target |\n"
    "|---|---|---|\n"
    "| Customers | 40 | 300 |\n"
    "| Site health | 66 | 90 |"
)


# ── WhatsApp ─────────────────────────────────────────────────────────────────

def test_a_table_does_not_arrive_as_pipes():
    out = to_whatsapp(_TABLE)
    assert "|" not in out, f"raw table markup survived: {out!r}"
    assert "---" not in out
    # Every value has to still be there - flattening must not lose a column.
    for value in ("Customers", "40", "300", "Site health", "66", "90"):
        assert value in out
    # And the column it belongs to has to travel with it, or the number means nothing.
    assert "Now: 40" in out and "Target: 300" in out


def test_the_row_label_is_the_emphasis():
    out = to_whatsapp(_TABLE)
    assert out.splitlines()[0].startswith("*Customers*")
    assert "**" not in out


def test_a_header_only_table_still_says_something():
    out = to_whatsapp("| A | B |\n|---|---|")
    assert "|" not in out
    assert "A" in out and "B" in out


def test_a_stray_pipe_in_prose_is_left_alone():
    """Requiring the separator row is what stops a sentence being eaten as a table."""
    text = "Revenue | costs are both up."
    assert to_whatsapp(text) == text


def test_a_horizontal_rule_is_drawn_not_left_as_dashes():
    """Literal "---" reads as Markdown that failed to render."""
    out = to_whatsapp("above\n\n---\n\nbelow")
    assert "---" not in out
    assert "─" in out


def test_a_table_inside_a_fence_is_untouched():
    """Inside a fence the raw characters are the point."""
    assert "| Metric |" in to_whatsapp(f"```\n{_TABLE}\n```")


# ── Slack: the fallback branch ───────────────────────────────────────────────

def test_the_pipedream_fallback_converts_to_mrkdwn(monkeypatch):
    """The branch every company that is not the bot token's workspace goes down."""
    posted = {}

    monkeypatch.setattr(slack_service, "is_connected", lambda cid: True)
    # Force the fallback: no bot token for this workspace.
    import app.messaging.adapters.slack as slack_adapter
    monkeypatch.setattr(slack_adapter, "bot_team_id", lambda: None)

    class _Action:
        async def execute(self, company_id, provider, action, params):
            posted.update(params)
            return {"success": True}

    import app.services.integrations.integration_action_service as ias
    monkeypatch.setattr(ias, "IntegrationActionService", _Action)

    slack_service._send_blocking("co1", "## Status\n**Revenue** is up\n- one", "general")

    text = posted.get("text", "")
    assert text, "nothing was posted"
    assert "**" not in text, f"raw Markdown bold reached Slack: {text!r}"
    assert "##" not in text, f"raw Markdown heading reached Slack: {text!r}"
    assert "*Status*" in text and "*Revenue*" in text
    assert "•" in text


# ── Slack: the length limit ──────────────────────────────────────────────────

def test_a_long_digest_says_it_was_trimmed():
    """A hard mid-sentence cut is indistinguishable from a digest that simply stopped."""
    body = "\n".join(f"line {n} " + "x" * 60 for n in range(200))
    out = slack_service._clip(body)
    assert len(out) <= slack_service._MAX_PIPEDREAM_TEXT
    assert "trimmed" in out, "the reader has no idea there is more"


def test_a_short_digest_is_untouched():
    assert slack_service._clip("all of it") == "all of it"


def test_trimming_lands_on_a_line_boundary():
    """Cutting mid-span leaves a dangling asterisk that swallows the rest of the formatting."""
    body = "\n".join(f"*bold line {n}*" for n in range(600))
    out = slack_service._clip(body)
    kept = out.split("\n\n_…trimmed")[0]
    assert kept.count("*") % 2 == 0, f"odd number of asterisks - a span was severed: {kept[-60:]!r}"
