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


class _SkipBroadcast(Exception):
    """Not an error - the caller said this one is not for a shared channel."""

#: What each kind of unprompted mail says it IS, above its own headline. Four different
#: things land in the same inbox from the same sender, and without this they open
#: identically - a founder who sees "Agentra" four times a week learns to skip all four.
_EYEBROWS = {
    # Status snapshot: overdue, calendar, approvals. Not the pass that acts.
    "daily": "Morning briefing",
    # The pass that uses tools: what Alex handled + what still needs you.
    "proactive": "Alex's update",
    "proactive_work": "Alex prepared this for you",
    # A step of a plan the founder set, done on its day (initiative_runner).
    "initiative": "Your plan moved",
    "routine": "Your routine ran",          # one run of work the founder set to repeat
    "ai_visibility": "AI visibility this week",   # how often AI answer engines name the company
    "weekly": "Weekly review",
    "meeting_prep": "Before your meeting",
    "meeting_followup": "After your meeting",
    "campaign_alert": "Campaign alert",
    # The one that arrives unprompted seconds after a mailbox is connected. Named so
    # it does not open looking like the morning check-in it is not.
    "mailbox_first_read": "What I found in your mailbox",
}


#: Hosts that only mean something on the machine the code is running on. A link to one of
#: these in a founder's inbox is not a broken link they can report - it looks like a working
#: one until they tap it.
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal")


def reachable(url: str) -> bool:
    """Whether a URL means anything to somebody who is not us.

    Used before putting any link into mail that leaves this machine. `FRONTEND_URL` falls
    back to localhost when it is not configured, which is correct for a developer and
    invisible in a deployment that forgot to set it - the digest still sends, still looks
    complete, and carries a link only its own server can open.
    """
    from urllib.parse import urlparse

    try:
        host = (urlparse((url or "").strip()).hostname or "").lower()
    except Exception:
        return False
    return bool(host) and host not in _LOCAL_HOSTS and not host.endswith(".local")


def brand(company: dict | None) -> str:
    """Whose mail this is: the founder's own company, not the product that sent it.

    Every unprompted digest used to open with this product's name, hardcoded in six places.
    That is the right name for exactly one workspace - ours - and the wrong one for every
    customer, whose founder opens their morning briefing to see a vendor's brand above their
    own numbers. It reads as software talking about itself.

    Returns "" when a company has no name recorded, and the callers then say what the mail
    IS without claiming a name. An empty heading is honest; a placeholder is not.
    """
    return ((company or {}).get("name") or "").strip()


