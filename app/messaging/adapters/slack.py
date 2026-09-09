"""
Slack adapter - verifies Slack's request signature and translates its two very different
ingress shapes into one canonical InboundMessage:

  Slash commands (`/orgos …`)  form-encoded, synchronous 3s window, replies via the
                               payload's response_url - no bot token needed.
  Events API (DMs, @mentions)  JSON, fire-and-forget, no reply address at all - so
                               replies go through chat.postMessage with a bot token.

The gateway sees neither difference: both arrive as InboundMessage with a `reply`
callback that already knows where to go.

Setup on the Slack side (one-time), at api.slack.com/apps:
  1. Create New App → From scratch.
  2. Basic Information → Signing Secret → SLACK_SIGNING_SECRET in .env.
  3. OAuth & Permissions → Bot Token Scopes: app_mentions:read, im:history, chat:write,
     reactions:write, users:read. Install to Workspace → copy the Bot User OAuth Token
     (xoxb-…) → SLACK_BOT_TOKEN in .env.
  4. Slash Commands → create `/orgos`, Request URL =
       https://<backend>/api/v1/messaging/slack/command
  5. Event Subscriptions → on, Request URL =
       https://<backend>/api/v1/messaging/slack/events
     → Subscribe to bot events: app_mention, message.im
  6. App Home → Messages Tab on, and tick "Allow users to send Slash commands and
     messages from the messages tab" (without it, DMs are silently disabled).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from urllib.parse import parse_qs

import httpx

from app.core.config import SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET
from app.core.logger import get_logger
from app.messaging.adapters.base import PlatformAdapter
from app.messaging.adapters.slack_format import to_mrkdwn
from app.messaging.events import InboundMessage, MessageKind, Platform

log = get_logger(__name__)

_API = "https://slack.com/api"
# Slack renders a user mention as <@U123>; strip them so the agent reads plain English.
_MENTION_RE = re.compile(r"<@[UWB][A-Z0-9]+>")
# Message subtypes that aren't a person talking to us (edits, deletions, joins, our own
# posts). Acting on these is how a bot ends up replying to itself.
_IGNORED_SUBTYPES = {
    "bot_message", "message_changed", "message_deleted", "message_replied",
    "channel_join", "channel_leave", "thread_broadcast",
}


class SlackAdapter(PlatformAdapter):

    # ── Security ──────────────────────────────────────────────────────────────

    def verify(self, headers: dict, raw_body: bytes) -> bool:
        secret = SLACK_SIGNING_SECRET
        if not secret:
            log.warning("Slack verify: SLACK_SIGNING_SECRET not set - rejecting")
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

    # ── Translation ───────────────────────────────────────────────────────────

    def parse(self, headers: dict, raw_body: bytes) -> InboundMessage | None:
        """Decode whichever shape Slack sent. Returns None for anything that isn't a
        person asking us something (handshakes, edits, our own messages)."""
        if self._is_json(headers, raw_body):
            try:
                payload = json.loads(raw_body.decode("utf-8", "replace"))
            except ValueError:
                return None
            return self._parse_event(payload)
        return self._parse_command(raw_body)

    @staticmethod
    def challenge(raw_body: bytes) -> str | None:
        """Slack proves it owns the Events URL by POSTing a one-off `url_verification`
        challenge that must be echoed back. Returns the token, or None if not a handshake."""
        try:
            payload = json.loads(raw_body.decode("utf-8", "replace"))
        except (ValueError, AttributeError):
            return None
        if payload.get("type") == "url_verification":
            return payload.get("challenge") or ""
        return None

    @staticmethod
    def is_retry(headers: dict) -> bool:
        """Slack redelivers an event if our ack was slow. The work is already running from
        the first delivery, so a retry must be dropped, not handled."""
        return bool(headers.get("x-slack-retry-num"))

    # ── Slash command (form-encoded) ──────────────────────────────────────────

    def _parse_command(self, raw_body: bytes) -> InboundMessage | None:
        # Parse the form body ourselves rather than via request.form() - that path needs
        # the python-multipart package, which isn't a dependency here, and its absence
        # 500'd every command in production.
        form = {k: v[0] for k, v in parse_qs(raw_body.decode("utf-8", "replace")).items()}
        team_id = form.get("team_id") or ""
        if not team_id:
            return None
        return InboundMessage(
            platform=Platform.SLACK,
            workspace_id=team_id,
            user_id=form.get("user_id") or "",
            user_name=form.get("user_name") or "",
            channel_id=form.get("channel_id") or "",
            text=(form.get("text") or "").strip(),
            kind=MessageKind.COMMAND,
            reply=self._make_response_url_reply(form.get("response_url") or ""),
            raw=dict(form),
        )

    # ── Events API (JSON) ─────────────────────────────────────────────────────

    def _parse_event(self, payload: dict) -> InboundMessage | None:
        if payload.get("type") != "event_callback":
            return None
        event = payload.get("event") or {}
        etype = event.get("type")
        if etype not in ("app_mention", "message"):
            return None
        # Anything with a bot identity is us or another app - never a person to answer.
        if event.get("bot_id") or event.get("subtype") in _IGNORED_SUBTYPES:
            return None
        user_id = event.get("user") or ""
        if not user_id or user_id == self._bot_user_id(payload):
            return None
        is_dm = etype == "message" and event.get("channel_type") == "im"
        thread_reply = False
        if etype == "message" and not is_dm:
            # In a channel we answer on @mention only - otherwise the bot butts into every
            # conversation it can see. The one exception is a reply inside a THREAD, which
            # may be someone answering a question we posted there. Whether it actually is
            # cannot be decided here: that needs the store of what we asked, and an adapter
            # that reads business tables is no longer just translating. So it goes up
            # tagged, and the gateway - which is where knowing things belongs - drops it if
            # the thread is not one of ours.
            if not event.get("thread_ts"):
                return None
            thread_reply = True

        channel = event.get("channel") or ""
        ts = event.get("ts") or ""
        # A DM is one continuous conversation, so the channel is the thread and replies go
        # flat - threading every DM reply would look broken. A channel mention threads
        # under the message that summoned us, keeping the channel readable.
        thread_ts = "" if is_dm else (event.get("thread_ts") or ts)
        thread_id = channel if is_dm else thread_ts

        text = _MENTION_RE.sub("", event.get("text") or "").strip()
        if not text:
            return None

        convo = _SlackConversation(channel, thread_ts, ts)
        return InboundMessage(
            platform=Platform.SLACK,
            workspace_id=payload.get("team_id") or "",
            user_id=user_id,
            user_name=self._user_name(user_id),
            channel_id=channel,
            text=text,
            kind=MessageKind.DIRECT if is_dm else MessageKind.MENTION,
            thread_id=thread_id,
            thread_reply=thread_reply,
            event_id=payload.get("event_id") or "",
            reply=convo.reply,
            ack=convo.ack,
            progress=convo.progress,
            raw=payload,
        )

    # ── Replying ──────────────────────────────────────────────────────────────

    @staticmethod
    def _make_response_url_reply(response_url: str):
        """Posts a follow-up to a slash command's response_url (valid ~30 min).
        Uses in_channel so the whole channel sees the result, not just the sender."""
        def reply(message: str) -> None:
            if not response_url:
                return
            try:
                httpx.post(response_url, json={
                    "response_type": "in_channel",
                    "text": to_mrkdwn(message)[:39000],
                }, timeout=15)
            except Exception as e:
                log.warning(f"Slack response_url post failed: {e}")
        return reply

    # ── Slack Web API ─────────────────────────────────────────────────────────

    @staticmethod
    def _call(method: str, body: dict, timeout: float = 15) -> dict:
        """One POST to the Slack Web API. Never raises - a failed reaction must not take
        down the answer it was decorating."""
        if not SLACK_BOT_TOKEN:
            log.warning(f"Slack {method} skipped: SLACK_BOT_TOKEN not set")
            return {}
        try:
            res = httpx.post(
                f"{_API}/{method}",
                headers={"Authorization": f"Bearer {SLACK_BOT_TOKEN}",
                         "Content-Type": "application/json; charset=utf-8"},
                json=body, timeout=timeout,
            )
            data = res.json()
            if not data.get("ok"):
                err = data.get("error", "?")
                # already_reacted / no_reaction are normal races on the ack emoji.
                if err not in ("already_reacted", "no_reaction"):
                    log.warning(f"Slack {method} failed: {err}")
            return data
        except Exception as e:
            log.warning(f"Slack {method} error: {e}")
            return {}

    _names: dict[str, str] = {}

    def _user_name(self, user_id: str) -> str:
        """Display name for a Slack user id, so Alex can address a person rather than a
        U0123. Needs the users:read scope; without it we just stay anonymous.

        Cached, because this runs while Slack's 3-second delivery window is ticking - and
        capped low for the same reason: a name is a nicety, and waiting on one long enough
        to miss the window would cost the whole answer. A workspace's names don't move, so
        one call per person per process is the real cost.
        """
        if not user_id:
            return ""
        if user_id in self._names:
            return self._names[user_id]
        data = self._call("users.info", {"user": user_id}, timeout=2)
        user = data.get("user") or {}
        profile = user.get("profile") or {}
        name = (profile.get("display_name") or profile.get("real_name")
                or user.get("name") or "")
        if name:
            self._names[user_id] = name
        return name

    @staticmethod
    def _bot_user_id(payload: dict) -> str:
        """Our own user id, straight from the event envelope - cheaper and more reliable
        than an auth.test call, and it's what tells a self-triggered loop from a person."""
        auths = payload.get("authorizations") or []
        return (auths[0].get("user_id") or "") if auths else ""

    @staticmethod
    def _is_json(headers: dict, raw_body: bytes) -> bool:
        ctype = (headers.get("content-type") or "").lower()
        if "application/json" in ctype:
            return True
        return raw_body[:1] == b"{"


