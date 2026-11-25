"""What happened to an action the founder confirmed in chat - recorded in the thread itself.

`/chat/execute` used to send and return, writing nothing back. Two failures followed:

- Alex read the conversation as ending on "Draft ready - click Confirm", so asked to put the
  meeting on the calendar right after the founder had sent the invite email, he answered that
  the email "is still a draft". His history is the thread's text; nothing in it said "sent".
- The card was stored with the message as a pending draft and came back unsent on every
  reload, one click away from sending the same email twice.

So a confirmation now (1) claims the message that proposed it before anything is sent -
atomically, so a second click, a second tab or a reload cannot send it again - and (2) leaves
a short receipt in the thread saying what went out, to whom, or why it did not.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: A claim older than this with no outcome is a send that died mid-way (a restart, a timeout);
#: the founder may try again rather than being told "already sending" forever.
_STALE_SENDING = timedelta(minutes=2)
#: Props short enough to name in the receipt - who, what subject, which channel. The body is
#: left out: it is in the card above, and Alex needs the facts, not the email again.
_SHORT = 160


def action_key(provider: str, action_name: str, props: dict | None) -> str:
    raw = json.dumps({"p": provider, "a": action_name, "props": props or {}},
                     sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _same_action(pa: dict, provider: str, action_name: str, props: dict | None) -> bool:
    return (isinstance(pa, dict) and pa.get("provider") == provider
            and pa.get("action_name") == action_name and (pa.get("props") or {}) == (props or {}))


def receipt_text(label: str, provider: str, props: dict | None, result: dict) -> str:
    """The receipt in words - what Alex reads back on the next turn."""
    facts = [f"{k.replace('_', ' ')}: {v.strip()}" for k, v in (props or {}).items()
             if isinstance(v, str) and v.strip() and len(v) <= _SHORT and "\n" not in v.strip()]
    what = label or "the action"
    via = provider.replace("_", " ").title()
    detail = f" ({'; '.join(facts)})" if facts else ""
    if result.get("success"):
        return f"Sent via {via}, confirmed by you: {what}{detail}."
    why = str(result.get("error") or "it failed").strip()
    return f"Not sent - {what} via {via} failed: {why}"


@dataclass
class Claim:
    state: str                         # "go" | "sent" | "sending"
    message_id: str | None = None
    metadata: dict = field(default_factory=dict)
    note: str = ""


class ChatActionLedger:
    def __init__(self, messages=None):
        if messages is None:
            from app.repositories.chat_repository import ChatMessageRepository
            messages = ChatMessageRepository()
        self._messages = messages

    def _proposal(self, session_id: str, provider: str, action_name: str, props: dict | None) -> dict | None:
        """The latest message in the thread that proposed exactly this action."""
        for m in reversed(self._messages.get_by_session(session_id) or []):
            pa = (m.get("metadata") or {}).get("pending_action")
            if m.get("role") == "assistant" and _same_action(pa, provider, action_name, props):
                return m
        return None

    def begin(self, session_id: str, provider: str, action_name: str, props: dict | None,
              *, now: datetime | None = None) -> Claim:
        """Claim the proposal before sending. "sent"/"sending" mean: do not send again."""
        now = now or datetime.now(timezone.utc)
        msg = self._proposal(session_id, provider, action_name, props)
        if not msg:
            # Confirmed from a card whose message is not stored (yet): nothing to claim, but
            # the receipt is still written - Alex must still know.
            return Claim("go")
        meta = msg.get("metadata") or {}
        pa = meta["pending_action"]
        done = pa.get("executed") or {}
        if done.get("status") == "sent":
            return Claim("sent", msg["id"], meta, str(done.get("message") or "Already sent."))
        if done.get("status") == "sending":
            try:
                started = datetime.fromisoformat(str(done.get("at")))
            except ValueError:
                started = now - _STALE_SENDING
            if now - started < _STALE_SENDING:
                return Claim("sending", msg["id"], meta)
        claimed = {**meta, "pending_action": {**pa, "executed": {"status": "sending", "at": now.isoformat()}}}
        if self._messages.compare_and_set_metadata(msg["id"], session_id, meta, claimed) is None:
            return Claim("sending", msg["id"], meta)      # someone else claimed it first
        return Claim("go", msg["id"], claimed)

    def finish(self, claim: Claim, session_id: str, provider: str, action_name: str,
               props: dict | None, result: dict, *, now: datetime | None = None) -> None:
        """Mark the proposal with what happened, and leave the receipt in the thread."""
        now = now or datetime.now(timezone.utc)
        ok = bool(result.get("success"))
        pa = (claim.metadata or {}).get("pending_action") or {}
        label = str(pa.get("action_label") or action_name.replace("_", " "))
        if claim.message_id:
            outcome = ({"status": "sent", "at": now.isoformat(), "message": result.get("message") or "Sent"}
                       if ok else {"status": "failed", "at": now.isoformat(),
                                   "error": str(result.get("error") or "failed")[:300]})
            try:
                self._messages.update_metadata(claim.message_id, {"pending_action": {**pa, "executed": outcome}})
            except Exception as e:                       # the send already happened
                log.warning(f"chat action outcome not recorded on its card: {e}")
        try:
            self._messages.add(session_id, "assistant", receipt_text(label, provider, props, result),
                               metadata={"action_receipt": {
                                   "key": action_key(provider, action_name, props),
                                   "provider": provider, "action_name": action_name, "label": label,
                                   "status": "sent" if ok else "failed", "at": now.isoformat()}})
        except Exception as e:
            log.warning(f"chat action receipt not written: {e}")
