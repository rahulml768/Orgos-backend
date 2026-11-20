from pathlib import Path

from app.core.config import (
    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_FROM_NAME
)
from app.core.logger import get_logger

log = get_logger(__name__)

TEMPLATES_DIR = Path(__file__).parent.parent / "templates" / "emails"

_mail = None

#: How this process's mail has fared since it started, for /health/mail.
#:
#: Every sender below catches its own failure and returns False. That is right for its
#: caller and leaves nothing behind. Measured over ten days: production composed a morning
#: briefing and an update every day and neither reached the founder's inbox once, and the
#: only trace of why was a log line per failure on a server nobody was reading. The mail
#: that did arrive in those days had all been sent from a laptop during tests, which is
#: why it looked as if mail worked.
_sends = {"attempted": 0, "sent": 0, "last_sent_at": "", "last_error": "", "last_error_at": ""}
_route: dict = {}


def _smtp_configured() -> bool:
    return bool(SMTP_USER and SMTP_PASSWORD and SMTP_FROM)


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _reason(error: Exception) -> str:
    """Why a send or a sign-in failed, short enough to show and naming no address."""
    import re
    said = " ".join(str(error).split())
    said = re.sub(r"[^\s<>()\[\]'\",;]+@[^\s<>()\[\]'\",;]+", "<address>", said)
    return f"{type(error).__name__}: {said}"[:220]


class _Counted:
    """The mailer, counting what it was asked to send and what went."""

    def __init__(self, mail):
        self._mail = mail

    def __getattr__(self, name):
        return getattr(self._mail, name)

    async def send_message(self, *args, **kwargs):
        _sends["attempted"] += 1
        try:
            result = await self._mail.send_message(*args, **kwargs)
        except Exception as e:
            _sends["last_error"], _sends["last_error_at"] = _reason(e), _now()
            raise
        _sends["sent"] += 1
        _sends["last_sent_at"] = _now()
        return result


def mail_sends() -> dict:
    """What was handed to the mail server since this process started, and what it took."""
    return dict(_sends)


def mail_route(timeout: float = 8.0, fresh_for: float = 600.0) -> dict:
    """How far a mail would get from this machine, without sending one.

    Three steps, stopping at the first that fails and saying why: an account is configured,
    its server is reached, it signs in. A mail port the host blocks and a password the
    server refuses both end as "the briefing did not arrive", and are fixed in different
    places - a hosting plan, a setting.

    The answer is kept for ten minutes, because the route that serves it is open to
    anyone and every fresh look signs in to the mail server.
    """
    import smtplib
    import time

    if _route and time.time() - _route["_at"] < fresh_for:
        return {k: v for k, v in _route.items() if not k.startswith("_")}
    found = {"configured": _smtp_configured(), "reached": False, "signed_in": False,
             "server": f"{SMTP_HOST}:{SMTP_PORT}", "why": "", "checked_at": _now()}
    if not found["configured"]:
        found["why"] = "no mail account is configured on this server"
    else:
        try:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=timeout) as server:
                found["reached"] = True
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(SMTP_USER, SMTP_PASSWORD)
                found["signed_in"] = True
        except Exception as e:
            found["why"] = _reason(e)
    _route.clear()
    _route.update(found, _at=time.time())
    return found


def _get_mail():
    global _mail
    if _mail is not None:
        return _mail
    if not _smtp_configured():
        return None
    from fastapi_mail import FastMail, ConnectionConfig

    config = ConnectionConfig(
        MAIL_USERNAME=SMTP_USER,
        MAIL_PASSWORD=SMTP_PASSWORD,
        MAIL_FROM=SMTP_FROM,
        MAIL_FROM_NAME=SMTP_FROM_NAME,
        MAIL_PORT=SMTP_PORT,
        MAIL_SERVER=SMTP_HOST,
        MAIL_STARTTLS=True,
        MAIL_SSL_TLS=False,
        USE_CREDENTIALS=True,
        TEMPLATE_FOLDER=str(TEMPLATES_DIR),
    )
    _mail = _Counted(FastMail(config))
    return _mail


async def send_verification_email(to: str, first_name: str, verification_url: str) -> bool:
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped verification email to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    message = MessageSchema(
        subject="Verify your Agentra account",
        recipients=[to],
        template_body={"first_name": first_name, "verification_url": verification_url},
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="verification.html")
        log.info(f"Verification email sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send verification email to {to}: {e}")
        return False