class _SlackConversation:
    """One inbound message's reply channel, holding the ids needed to post, edit and react.

    It exists so progress() and reply() can share a single message: the first progress line
    posts it, later lines edit it in place, and the final answer edits it once more - the
    user watches one message become the result, instead of a pile of 'thinking…' posts.
    Events carry no reply address, so all of this goes through the bot token.
    """

    def __init__(self, channel: str, thread_ts: str, source_ts: str):
        self._channel = channel
        self._thread_ts = thread_ts
        self._source_ts = source_ts
        self._status_ts = ""   # the live progress/answer message, once posted

    def ack(self) -> None:
        """Native 'seen': an emoji on the user's own message."""
        if self._channel and self._source_ts:
            SlackAdapter._call("reactions.add", {
                "channel": self._channel, "timestamp": self._source_ts, "name": "eyes"})

    def progress(self, text: str) -> None:
        """Post or update the live status line. Cheap enough to call per milestone; the
        gateway decides which milestones are worth showing."""
        if not (self._channel and text):
            return
        line = f":hourglass_flowing_sand: _{text}_"
        if self._status_ts:
            SlackAdapter._call("chat.update", {
                "channel": self._channel, "ts": self._status_ts, "text": line})
        else:
            self._status_ts = self._post(line)

    def reply(self, message: str) -> None:
        """Deliver the answer. If a status message is live, morph it into the answer - one
        message from 'on it' to done - otherwise post fresh."""
        if not self._channel:
            return
        text = to_mrkdwn(message)[:39000]
        if self._status_ts:
            SlackAdapter._call("chat.update", {
                "channel": self._channel, "ts": self._status_ts, "text": text})
        else:
            self._post(text)
        self._mark_done()

    def _post(self, text: str) -> str:
        body: dict = {"channel": self._channel, "text": text, "unfurl_links": False}
        if self._thread_ts:
            body["thread_ts"] = self._thread_ts
        return SlackAdapter._call("chat.postMessage", body).get("ts", "") or ""

    def _mark_done(self) -> None:
        if not self._source_ts:
            return
        SlackAdapter._call("reactions.remove", {
            "channel": self._channel, "timestamp": self._source_ts, "name": "eyes"})
        SlackAdapter._call("reactions.add", {
            "channel": self._channel, "timestamp": self._source_ts, "name": "white_check_mark"})


