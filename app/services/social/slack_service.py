"""
Slack notifier - outbound messages from the OrgOS bot to a Slack channel.

Reuses the existing Pipedream integration (the same layer that connects LinkedIn, Gmail,
etc.), so there's no new API or cost. Every call is best-effort and fire-and-forget: if
Slack isn't connected, or the send fails, it logs and moves on - a notification must never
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
    """Fire-and-forget a Slack message. Safe to call from anywhere, sync or async -
    returns immediately and never raises."""
    if not company_id or not (text or "").strip():
        return
    ch = (channel or SLACK_NOTIFY_CHANNEL or "general").lstrip("#")
    threading.Thread(
        target=_send_blocking, args=(company_id, text.strip(), ch), daemon=True,
    ).start()


def bot_can_post_for_company(company_id: str) -> bool:
    """Whether the code-level bot is explicitly allowed to post this company's data.

    Inbound Slack still resolves to exactly one company. Outbound is allowed either for
    that exact company or for a company named in SLACK_BOT_OUTBOUND_COMPANY_IDS. The latter
    is how one deliberately shared OrgOS bot carries Agentra updates without pretending an
    `integrations` row exists, while arbitrary companies remain isolated.
    """
    try:
        from app.core.config import SLACK_BOT_OUTBOUND_COMPANY_IDS
        from app.messaging.adapters.slack import bot_team_id
        from app.messaging.links import resolve_company_id
        team = bot_team_id()
        if not team:
            return False
        return bool(
            resolve_company_id("slack", team) == company_id
            or company_id in SLACK_BOT_OUTBOUND_COMPANY_IDS
        )
    except Exception:
        return False


def bot_owns_company_workspace(company_id: str) -> bool:
    """Exact bidirectional link required for interactive Slack controls.

    An outbound allowlist is enough for a one-way digest. It is not enough for an approval
    button: Slack sends the click back with only its team id, so that team must resolve to
    the same company or the decision would enter the wrong workspace context.
    """
    try:
        from app.messaging.adapters.slack import bot_team_id
        from app.messaging.links import resolve_company_id
        team = bot_team_id()
        return bool(team and resolve_company_id("slack", team) == company_id)
    except Exception:
        return False


# Kept as a private alias for older imports. "Owns" remains the strict, bidirectional rule.
_owns_workspace = bot_owns_company_workspace


def post_approval_card(company_id: str, *, approval_id: str, title: str,
                       risk: str = "", detail: str = "", requested_by: str = "",
                       channel: str | None = None) -> bool:
    """Post an approval as interactive Approve/Reject buttons in Slack. Returns True if the
    card went up - the caller falls back to a plain text nudge when it didn't (no bot token,
    or the token isn't for this company's workspace). Fire-and-forget-safe: never raises."""
    if not (company_id and approval_id and bot_owns_company_workspace(company_id)):
        return False
    ch = (channel or SLACK_NOTIFY_CHANNEL or "general").lstrip("#")
    try:
        from app.messaging.adapters.slack import post_approval_card as _post
        return _post(ch, approval_id=approval_id, title=title, risk=risk,
                     detail=detail, requested_by=requested_by)
    except Exception as e:
        log.warning(f"Slack approval card failed: {e}")
        return False


def post_work_update(company_id: str, text: str, *, filename: str = "",
                     content: str = "", channel: str | None = None) -> None:
    """A finished-work post that carries the deliverable as a real, downloadable file.

    Posts the summary, then uploads the deliverable threaded under it, so the channel shows
    a heads-up AND the actual output is one click away - not a filename you can't open. The
    file needs the bot's files:write scope and the bot to own this workspace; when either is
    missing it degrades to a plain notify (text only). Fire-and-forget: never raises."""
    ch = (channel or SLACK_NOTIFY_CHANNEL or "general").lstrip("#")
    if not (content and filename and bot_can_post_for_company(company_id)):
        notify(company_id, text, channel=ch)   # nothing to attach, or not our workspace
        return
    threading.Thread(target=_post_work_blocking,
                     args=(company_id, text, filename, content, ch), daemon=True).start()


def _post_work_blocking(company_id: str, text: str, filename: str,
                        content: str, channel: str) -> None:
    try:
        from app.messaging.adapters.slack import post_message_full, upload_file
        resp = post_message_full(channel, text)
        if not resp.get("ok"):
            # Message itself didn't post via bot token - fall back to the normal path.
            notify(company_id, text, channel=channel)
            return
        # Thread the file under the message, using the id Slack just resolved for us.
        upload_file(resp.get("channel") or channel, filename, content,
                    title=filename, thread_ts=resp.get("ts") or "")
    except Exception as e:
        log.warning(f"Slack work update error: {e}")


def _send_blocking(company_id: str, text: str, channel: str) -> None:
    # Preferred path: the bot token. Same mechanism as conversational replies, so it does
    # the Markdown→mrkdwn conversion (no literal **asterisks**) and needs no extra hop. A
    # bot token speaks for exactly one workspace, so only use it when THIS company is that
    # workspace's - otherwise one company's updates could land in another's Slack.
    try:
        from app.messaging.adapters.slack import post_message
        if bot_can_post_for_company(company_id):
            if post_message(channel, text):
                return
    except Exception as e:
        log.debug(f"Slack bot-token notify unavailable, falling back: {e}")

    # Fallback: the company's own Slack connection via Pipedream. Per-company, so it's the
    # correct path when the bot token isn't for this workspace (or isn't set at all).
    try:
        if not is_connected(company_id):
            # Not an error, but not nothing either: this is the branch where a digest
            # reaches no Slack at all, and it used to return in total silence - so a
            # workspace that was never linked looked exactly like one that was.
            log.warning(f"Slack notify: company {company_id} has no Slack connection and "
                        f"the bot token is for a different workspace - nothing posted")
            return
        from app.services.integrations.integration_action_service import IntegrationActionService
        # to_mrkdwn, same as the bot-token path above. Without it this branch posted raw
        # Markdown: Alex writes **bold** and `## headings` by reflex, Slack's mrkdwn uses
        # single asterisks and has no headings, so every digest that went out through
        # Pipedream showed literal **asterisks** and ## hashes. It read as broken, and it
        # affected MORE companies than the working path - the bot token speaks for exactly
        # one workspace, so everybody else was on this branch.
        from app.messaging.adapters.slack_format import to_mrkdwn
        res = asyncio.run(IntegrationActionService().execute(
            company_id, "slack", _ACTION,
            {"conversation": channel, "text": _clip(to_mrkdwn(text)), "mrkdwn": True},
        ))
        if not res.get("success"):
            log.warning(f"Slack notify failed: {res.get('error')}")
    except Exception as e:
        log.warning(f"Slack notify error: {e}")


#: Pipedream's Slack action is far less generous than the bot API's 39k, and a digest is
#: routinely longer than this.
_MAX_PIPEDREAM_TEXT = 3900


def _clip(text: str) -> str:
    """Trim to the Pipedream limit on a line boundary, and SAY that it was trimmed.

    A hard `text[:3900]` cut mid-sentence - which is what this was - is indistinguishable
    from a digest that simply stopped having anything to say, so the reader has no idea the
    rest exists. Cutting at a newline also avoids severing an mrkdwn span and leaving a
    dangling asterisk that swallows the remaining formatting.
    """
    if len(text) <= _MAX_PIPEDREAM_TEXT:
        return text
    marker = "\n\n_…trimmed — open the app for the rest._"
    budget = _MAX_PIPEDREAM_TEXT - len(marker)
    cut = text[:budget]
    nl = cut.rfind("\n")
    # Only honour the line boundary if it isn't throwing away most of the message.
    if nl > budget * 0.6:
        cut = cut[:nl]
    return cut.rstrip() + marker