def company_brand(company_id: str | None) -> dict:
    """The company an email is sent for, as its header shows it: name and a logo URL a mail
    client will load. The team works for that company, so its mail wears that company's
    mark rather than Agentra's; with none on file the layout falls back to Agentra."""
    if not company_id:
        return {}
    try:
        from app.core.config import PUBLIC_BACKEND_URL
        from app.repositories.company_repository import CompanyRepository
        row = CompanyRepository().find_one(id=company_id) or {}
    except Exception as e:  # noqa: BLE001
        log.debug(f"company brand not read for an email: {e}")
        return {}
    logo = str(row.get("logo_url") or "")
    return {"company_name": row.get("name") or "",
            "company_logo": (f"{PUBLIC_BACKEND_URL}/api/v1/company/public/{company_id}/logo"
                             if logo.startswith(("data:image/", "https://")) else "")}


async def send_welcome_email(
    to: str,
    first_name: str,
    *,
    company_name: str = "",
    learned: dict | None = None,
    app_url: str = "",
    company_id: str | None = None,
) -> bool:
    """The first thing the product sends, with what it read off their site in it.

    `learned` is the onboarding read - see onboarding_learned_service.learned(). Passing
    nothing still sends: a plain welcome is better than silence, and a company with no
    website was never going to have facts in it.
    """
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped welcome email to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    from app.core.config import FRONTEND_URL

    data = learned or {}
    brand = data.get("brand") or {}
    # Only what their site actually STATES. A gap is a question to ask, not a fact to
    # print back at them as though it were one.
    # The founder's own answers and uploads are in the same sheet; the email says "off your
    # own site", so it shows the site's lines and nothing they told us themselves.
    facts = [f for f in (data.get("facts") or []) if f.get("stated") and f.get("value")
             and f.get("origin", "site") == "site"][:6]
    gaps = [g for g in (data.get("gaps") or []) if g][:8]
    rivals = [c.get("name") for c in (data.get("competitors") or []) if c.get("name")][:4]
    site = str(data.get("site") or "").replace("https://", "").replace("http://", "").rstrip("/")
    mark = {**company_brand(company_id), **({"company_name": company_name} if company_name else {})}
    company = mark.get("company_name") or str(data.get("company") or "")

    # The subject is the one line that decides whether this is opened, so it carries the
    # specific thing - their own site - rather than the word "welcome".
    subject = (f"We read {site} — here is what we took" if site
               else f"Your {company or 'new'} workspace is ready")

    message = MessageSchema(
        subject=subject,
        recipients=[to],
        template_body={
            "subject": subject,
            "eyebrow": "Your workspace",
            "headline": (f"We read {site}" if site
                         else f"{company or 'Your workspace'} is ready"),
            "preheader": (
                f"{len(facts)} things off your own site, and "
                f"{len(gaps)} we could not find." if facts
                else "Your team is set up and ready for the first thing you ask."),
            "first_name": first_name or "there",
            "company_name": company,
            "company_logo": mark.get("company_logo") or "",
            "site_label": site,
            "fact_count": len(facts),
            "facts": facts,
            "gaps": " · ".join(gaps),
            "competitors": ", ".join(rivals),
            "category": brand.get("category") or "",
            "primary_message": brand.get("primary_message") or "",
            # FRONTEND_URL is the origin the founder is actually signed in on.
            "app_url": app_url or FRONTEND_URL,
            # The small mark under Alex's name, served by the site itself.
            "brand_mark": f"{FRONTEND_URL.rstrip('/')}/brand/agentra-mark.png",
        },
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="welcome.html")
        log.info(f"Welcome email sent to {to} ({len(facts)} facts, {len(gaps)} gaps)")
        return True
    except Exception as e:
        log.error(f"Failed to send welcome email to {to}: {e}")
        return False


async def send_task_overdue_email(
    to: str, task_title: str, days_overdue: int, *, draft: str | None = None,
) -> bool:
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped task reminder email to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    message = MessageSchema(
        subject=f"Reminder: \"{task_title}\" is waiting on you",
        recipients=[to],
        template_body={
            "task_title": task_title,
            "days_overdue": days_overdue,
            "draft": (draft or "").strip()[:600] or None,
        },
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="task_overdue.html")
        log.info(f"Task reminder email sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send task reminder email to {to}: {e}")
        return False


