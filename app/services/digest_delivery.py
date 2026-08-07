"""Where something Alex wrote unprompted actually goes.

Alex now produces several things nobody asked for - the daily check-in, the weekly review,
and the meeting brief - and every one of them has to reach a founder who might be in Slack,
in their inbox, or in the app. That fan-out was written inside the proactive pass, so the
second kind of digest had two options: duplicate it, or quietly ship with fewer channels
than the first. Both are how a founder ends up saying "I never got that".

Every channel here is best-effort and independent. Slack not being linked must not cost the
email; a missing address must not cost the in-app copy. A digest that reached two places out
of three is a partial success - a raise here would make it a total failure.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: What each kind of unprompted mail says it IS, above its own headline. Four different
#: things land in the same inbox from the same sender, and without this they open
#: identically - a founder who sees "Zavorik AI" four times a week learns to skip all four.
_EYEBROWS = {
    "daily": "Proactive check-in",
    "weekly": "Weekly review",
    "meeting_prep": "Before your meeting",
    "meeting_followup": "After your meeting",
    "campaign_alert": "Campaign alert",
}


def owner_email(owner_id: str) -> str:
    """The founder's address, or "" if there isn't one we can reach."""
    if not owner_id:
        return ""
    try:
        from app.repositories.user_repository import UserRepository
        return ((UserRepository().get_by_user_id(owner_id) or {}).get("email") or "").strip()
    except Exception as e:
        log.debug(f"owner email lookup skipped: {e}")
        return ""


def open_chat_thread(company_id: str, body: str, *, title: str) -> str | None:
    """A chat in the app holding what Alex wrote, so the founder can answer it there.

    Slack threads, the briefings table and email all reach the founder and none of them
    can be replied to WITH ALEX. So a digest ending "next I would do X" was a dead end:
    acting on it meant opening a new chat and re-explaining the context Alex already had,
    which is why the plan usually just sat there. With the thread, "do the second one"
    lands in a conversation that already holds the whole review.

    Best effort, like every other channel here: a chat that could not be created must not
    cost the digest the three places it was going anyway.
    """
    try:
        from app.repositories.chat_repository import (
            ChatMessageRepository, ChatSessionRepository,
        )

        session = ChatSessionRepository().create_session(company_id, title=title)
        ChatMessageRepository().add(
            session["id"], "assistant", body,
            metadata={"proactive": True, "unprompted": True})
        return session.get("id")
    except Exception as e:
        log.warning(f"digest chat thread not created for {company_id}: {e}")
        return None


def deliver(
    company_id: str,
    company: dict,
    body: str,
    *,
    header: str,
    subject: str,
    kind: str = "daily",
    subject_id: str | None = None,
    want_thread: bool = False,
    chat_title: str | None = None,
) -> dict:
    """Put one digest in front of the founder everywhere we can reach them.

    `kind`/`subject_id` tag the in-app copy so the dashboard can tell a morning briefing
    from a meeting brief, and so a brief about a meeting can be traced back to it.

    `want_thread` is for the digests that ASK something rather than report it. Those need
    a thread the founder can answer in, which means posting through the bot token and
    keeping the ids Slack hands back - the ordinary notifier is fire-and-forget and cannot
    tell you where the message landed. Falls back to the ordinary path if the bot token
    isn't configured: a question delivered with no way to reply beats no question at all.

    Returns which channels took it - callers log this, because "delivered" and "delivered
    to nothing" look identical from the outside otherwise.
    """
    sent: dict = {"slack": False, "in_app": False, "email": False,
                  "whatsapp": False, "chat": False, "refs": {}}
    if not (body or "").strip():
        return sent

    # The chat comes first so every other channel can carry its link. A notification the
    # founder cannot reply to is where a good plan goes to die.
    session_id = open_chat_thread(company_id, body, title=chat_title or subject)
    if session_id:
        sent["chat"] = True
        sent["refs"]["chat"] = {"session_id": session_id}
        try:
            from app.core.config import FRONTEND_URL

            body = f"{body}\n\nContinue this: {FRONTEND_URL}/chat/{session_id}"
        except Exception as e:
            log.debug(f"digest chat link skipped: {e}")

    try:
        from app.core.config import SLACK_BRIEFING_CHANNEL
        channel = SLACK_BRIEFING_CHANNEL
        posted = False
        if want_thread:
            from app.messaging.adapters.slack import post_message_full
            res = post_message_full(channel, header + body)
            if res.get("ok"):
                # Slack resolves a channel NAME to an id here; the id is what a later
                # lookup has to match, so keep what it returned rather than what we sent.
                sent["refs"]["slack"] = {"channel_id": res.get("channel") or "",
                                         "thread_id": res.get("ts") or ""}
                posted = True
        if not posted:
            from app.services.slack_service import notify
            notify(company_id, header + body, channel=channel)
        sent["slack"] = True
    except Exception as e:
        log.debug(f"digest slack deliver skipped: {e}")

    owner = company.get("owner_id")
    if owner:
        try:
            from app.repositories.briefing_repository import BriefingRepository
            saved = BriefingRepository().save(
                company_id, owner, body, approvals_count=0, tasks_count=0,
                kind=kind, subject_id=subject_id,
            )
            sent["in_app"] = bool(saved)
        except Exception as e:
            log.debug(f"digest in-app save skipped: {e}")

        email = owner_email(owner)
        if email:
            try:
                import asyncio
                from app.core.email import send_digest_email
                # Callers run on a plain worker thread (the heartbeat's to_thread, or a
                # background thread from the manual endpoint), so there is no loop here to
                # collide with.
                asyncio.run(send_digest_email(
                    email, subject, body, eyebrow=_EYEBROWS.get(kind, "From Alex")))
                sent["email"] = True
            except Exception as e:
                log.debug(f"digest owner email skipped: {e}")

        _to_whatsapp(owner, body, sent, want_thread)

    return sent


def _to_whatsapp(owner_id: str, body: str, sent: dict, want_thread: bool) -> None:
    """The founder's phone - the one channel that reaches them away from a desk.

    Only for digests that ASK something. A daily briefing on WhatsApp is a push
    notification at 9am every morning for something they can read whenever; the meeting
    nudge is the opposite, worth a buzz precisely because it is time-bound and one line.

    Meta's 24-hour rule applies: free-form text is only allowed within a day of the
    founder's last message to us. Outside that, this fails and `whatsapp` stays False -
    which is the honest outcome. Slack, email and the app already carried it.
    """
    if not want_thread:
        return
    try:
        from app.messaging.adapters.whatsapp import configured, send_text, sent_message_id
        if not configured():
            return
        from app.repositories.user_repository import UserRepository
        phone = ((UserRepository().get_by_user_id(owner_id) or {}).get("phone_number") or "")
        if not phone.strip():
            return
        res = send_text(phone, body)
        wamid = sent_message_id(res)
        if not wamid:
            return
        from app.messaging.adapters.whatsapp import normalise_phone
        sent["whatsapp"] = True
        sent["refs"]["whatsapp"] = {"channel_id": normalise_phone(phone),
                                    "thread_id": wamid}
    except Exception as e:
        log.debug(f"digest whatsapp deliver skipped: {e}")