# ── Outbound (proactive posts, not replies) ─────────────────────────────────────
# The bot token can post into a channel on its own - that's how Zavorik AI surfaces work it
# did without being asked (a finished task, an approval). It's the same reliable path as
# replies, with the same Markdown→mrkdwn conversion, so proactive posts read the same as
# conversational ones instead of leaking literal **asterisks**.

_bot_team_id: str | None = None


def bot_team_id() -> str:
    """The workspace this bot token belongs to. A bot token is scoped to exactly one
    workspace, so this is how a per-company notifier decides whether the bot can speak for
    that company. A successful answer is cached - it never changes for a given token. A
    failure is NOT cached: a brief Slack/network outage at process start must not disable
    every proactive post until the next deploy."""
    global _bot_team_id
    if _bot_team_id:
        return _bot_team_id
    data = SlackAdapter._call("auth.test", {}, timeout=5) if SLACK_BOT_TOKEN else {}
    found = data.get("team_id") or ""
    if found:
        _bot_team_id = found
    return found


def post_message(channel: str, text: str, *, thread_ts: str = "") -> bool:
    """Post into a channel with the bot token. `channel` may be an id (C…) or a name
    ('all-orgos-ai') - Slack resolves the name. Returns True only if Slack accepted it, so
    a caller can fall back to another path. Never raises."""
    return bool(post_message_full(channel, text, thread_ts=thread_ts).get("ok"))