async def send_task_stuck_owner_email(
    to: str, task_title: str, assignee_name: str, days_overdue: int,
) -> bool:
    """A workflow is blocked on one unresponsive teammate - let the owner know
    right away so they can reassign it or take it over themselves."""
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped stuck-task owner alert to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    message = MessageSchema(
        subject=f"A workflow is stuck on \"{task_title}\"",
        recipients=[to],
        template_body={
            "task_title": task_title,
            "assignee_name": assignee_name,
            "days_overdue": days_overdue,
        },
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="task_stuck_owner.html")
        log.info(f"Stuck-task owner alert sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send stuck-task owner alert to {to}: {e}")
        return False


async def send_report_email(to: str, subject: str, *,
                            filename: str, content: bytes,
                            eyebrow: str = "Weekly report",
                            headline: str | None = None,
                            intro: str = "",
                            stat_value: str = "", stat_label: str = "",
                            highlights: list[str] | None = None,
                            highlights_title: str = "",
                            more_count: int = 0,
                            note: str = "",
                            mime: str = "application/vnd.openxmlformats-officedocument"
                                        ".spreadsheetml.sheet",
                            company_id: str | None = None) -> bool:
    """A report with a file on it - the weekly team sheet, and anything like it later.

    This was the last email the platform still sent as plain text, and it is one of the
    ones Alex sends UNPROMPTED - so it arrived in the same inbox as the templated check-in
    and looked like it came from somewhere else entirely. It takes its parts separately
    rather than one pre-flattened string, because the caller HAS the structure (a count, a
    list of new arrivals, a caveat about blank cells) and was throwing it away to build a
    paragraph the template would then have had to take apart again.

    The attachment is written to a temporary file because fastapi-mail reads attachments
    from disk; it is removed immediately afterwards, in a `finally`, so a send that raises
    does not leave a spreadsheet of everybody's pay sitting in the system temp directory.
    """
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped report email to {to}")
        return False
    import os
    import tempfile

    from fastapi_mail import MessageSchema, MessageType

    path = None
    try:
        directory = tempfile.mkdtemp(prefix="orgos-report-")
        path = os.path.join(directory, filename)
        with open(path, "wb") as handle:
            handle.write(content)
        message = MessageSchema(
            subject=subject,
            recipients=[to],
            template_body={
                **company_brand(company_id),
                "subject": subject,
                "eyebrow": eyebrow,
                "headline": headline or subject,
                "intro": intro,
                "stat_value": stat_value,
                "stat_label": stat_label,
                "highlights": highlights or [],
                "highlights_title": highlights_title,
                "more_count": more_count,
                "note": note,
                "filename": filename,
                "chat_url": None,
            },
            subtype=MessageType.html,
            attachments=[{"file": path,
                          "headers": {"Content-Type": mime,
                                      "Content-Disposition":
                                          f'attachment; filename="{filename}"'}}],
        )
        await mail.send_message(message, template_name="report.html")
        log.info(f"Report email sent to {to} with {filename}")
        return True
    except Exception as e:
        log.error(f"Failed to send report email to {to}: {e}")
        return False
    finally:
        try:
            if path and os.path.exists(path):
                os.remove(path)
                os.rmdir(os.path.dirname(path))
        except OSError as e:
            log.info(f"temporary report file not cleaned up: {e}")


def _digest_parts(subject: str, body: str, eyebrow: str, chat_url: str | None,
                  waiting: int = 0) -> tuple[str, dict]:
    """(the subject line the inbox shows, what the digest template is filled with).

    `waiting` is what waits on the founder outside this digest's own text (see
    digest_delivery.waiting_count): "nothing needs you" is said only when the digest was
    written in its parts, lists nothing, and nothing is waiting."""
    from app.services.social import digest_format

    clean = (body or "").replace(":sunrise:", "").replace(":calendar_spiral:", "").strip()
    # The reply link is appended to the body for the plain channels; in HTML it belongs on
    # a button, so lift it out rather than leaving a bare URL mid-paragraph.
    clean, found_url = _split_chat_link(clean)
    sections = digest_format.parse(clean)
    return digest_format.subject_for(subject, sections, waiting=waiting), {
        "subject": subject,
        "eyebrow": eyebrow,
        "headline": subject,
        "sections": digest_format.to_blocks(sections),
        "action_count": digest_format.action_count(sections),
        "looked": not digest_format.is_unstructured(sections),
        "waiting": max(int(waiting or 0), 0),
        "chat_url": chat_url or found_url,
        **_alex_signature(),
    }


