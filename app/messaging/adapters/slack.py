"""
Slack adapter — verifies Slack's request signature, turns a slash command into a
canonical InboundMessage, and replies asynchronously via the command's response_url
(no bot token needed for that).

Setup on the Slack side (one-time):
  1. api.slack.com/apps → Create New App.
  2. Slash Commands → create `/orgos`, Request URL =
       https://<your-backend>/api/v1/messaging/slack/command
  3. Basic Information → copy the Signing Secret → SLACK_SIGNING_SECRET in .env.
  4. Install the app to the workspace.
"""

from __future__ import annotations

import hashlib
import hmac
import time

import httpx

from app.core.config import SLACK_SIGNING_SECRET
from app.core.logger import get_logger
from app.messaging.adapters.base import PlatformAdapter
from app.messaging.events import InboundMessage, Platform

log = get_logger(__name__)


class SlackAdapter(PlatformAdapter):

    def verify(self, headers: dict, raw_body: bytes) -> bool:
        secret = SLACK_SIGNING_SECRET
        if not secret:
            log.warning("Slack verify: SLACK_SIGNING_SECRET not set — rejecting")
            return False
        ts = headers.get("x-slack-request-timestamp", "")
        sig = headers.get("x-slack-signature", "")
        if not ts or not sig:
            return False
        # Reject stale requests (replay protection).
        try:
            if abs(time.time() - int(ts)) > 60 * 5:
                return False
        except ValueError:
            return False
        base = b"v0:" + ts.encode() + b":" + raw_body
        digest = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
        return hmac.compare_digest(digest, sig)

    def parse(self, headers: dict, raw_body: bytes, form: dict) -> InboundMessage | None:
        # Slash command payloads are form-encoded.
        text = (form.get("text") or "").strip()
        team_id = form.get("team_id") or ""
        response_url = form.get("response_url") or ""
        if not team_id:
            return None
        return InboundMessage(
            platform=Platform.SLACK,
            workspace_id=team_id,
            user_id=form.get("user_id") or "",
            user_name=form.get("user_name") or "",
            channel_id=form.get("channel_id") or "",
            text=text,
            reply=self._make_reply(response_url),
            raw=dict(form),
        )

    @staticmethod
    def _make_reply(response_url: str):
        """A callback that posts a follow-up to Slack's response_url (valid ~30 min).
        Uses in_channel so the whole channel sees the result, not just the sender."""
        def reply(message: str) -> None:
            if not response_url:
                return
            try:
                httpx.post(response_url, json={
                    "response_type": "in_channel",
                    "text": message[:39000],
                }, timeout=15)
            except Exception as e:
                log.warning(f"Slack response_url post failed: {e}")
        return reply
