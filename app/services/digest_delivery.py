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
    save_in_app: bool = True,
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
        # `save_in_app=False` is for callers that have ALREADY written their row and just
        # need the fan-out - BriefingService being the one. Without it the morning briefing
        # would be stored twice, and the second copy would re-trip its own exists_today().
        if save_in_app:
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

        _to_whatsapp(owner, body, sent, kind)

    return sent


def _to_whatsapp(owner_id: str, body: str, sent: dict, kind: str) -> None:
    """The founder's phone - the one channel that reaches them away from a desk.

    This used to be restricted to digests that ASK something, on the argument that a daily
    briefing is a 9am push for something readable whenever. That was a reasonable call and
    it is not the one the founder wants: the phone is where they actually are, and "the
    briefing never arrives on WhatsApp" was reported as a bug, repeatedly, because from the
    outside a channel that was never wired up is indistinguishable from one that is broken.
    So every digest goes now.

    Meta's 24-hour rule still applies and is the real constraint: free-form text is only
    allowed within a day of the founder's last message to us. Outside that window this
    fails, `whatsapp` stays False, and Slack/email/the app have already carried the digest.
    Sending reliably at 9am every morning needs an approved message template - that is a
    Meta-side setup step, not something this code can work around.

    Every failure here is logged at warning. It used to be `log.debug`, so a digest that
    reached nobody's phone for weeks looked exactly like one that was never meant to.
    """
    try:
        from app.messaging.adapters.whatsapp import configured, send_text, sent_message_id
        if not configured():
            log.warning(f"digest[{kind}] whatsapp: WHATSAPP_ACCESS_TOKEN / "
                        f"WHATSAPP_PHONE_NUMBER_ID not set - nothing sent")
            return
        from app.repositories.user_repository import UserRepository
        phone = ((UserRepository().get_by_user_id(owner_id) or {}).get("phone_number") or "")
        if not phone.strip():
            log.warning(f"digest[{kind}] whatsapp: owner {owner_id} has no phone number on "
                        f"their profile - nothing sent")
            return

        from app.messaging.adapters.whatsapp import normalise_phone
        digits = normalise_phone(phone)
        # Meta wants full international form. A bare national number is accepted by this
        # code, rejected by the Graph API, and the rejection reads as a generic send
        # failure - so say which of the two it is. Deliberately NOT auto-prefixed: guessing
        # the country from the digit count is the same kind of inference company_clock
        # refuses to make about timezones, and it would silently message a stranger.
        if len(digits) <= 10:
            log.warning(f"digest[{kind}] whatsapp: {owner_id}'s number has {len(digits)} "
                        f"digits and no country code - Meta will reject it. Store it in "
                        f"full international form (e.g. 91XXXXXXXXXX).")

        res = send_text(phone, body)
        wamid = sent_message_id(res)
        if not wamid:
            err = ((res or {}).get("error") or {})
            log.warning(f"digest[{kind}] whatsapp: not delivered to {owner_id} - "
                        f"{err.get('message') or res}. Outside Meta's 24-hour window this "
                        f"is expected; free-form text needs an approved template.")
            return
        sent["whatsapp"] = True
        sent["refs"]["whatsapp"] = {"channel_id": digits, "thread_id": wamid}
    except Exception as e:
        log.warning(f"digest[{kind}] whatsapp deliver failed: {e}")