def _alex_signature() -> dict:
    """Alex's face and title for the email header - every digest is written by him. Left out
    when the app has no public address, since an image that cannot load is worse than none."""
    from app.core.config import FRONTEND_URL
    base = (FRONTEND_URL or "").rstrip("/")
    if not base.startswith("https://"):
        return {}
    return {"sender_avatar": f"{base}/agents/alex-email.png", "sender_name": "Alex",
            "sender_role": "Chief of Staff"}


def render_digest_html(subject: str, body: str, *, eyebrow: str = "From Alex",
                       chat_url: str | None = None, waiting: int = 0) -> tuple[str, str]:
    """(subject line, finished HTML) for a digest, without the SMTP mailer.

    The same template and the same fields `send_digest_email` fills, for a delivery path that
    does not go through SMTP - see digest_delivery._send_through_connected_gmail.
    """
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    subject_line, fields = _digest_parts(subject, body, eyebrow, chat_url, waiting)
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)),
                      autoescape=select_autoescape(["html"]))
    return subject_line, env.get_template("digest.html").render(**fields)


async def send_digest_email(
    to: str, subject: str, body: str, *,
    eyebrow: str = "Proactive check-in", chat_url: str | None = None,
    company_id: str | None = None, waiting: int = 0,
) -> bool:
    """The digest Alex wrote unprompted, in the founder's inbox.

    This used to strip every asterisk and send the result as plain text - which threw away
    the one thing that makes a digest usable. Alex is ASKED for labelled parts (what he
    did, what comes next, what needs the founder) and writes them; flattening them meant a
    founder had to read all of it to discover that none of it needed them. Since this
    arrives unrequested, most mornings, that is how an unprompted email becomes one nobody
    opens.

    The subject now carries the count, so the inbox answers "do I have to open this?"
    before it is opened. A quiet day saying so from the outside is the whole point - if
    every morning looks equally urgent, none of them do.
    """
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped digest email to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    subject_line, template_body = _digest_parts(subject, body, eyebrow, chat_url, waiting)
    message = MessageSchema(
        subject=subject_line,
        recipients=[to],
        template_body={**template_body, **company_brand(company_id)},
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="digest.html")
        log.info(f"Digest email sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send digest email to {to}: {e}")
        return False


def _split_chat_link(body: str) -> tuple[str, str | None]:
    """Pull the "Continue this: <url>" trailer off the body.

    Added by the delivery fan-out so Slack and WhatsApp carry a way back into the app. In
    an email it should be a button, and left in place it would also render as the digest's
    final, oddly-worded bullet.
    """
    import re

    m = re.search(r"\n+Continue this:\s*(\S+)\s*$", body or "")
    if not m:
        return body, None
    return body[: m.start()].rstrip(), m.group(1)


def candidate_reply_to(candidate_id: str | None) -> str | None:
    """The address a candidate's reply should come back to, carrying who they are.

    Everything we send a candidate leaves from the platform's mailbox, so every reply from
    every candidate of every company arrives in the same inbox. Matching them by sender
    address would guess - the same person can apply to two companies, and people reply from
    whatever address they happen to be in.

    Plus-addressing carries the answer in the envelope instead: the reply is delivered to
    the same mailbox, and the id it belongs to is right there in the To line. Nothing has to
    be inferred.
    """
    if not candidate_id or not SMTP_FROM or "@" not in SMTP_FROM:
        return None
    local, _, domain = SMTP_FROM.partition("@")
    return f"{local}+cand-{candidate_id}@{domain}"


