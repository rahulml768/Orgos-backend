from fastapi_mail import FastMail, MessageSchema, ConnectionConfig, MessageType
from pathlib import Path
from app.core.config import (
    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_FROM_NAME
)
from app.core.logger import get_logger

log = get_logger(__name__)

TEMPLATES_DIR = Path(__file__).parent.parent / "templates" / "emails"

_mail_config = ConnectionConfig(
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

_mail = FastMail(_mail_config)


async def send_verification_email(to: str, first_name: str, verification_url: str) -> None:
    message = MessageSchema(
        subject="Verify your OrgOS account",
        recipients=[to],
        template_body={"first_name": first_name, "verification_url": verification_url},
        subtype=MessageType.html,
    )
    try:
        await _mail.send_message(message, template_name="verification.html")
        log.info(f"Verification email sent to {to}")
    except Exception as e:
        log.error(f"Failed to send verification email to {to}: {e}")


async def send_invitation_email(
    to: str, invited_by: str, company_name: str, role: str, invite_url: str
) -> None:
    message = MessageSchema(
        subject=f"You're invited to join {company_name} on OrgOS",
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
        await _mail.send_message(message, template_name="invitation.html")
        log.info(f"Invitation email sent to {to}")
    except Exception as e:
        log.error(f"Failed to send invitation email to {to}: {e}")
