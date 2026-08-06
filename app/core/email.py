from pathlib import Path

from app.core.config import (
    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_FROM_NAME
)
from app.core.logger import get_logger

log = get_logger(__name__)

TEMPLATES_DIR = Path(__file__).parent.parent / "templates" / "emails"

_mail = None


def _smtp_configured() -> bool:
    return bool(SMTP_USER and SMTP_PASSWORD and SMTP_FROM)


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
    _mail = FastMail(config)
    return _mail


async def send_verification_email(to: str, first_name: str, verification_url: str) -> bool:
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped verification email to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    message = MessageSchema(
        subject="Verify your Zavorik AI account",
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


async def send_report_email(to: str, subject: str, body: str, *,
                            filename: str, content: bytes,
                            mime: str = "application/vnd.openxmlformats-officedocument"
                                        ".spreadsheetml.sheet") -> bool:
    """A digest with a file on it - the weekly team sheet, and anything like it later.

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
            body=(body or "").strip(),
            subtype=MessageType.plain,
            attachments=[{"file": path,
                          "headers": {"Content-Type": mime,
                                      "Content-Disposition":
                                          f'attachment; filename="{filename}"'}}],
        )
        await mail.send_message(message)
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


async def send_digest_email(to: str, subject: str, body: str) -> bool:
    """Send a plain-text digest (proactive check-in / weekly review) to the founder's
    inbox, so it reaches them even when they aren't watching Slack. No template - the body
    is the digest text itself, lightly de-marked from Slack mrkdwn (*bold* → plain)."""
    mail = _get_mail()
    if not mail:
        log.warning(f"SMTP not configured - skipped digest email to {to}")
        return False
    from fastapi_mail import MessageSchema, MessageType

    text = (body or "").replace("*", "").replace(":sunrise:", "").replace(
        ":calendar_spiral:", "").strip()
    message = MessageSchema(
        subject=subject,
        recipients=[to],
        body=text,
        subtype=MessageType.plain,
    )
    try:
        await mail.send_message(message)
        log.info(f"Digest email sent to {to}")
        return True
    except Exception as e:
        log.error(f"Failed to send digest email to {to}: {e}")
        return False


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
        subject=f"You're invited to join {company_name} on Zavorik AI",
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