def post_message_full(channel: str, text: str, *, thread_ts: str = "") -> dict:
    """Like post_message but returns Slack's full response, so a caller can read the
    resolved channel id and message ts - needed to thread a file upload under the message
    (completeUploadExternal wants a channel id, not a name)."""
    if not (SLACK_BOT_TOKEN and channel and (text or "").strip()):
        return {}
    body: dict = {"channel": channel.lstrip("#"), "text": to_mrkdwn(text)[:39000],
                  "unfurl_links": False}
    if thread_ts:
        body["thread_ts"] = thread_ts
    return SlackAdapter._call("chat.postMessage", body)


def upload_file(channel_id: str, filename: str, content, *, title: str = "",
                thread_ts: str = "") -> bool:
    """Upload a real, downloadable file to a channel via Slack's v2 upload flow
    (getUploadURLExternal → PUT bytes → completeUploadExternal). `channel_id` must be an id
    (C…), not a name - that's why callers post the message first and reuse its resolved id.
    Needs the files:write scope; without it Slack returns missing_scope and this returns
    False, leaving the text message intact. Never raises."""
    if not (SLACK_BOT_TOKEN and channel_id and filename and content):
        return False
    raw = content.encode("utf-8") if isinstance(content, str) else content
    try:
        auth = {"Authorization": f"Bearer {SLACK_BOT_TOKEN}"}
        # 1. Reserve an upload URL (this endpoint takes form params, not JSON).
        r1 = httpx.post(f"{_API}/files.getUploadURLExternal", headers=auth,
                        data={"filename": filename, "length": str(len(raw))},
                        timeout=15).json()
        if not r1.get("ok"):
            log.warning(f"Slack getUploadURLExternal failed: {r1.get('error')}")
            return False
        # 2. Send the bytes to the one-time URL.
        up = httpx.post(r1["upload_url"], files={"file": (filename, raw)}, timeout=30)
        if up.status_code >= 400:
            log.warning(f"Slack file bytes upload failed: {up.status_code}")
            return False
        # 3. Finalise and share it into the channel (JSON here).
        body: dict = {"files": [{"id": r1["file_id"], "title": title or filename}],
                      "channel_id": channel_id.lstrip("#")}
        if thread_ts:
            body["thread_ts"] = thread_ts
        r3 = httpx.post(f"{_API}/files.completeUploadExternal",
                        headers={**auth, "Content-Type": "application/json; charset=utf-8"},
                        json=body, timeout=15).json()
        if not r3.get("ok"):
            log.warning(f"Slack completeUploadExternal failed: {r3.get('error')}")
            return False
        return True
    except Exception as e:
        log.warning(f"Slack upload_file error: {e}")
        return False