def is_new_company(company: dict | None, days: int = 3) -> bool:
    """Signed up in the last few days. A first week of reports is read in the app, where the
    founder is already looking; an inbox that fills the minute they sign up teaches them to
    ignore it."""
    from datetime import datetime, timedelta, timezone
    try:
        made = datetime.fromisoformat(str((company or {}).get("created_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return False
    if made.tzinfo is None:
        made = made.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - made < timedelta(days=days)


def titled(company: dict | None, what: str) -> str:
    """`"Northwind - morning briefing"`, or just `"Morning briefing"` when we have no name."""
    name = brand(company)
    return f"{name} - {what}" if name else what[:1].upper() + what[1:]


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


def chosen_updates_email(company: dict) -> str:
    """The address the workspace set for its updates, read off the row in hand; "" when none."""
    return str((company or {}).get("updates_email") or "").strip()


def updates_address(company: dict) -> str:
    """Where the founder's updates are mailed: the address set for them, else the owner's login email.
    Identity checks (is this attendee the founder?) keep using owner_email; only delivery moves."""
    company = company or {}
    chosen = chosen_updates_email(company)
    if not chosen and "updates_email" not in company and company.get("id"):
        chosen = _stored_updates_email(str(company["id"]))    # callers often pass a partial row
    return chosen or owner_email(company.get("owner_id") or "")


def _stored_updates_email(company_id: str) -> str:
    """The saved address, or "" - also before migration 155, when the column does not exist."""
    try:
        import uuid
        uuid.UUID(company_id)                                  # not a workspace id: nothing stored to read
        from app.db.client import supabase
        rows = (supabase.table("companies").select("updates_email").eq("id", company_id)
                .limit(1).execute().data or [])
        return str((rows[0] if rows else {}).get("updates_email") or "").strip()
    except Exception:
        return ""


def owner_phone(owner_id: str) -> str:
    """The founder's WhatsApp number, or "" if their profile does not carry one.

    Beside `owner_email` because it answers the same question for the other channel, and in
    one place because two callers deriving a phone number from a profile is two chances to
    disagree about which field it lives in - and the way that fails is silence, on the
    channel chosen precisely for reaching someone away from a desk.
    """
    if not owner_id:
        return ""
    try:
        from app.repositories.user_repository import UserRepository
        return ((UserRepository().get_by_user_id(owner_id) or {})
                .get("phone_number") or "").strip()
    except Exception as e:
        log.debug(f"owner phone lookup skipped: {e}")
        return ""


def open_chat_thread(company_id: str, body: str, *, title: str,
                     ref: str | None = None, message_id: str | None = None,
                     return_created: bool = False) -> str | dict | None:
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
        def result(session_id, created):
            return {"session_id": session_id, "created": created} if return_created else session_id

        from app.repositories.chat_repository import (
            ChatMessageRepository, ChatSessionRepository,
        )

        sessions = ChatSessionRepository()
        # THE SAME MEETING IS ONE CONVERSATION. Every update used to arrive as its own new
        # chat, so arranging one coffee left the founder with six threads all called
        # "Scheduling: Coffee meeting" - and the one they had actually typed in was buried
        # under notices about it. `ref` names the thing being discussed, so the second
        # update lands under the first, and under the founder's own message when the
        # request was started from a chat (see `_propose_meeting`).
        session = sessions.find_by_external_ref(company_id, ref) if ref else None
        if not session:
            session = sessions.create_session(company_id, title=title, external_ref=ref)
        messages = ChatMessageRepository()
        if message_id:
            existing = messages.get_by_id(message_id)
            if existing:
                return result(existing["session_id"], False)
            try:
                messages.create({"id": message_id, "session_id": session["id"],
                                 "role": "assistant", "content": body,
                                 "metadata": {"proactive": True, "unprompted": True}})
            except Exception:
                existing = messages.get_by_id(message_id)
                if not existing:
                    raise
                return result(existing["session_id"], False)
        else:
            messages.add(session["id"], "assistant", body,
                         metadata={"proactive": True, "unprompted": True})
        return result(session.get("id"), True)
    except Exception as e:
        log.warning(f"digest chat thread not created for {company_id}: {e}")
        return None


#: Updates a founder reads at their leisure: a plan step's news, a department's week, the daily
#: review. A new workspace sent six of these in seventeen minutes - four "is stuck" among them -
#: so the inbox read as an alarm. One goes out, then the rest wait a while; every one is still in
#: the chat thread and the app, so nothing is lost, only not mailed.
_SPACED_KINDS = frozenset({"initiative", "department_report", "proactive", "routine"})
EMAIL_GAP_MINUTES = 45
_last_mailed: dict[str, float] = {}


def _email_room(company_id: str, kind: str) -> bool:
    """Whether this update may be emailed now. Kept in memory: the API is one process, and a
    restart at worst lets one extra email through."""
    if kind not in _SPACED_KINDS:
        return True
    import time
    now = time.monotonic()
    last = _last_mailed.get(company_id)
    if last is not None and now - last < EMAIL_GAP_MINUTES * 60:
        log.info(f"digest[{company_id[:8]}]: {kind} kept to the chat and app - an update was "
                 f"emailed {int((now - last) // 60)} min ago")
        return False
    _last_mailed[company_id] = now
    return True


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
    broadcast: bool = True,
    chat_body: str | None = None,
    chat_message_id: str | None = None,
    email: bool = True,
    email_body: str | None = None,
) -> dict:
    """Put one digest in front of the founder everywhere we can reach them.

    `email=False` keeps it out of the inbox only: the chat thread, the in-app copy and the
    other channels are unchanged. For reports that are worth reading in the app but not worth
    a mail of their own.

    `email_body` is what the email says when it carries more than this digest: the morning
    briefing's email also carries Alex's update and, on the review's day, the weekly review,
    which go to every other channel on their own.

    `kind`/`subject_id` tag the in-app copy so the dashboard can tell a morning briefing
    from a meeting brief, and so a brief about a meeting can be traced back to it.

    `want_thread` is for the digests that ASK something rather than report it. Those need
    a thread the founder can answer in, which means posting through the bot token and
    keeping the ids Slack hands back - the ordinary notifier is fire-and-forget and cannot
    tell you where the message landed. Falls back to the ordinary path if the bot token
    isn't configured: a question delivered with no way to reply beats no question at all.

    `broadcast=False` keeps it off SLACK and only off Slack, because Slack is the only
    surface here that other people read. The chat thread, the in-app copy, the email and
    the WhatsApp message all land with the founder alone and stay available - so a private
    meeting is still summarised, still answerable, still on their dashboard. What it is
    not is posted where their team can see it.

    Returns which channels took it - callers log this, because "delivered" and "delivered
    to nothing" look identical from the outside otherwise.
    """
    sent: dict = {"slack": False, "in_app": False, "email": False,
                  "whatsapp": False, "chat": False, "refs": {}}
    if not (body or "").strip():
        return sent
    if chat_message_id:
        # Recovery may run after delivery succeeded but its receipt update failed.
        # The durable message primary key stops both duplicate chat and repeat fan-out.
        from app.repositories.chat_repository import ChatMessageRepository
        existing = ChatMessageRepository().get_by_id(chat_message_id)
        if existing:
            sent["chat"] = True
            sent["refs"]["chat"] = {"session_id": existing["session_id"]}
            return sent

    # The chat comes first so every other channel can carry its link. A notification the
    # founder cannot reply to is where a good plan goes to die.
    opened = open_chat_thread(
        company_id, chat_body or body, title=chat_title or subject,
        ref=f"{kind}:{subject_id}" if subject_id else None,
        **({"message_id": chat_message_id, "return_created": True} if chat_message_id else {}))
    session_id = opened.get("session_id") if isinstance(opened, dict) else opened
    if chat_message_id and isinstance(opened, dict) and not opened.get("created"):
        sent["chat"] = bool(session_id)
        if session_id:
            sent["refs"]["chat"] = {"session_id": session_id}
        return sent
    if session_id:
        sent["chat"] = True
        sent["refs"]["chat"] = {"session_id": session_id}
        try:
            from app.core.config import FRONTEND_URL

            # A link that only resolves on the machine that sent it is worse than no link:
            # it reaches a founder's phone, looks like the way in, and opens nothing.
            # FRONTEND_URL defaults to localhost when unset, so an unconfigured deployment
            # mails its own dev address out - measured, in a digest already delivered.
            if reachable(FRONTEND_URL):
                body = f"{body}\n\nContinue this: {FRONTEND_URL}/chat/{session_id}"
                if email_body:
                    email_body = f"{email_body}\n\nContinue this: {FRONTEND_URL}/chat/{session_id}"
            else:
                log.warning(f"digest: FRONTEND_URL is {FRONTEND_URL!r} - no chat link "
                            f"added. Set it to the real app URL.")
        except Exception as e:
            log.debug(f"digest chat link skipped: {e}")

    # Guarded here rather than inside the try below. A path that picks a channel and then
    # decides not to post is one refactor away from posting, and the generic `except`
    # under it would swallow that mistake without a sound.
    if not broadcast:
        log.info(f"digest[{company_id[:8]}]: not for broadcast - Slack skipped")
    try:
        if not broadcast:
            raise _SkipBroadcast
        from app.core.config import SLACK_BRIEFING_CHANNEL
        channel = SLACK_BRIEFING_CHANNEL
        posted = False
        if want_thread:
            from app.messaging.adapters.slack import post_message_full
            from app.services.social.slack_service import bot_owns_company_workspace

            # A thread is bidirectional. An outbound-only allowlist is intentionally not
            # enough here: replies and approval clicks return with only Slack's team id,
            # and that id must resolve to this same company. Otherwise the visible message
            # would invite a reply that enters another workspace's Alex context.
            thread_allowed = bot_owns_company_workspace(company_id)
            res = post_message_full(channel, header + body) if thread_allowed else {}
            if thread_allowed and not res.get("ok"):
                # SAID OUT LOUD, because a week of silence looked like the job not running.
                # It ran every day: the briefing was composed, saved, and handed to Slack,
                # which refused it - and the refusal was logged at debug, under a line that
                # said "skipped". Nothing anywhere said the founder was getting nothing.
                #
                # Slack's own reason is included because it is the whole diagnosis:
                # channel_not_found means the channel is a NAME and this token cannot
                # resolve names (it has chat:write but not channels:read), not_in_channel
                # means the bot was never invited.
                log.warning(
                    f"Slack refused the digest for {company_id[:8]}: "
                    f"{res.get('error') or 'unknown'} (channel={channel!r}). "
                    f"Nothing was delivered to Slack.")
            if res.get("ok"):
                # Slack resolves a channel NAME to an id here; the id is what a later
                # lookup has to match, so keep what it returned rather than what we sent.
                sent["refs"]["slack"] = {"channel_id": res.get("channel") or "",
                                         "thread_id": res.get("ts") or ""}
                posted = True
        if not posted:
            # THE SAME TOKEN, ON THE ORDINARY PATH TOO. Only `want_thread` digests used the
            # bot token; everything else - the morning briefing among them - went through
            # `notify`, which starts a thread, returns immediately and reports nothing. So
            # `sent["slack"]` stayed False whatever happened, the caller logged a delivery
            # that had not been confirmed, and a Slack that was posting fine and a Slack
            # that was refusing everything produced identical output. The founder asked
            # twice why nothing arrived; there was no line anywhere that could answer it.
            from app.messaging.adapters.slack import post_message
            from app.services.social.slack_service import bot_can_post_for_company

            try:
                # Exact inbound link, or an explicit outbound-only company allowlist. The
                # latter supports a deliberately shared OrgOS bot without making owner
                # equality into permission and leaking one business into another's Slack.
                if bot_can_post_for_company(company_id):
                    posted = bool(post_message(channel, header + body))
                    if not posted:
                        log.warning(f"Slack took the digest for {company_id[:8]} nowhere "
                                    f"(channel={channel!r}) - bot token posted nothing.")
            except Exception as e:
                log.warning(f"Slack bot post failed for {company_id[:8]}: {e}")
        if not posted:
            # Last resort: the company's own connection, through Pipedream. Fire and
            # forget by nature, so it is reported as attempted rather than as delivered.
            from app.services.social.slack_service import notify
            notify(company_id, header + body, channel=channel)
            log.info(f"digest[{company_id[:8]}]: Slack handed to the company connection - "
                     f"delivery not confirmed")
        sent["slack"] = posted
    except _SkipBroadcast:
        pass
    except Exception as e:
        log.warning(f"digest slack deliver FAILED for {company_id[:8]} "
                    f"channel={channel!r}: {e}")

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

        to_address = (updates_address({**company, "id": company.get("id") or company_id})
                      if email and _email_room(company_id, kind) else "")
        if to_address:
            try:
                import asyncio
                from app.core.email import send_digest_email
                # Callers run on a plain worker thread (the heartbeat's to_thread, or a
                # background thread from the manual endpoint), so there is no loop here to
                # collide with.
                # The RETURN VALUE, not the absence of an exception. `send_digest_email`
                # catches SMTP failures itself and reports them by returning False, so a
                # rejected login - bad credentials, an expired app password - came back
                # here as a clean call and was recorded as delivered. Measured: a briefing
                # logged `email: True` in the same second the SMTP server answered "535
                # Username and Password not accepted".
                #
                # This dict is the only record of where a digest actually went. A channel
                # that reports success it did not have is worse than one that fails loudly,
                # because nobody goes looking.
                waiting = waiting_count(company_id)
                mailed = email_body or body
                ok = asyncio.run(send_digest_email(
                    to_address, subject, mailed, eyebrow=_EYEBROWS.get(kind, "From Alex"),
                    company_id=company_id, waiting=waiting))
                if not ok:
                    # SMTP is not a way out of every host (Render blocks its ports), and
                    # the founder then gets nothing by mail while the briefing is written
                    # every day. The company's own connected Gmail goes out over HTTPS.
                    ok = _send_through_connected_gmail(
                        company_id, to_address, subject, mailed, _EYEBROWS.get(kind, "From Alex"),
                        waiting=waiting)
                sent["email"] = bool(ok)
            except Exception as e:
                log.warning(f"digest owner email failed: {e}")

        _to_whatsapp(owner, body, sent, kind)

    return sent


def waiting_count(company_id: str) -> int:
    """How many things wait on the founder right now: approvals, and the questions departments have
    taken to Alex that nobody has answered.

    Read here because a digest's own text is not the whole of it. On a morning two requests waited on
    the founder, an update that listed only what Alex did and a weekly review written as prose both
    went out saying nothing needed them - an hour after the briefing had said five things did."""
    n = 0
    try:
        from app.db.client import supabase
        n += len(supabase.table("approvals").select("id").eq("company_id", company_id)
                 .eq("status", "pending").limit(50).execute().data or [])
    except Exception as e:
        log.debug(f"digest: pending approvals not counted: {e}")
    try:
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        n += len(DepartmentSignalRepository().open_requests(company_id) or [])
    except Exception as e:
        log.debug(f"digest: open requests not counted: {e}")
    return n


def _send_through_connected_gmail(company_id: str, to: str, subject: str, body: str,
                                  eyebrow: str, *, waiting: int = 0) -> bool:
    """The digest, to the founder's own address, from the company's connected Gmail.

    Only ever to the founder: `to` is their profile address, nothing here takes a recipient
    from content. Returns whether Gmail took it - the same truth `send_digest_email` owes -
    and never raises, so a failure here costs the digest nothing it did not already lose.
    """
    try:
        import asyncio

        from app.core.email import render_digest_html
        from app.repositories.integration_repository import IntegrationRepository
        from app.services.integrations.integration_action_service import IntegrationActionService

        account = IntegrationRepository().get_by_company_and_provider(company_id, "gmail")
        if not account or account.get("status") != "connected":
            log.info(f"digest[{company_id[:8]}]: no connected Gmail to send through")
            return False
        subject_line, html = render_digest_html(subject, body, eyebrow=eyebrow, waiting=waiting)
        result = asyncio.run(IntegrationActionService().execute(
            company_id, "gmail", "gmail-send-email",
            {"to": to, "subject": subject_line, "body": html, "bodyType": "html"},
            **({"account_ref": account["account_ref"]} if account.get("account_ref") else {})))
        ok = bool(result and result.get("success"))
        if not ok:
            log.warning(f"digest[{company_id[:8]}]: connected Gmail refused the digest: "
                        f"{(result or {}).get('error')}")
        return ok
    except Exception as e:
        log.warning(f"digest[{company_id[:8]}]: send through connected Gmail failed: {e}")
        return False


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