async def _send_candidate_mail(template: str, subject: str, to: str, applicant_name: str,
                               role_title: str, company_name: str,
                               candidate_id: str | None = None) -> bool:
    """One path for everything a candidate hears after applying.

    Kept together because the failure that matters is the same for all of them: a message
    that quietly does not go out looks identical, from inside the company, to one that did.
    So an unconfigured mail server is logged as loudly as a rejected send.
    """
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - candidate was NOT told ({template}) at {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    fields = {
        "subject": subject,
        "recipients": [to],
        "template_body": {"applicant_name": applicant_name, "role_title": role_title,
                          "company_name": company_name},
        "subtype": MessageType.html,
    }
    reply_to = candidate_reply_to(candidate_id)
    if reply_to:
        # Older fastapi-mail builds have no reply_to field; the message is worth more than
        # the header, so a version that cannot carry it still goes out.
        try:
            message = MessageSchema(**fields, reply_to=[reply_to])
        except Exception:
            log.warning("fastapi-mail rejected reply_to - sending without it")
            message = MessageSchema(**fields)
    else:
        message = MessageSchema(**fields)
    try:
        await mail.send_message(message, template_name=template)
        log.info(f"Candidate mail sent ({template}) to {to}")
        return True
    except Exception as e:
        log.error(f"Candidate mail failed ({template}) to {to}: {e}")
        return False


async def send_candidate_rejected_email(
    to: str, applicant_name: str, role_title: str, company_name: str,
    candidate_id: str | None = None,
) -> bool:
    """The message nobody remembers to send, which is why it is not left to memory."""
    return await _send_candidate_mail(
        "candidate_rejected.html", f"Your application - {role_title}",
        to, applicant_name, role_title, company_name, candidate_id)


async def send_candidate_advanced_email(
    to: str, applicant_name: str, role_title: str, company_name: str,
    candidate_id: str | None = None,
) -> bool:
    """That they are still in it. Sent once, at the point it stops being obvious."""
    return await _send_candidate_mail(
        "candidate_advanced.html", f"Your application is moving forward - {role_title}",
        to, applicant_name, role_title, company_name, candidate_id)


async def send_interview_invite_email(
    to: str, applicant_name: str, role_title: str, company_name: str,
    *, booking_url: str, slots: list, timezone_label: str, expires_on: str,
    note: str = "", candidate_id: str | None = None,
) -> bool:
    """The times, and the link to pick one.

    Its own sender rather than a `_send_candidate_mail` variant because it carries data
    the others do not - the slots and the link - and folding it in would mean every
    candidate template growing fields that only one of them uses.

    THE TIMES GO IN THE BODY, not only behind the link. A bare "click here to book" from a
    company somebody applied to weeks ago reads like phishing, and it hides the one fact
    they want: when.
    """
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - interview times were NOT sent to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    fields = {
        "subject": f"Pick a time to talk - {role_title}",
        "recipients": [to],
        "template_body": {
            "applicant_name": applicant_name, "role_title": role_title,
            "company_name": company_name, "booking_url": booking_url,
            "slots": list(slots or []), "timezone": timezone_label,
            "expires_on": expires_on, "note": note,
        },
        "subtype": MessageType.html,
    }
    reply_to = candidate_reply_to(candidate_id)
    if reply_to:
        try:
            message = MessageSchema(**fields, reply_to=[reply_to])
        except Exception:
            log.warning("fastapi-mail rejected reply_to - sending without it")
            message = MessageSchema(**fields)
    else:
        message = MessageSchema(**fields)
    try:
        await mail.send_message(message, template_name="interview_invite.html")
        log.info(f"Interview times sent to {to} ({len(slots or [])} slots)")
        return True
    except Exception as e:
        log.error(f"Interview invite failed to {to}: {e}")
        return False


async def send_application_received_email(
    to: str, applicant_name: str, role_title: str, company_name: str,
) -> bool:
    """Tell someone their application actually arrived.

    This is transactional, not outreach: the applicant's own submission triggers it and
    it says nothing an agent decided. That distinction matters here, because everywhere
    else in the hiring flow contacting a candidate is a deliberate human action - this
    receipt is the one message that should never need a person to remember to send it.
    """
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped application receipt to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    message = MessageSchema(
        subject=f"We received your application - {role_title}",
        recipients=[to],
        template_body={
            "applicant_name": applicant_name,
            "role_title": role_title,
            "company_name": company_name,
        },
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="application_received.html")
        log.info(f"Application receipt sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send application receipt to {to}: {e}")
        return False


async def send_invitation_email(
    to: str, invited_by: str, company_name: str, role: str, invite_url: str
) -> bool:
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped invitation email to {to} ({invite_url})")
        return False
    from fastapi_mail import MessageSchema, MessageType

    message = MessageSchema(
        subject=f"You're invited to join {company_name} on Agentra",
        recipients=[to],
        template_body={
            "invited_by": invited_by,
            "company_name": company_name,
            "role": role,
            "invite_url": invite_url,
        },
        subtype=MessageType.html,
    )
    try:
        await mail.send_message(message, template_name="invitation.html")
        log.info(f"Invitation email sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send invitation email to {to}: {e}")
        return False