# ── Interactive approvals (Block Kit) ───────────────────────────────────────────
# An approval is the one thing that genuinely needs the human, so instead of a nudge that
# sends them back to the app, we put the decision itself in Slack: a card with Approve /
# Reject buttons. Clicking runs the real action (publish the post, launch the campaign),
# then the card rewrites itself to the outcome - the loop closes without leaving chat.

def post_approval_card(channel: str, *, approval_id: str, title: str, risk: str = "",
                       detail: str = "", requested_by: str = "") -> bool:
    """Post an approval as an interactive card. The buttons carry the approval id, so the
    click that comes back is self-describing - no state to store on our side."""
    if not (SLACK_BOT_TOKEN and channel and approval_id):
        return False
    ctx = "  ·  ".join(p for p in (
        f"Risk: {risk}" if risk else "",
        f"Requested by {requested_by}" if requested_by else "",
    ) if p)
    blocks: list = [
        {"type": "section", "text": {"type": "mrkdwn",
         "text": f":hourglass_flowing_sand: *Approval needed*\n*{title}*"}},
    ]
    if detail:
        blocks.append({"type": "section", "text": {"type": "mrkdwn",
                       "text": to_mrkdwn(detail)[:2900]}})
    if ctx:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": ctx}]})
    blocks.append({
        "type": "actions", "block_id": f"approval::{approval_id}",
        "elements": [
            {"type": "button", "style": "primary", "action_id": "approve",
             "text": {"type": "plain_text", "text": "Approve"}, "value": approval_id},
            {"type": "button", "style": "danger", "action_id": "reject",
             "text": {"type": "plain_text", "text": "Reject"}, "value": approval_id},
            # Neither of the above. Most of what a reviewer wants to do with a draft is
            # change one line in it, and with two buttons the only way to say that was
            # Reject - which discards the draft and records nothing about what was wrong.
            {"type": "button", "action_id": "edit",
             "text": {"type": "plain_text", "text": "Edit"}, "value": approval_id},
        ],
    })
    body = {"channel": channel.lstrip("#"), "text": f"Approval needed: {title}",
            "blocks": blocks}
    return bool(SlackAdapter._call("chat.postMessage", body).get("ok"))


def parse_interactivity(raw_body: bytes) -> dict | None:
    """Decode a Block Kit interaction (button click). Slack sends it form-encoded as
    `payload=<json>`. Returns the fields we act on, or None if it isn't a button decision."""
    form = {k: v[0] for k, v in parse_qs(raw_body.decode("utf-8", "replace")).items()}
    raw = form.get("payload")
    if not raw:
        return None
    try:
        p = json.loads(raw)
    except ValueError:
        return None
    if p.get("type") != "block_actions":
        return None
    actions = p.get("actions") or []
    if not actions:
        return None
    action = actions[0]
    decision = action.get("action_id")           # "approve" | "reject" | "edit"
    approval_id = action.get("value") or ""
    # "edit" is not a decision and must never reach the branch that decides one - see the
    # gateway. It is allowed through here because it arrives by the same door.
    if decision not in ("approve", "reject", "edit") or not approval_id:
        return None
    user = p.get("user") or {}
    return {
        "decision": decision,
        "approval_id": approval_id,
        "workspace_id": (p.get("team") or {}).get("id") or "",
        "user_name": user.get("name") or user.get("username") or "",
        "response_url": p.get("response_url") or "",
        # Where the card is, so an edit can be asked for in a thread under it rather than
        # as a new message somewhere else in the channel.
        "channel_id": ((p.get("channel") or {}).get("id")
                       or (p.get("container") or {}).get("channel_id") or ""),
        "message_ts": ((p.get("message") or {}).get("ts")
                       or (p.get("container") or {}).get("message_ts") or ""),
        "title": ((p.get("message") or {}).get("text") or "").replace("Approval needed: ", ""),
    }


def replace_via_response_url(response_url: str, text: str) -> None:
    """Rewrite the original interactive message in place (replace_original) - this is how
    the card stops being a pending question and becomes its own outcome. Never raises."""
    if not response_url:
        return
    try:
        httpx.post(response_url, json={"replace_original": True,
                                       "text": to_mrkdwn(text)[:39000]}, timeout=10)
    except Exception as e:
        log.warning(f"Slack response_url replace failed: {e}")
