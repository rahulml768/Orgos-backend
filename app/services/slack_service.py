"""
Slack notifier — outbound messages from OrgOS to a Slack channel.

Reuses the existing Pipedream integration (the same layer that connects LinkedIn, Gmail,
etc.), so there's no new API or cost. Every call is best-effort and fire-and-forget: if
Slack isn't connected, or the send fails, it logs and moves on — a notification must never
block or break the thing it's reporting on.
"""

from __future__ import annotations

import asyncio
import threading

from app.core.config import SLACK_NOTIFY_CHANNEL
from app.core.logger import get_logger

log = get_logger(__name__)

_ACTION = "slack-send-message-to-channel"


def is_connected(company_id: str) -> bool:
    try:
        from app.repositories.integration_repository import IntegrationRepository
        from app.utils.provider_utils import is_provider_connected
        return is_provider_connected(IntegrationRepository(), company_id, "slack")
    except Exception:
        return False


def notify(company_id: str, text: str, *, channel: str | None = None) -> None:
    """Fire-and-forget a Slack message. Safe to call from anywhere, sync or async —
    returns immediately and never raises."""
    if not company_id or not (text or "").strip():
        return
    ch = (channel or SLACK_NOTIFY_CHANNEL or "general").lstrip("#")
    threading.Thread(
        target=_send_blocking, args=(company_id, text.strip(), ch), daemon=True,
    ).start()


def _send_blocking(company_id: str, text: str, channel: str) -> None:
    # Preferred path: the bot token. Same mechanism as conversational replies, so it does
    # the Markdown→mrkdwn conversion (no literal **asterisks**) and needs no extra hop. A
    # bot token speaks for exactly one workspace, so only use it when THIS company is that
    # workspace's — otherwise one company's updates could land in another's Slack.
    try:
        from app.messaging.adapters.slack import bot_team_id, post_message
        from app.messaging.links import resolve_company_id
        team = bot_team_id()
        if team and resolve_company_id("slack", team) == company_id:
            if post_message(channel, text):
                return
    except Exception as e:
        log.debug(f"Slack bot-token notify unavailable, falling back: {e}")

    # Fallback: the company's own Slack connection via Pipedream. Per-company, so it's the
    # correct path when the bot token isn't for this workspace (or isn't set at all).
    try:
        if not is_connected(company_id):
            return  # Slack not linked — nothing to do, no noise.
        from app.services.integration_action_service import IntegrationActionService
        res = asyncio.run(IntegrationActionService().execute(
            company_id, "slack", _ACTION,
            {"conversation": channel, "text": text[:3900], "mrkdwn": True},
        ))
        if not res.get("success"):
            log.warning(f"Slack notify failed: {res.get('error')}")
    except Exception as e:
        log.warning(f"Slack notify error: {e}")
