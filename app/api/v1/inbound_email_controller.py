"""Where a forwarded email enters the product.

Unauthenticated by necessity - Postmark's servers call this, not a signed-in user - so
the credentials travel in the webhook URL Postmark stores
(`https://user:pass@host/api/v1/inbound/postmark`) and are checked here on every request.

WHY BASIC AUTH RATHER THAN AN HMAC. Postmark signs nothing on inbound; the URL is the
mechanism it offers. Over HTTPS the credentials are inside the encrypted request, so this
is sound - but it is weaker than a signature in one specific way: a URL with credentials
in it leaks if it is ever pasted into a log, a ticket or a screenshot. So the secret lives
only in the environment and in Postmark's settings, and the failure log below never prints
what was received.

WHY IT ANSWERS 200 SO OFTEN. Postmark retries anything that is not a 2xx, for hours. That
is exactly what we want when our own database is down - and exactly what we do not want
for an email we have decided not to accept, which would then be re-offered and re-refused
until Postmark gave up. So: a rejected email is a 200 (we heard you; we are not taking
it), and only a genuine failure on our side is a 500 (please come back).
"""

from __future__ import annotations

import base64
import binascii
import hmac

from fastapi import APIRouter, BackgroundTasks, Header, Request
from fastapi.responses import JSONResponse

from app.core.config import POSTMARK_INBOUND_USER, POSTMARK_INBOUND_SECRET
from app.core.logger import get_logger
from app.services.inbox.inbound_email_service import (
    InboundEmail, InboundEmailService, Rejected,
)

log = get_logger(__name__)
router = APIRouter(prefix="/inbound", tags=["inbound"])


def _authorised(header: str | None) -> bool:
    """Does this request carry our webhook credentials?

    Compared with `compare_digest` so a wrong secret takes the same time as a right one -
    the endpoint is public and can be called as often as anyone likes, which is the
    setting where a timing difference is actually usable.

    No secret configured means the endpoint is CLOSED, not open. An unset variable is the
    normal state of a service that has not finished being set up, and the alternative -
    accepting anything until someone remembers - is a workspace anyone can post into.
    """
    if not POSTMARK_INBOUND_SECRET:
        return False
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(header.split(" ", 1)[1].strip()).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, IndexError):
        return False
    user, _, password = decoded.partition(":")
    return (hmac.compare_digest(user, POSTMARK_INBOUND_USER)
            and hmac.compare_digest(password, POSTMARK_INBOUND_SECRET))


def _from_postmark(payload: dict) -> InboundEmail:
    """Postmark's inbound JSON, as the shape the rest of the product speaks.

    The recipient is read from `OriginalRecipient` rather than `To`: `To` is what the
    sender typed and may be a display name, a list, or the address before any forwarding
    rule rewrote it. `OriginalRecipient` is the address this delivery was actually made
    to - which is the one carrying the +<token> that says whose workspace this is.
    """
    return InboundEmail(
        to_address=(payload.get("OriginalRecipient")
                    or payload.get("To") or ""),
        from_address=(payload.get("FromFull") or {}).get("Email") or payload.get("From") or "",
        message_id=payload.get("MessageID") or "",
        subject=payload.get("Subject") or "",
        raw=payload,
    )


@router.post("/postmark")
async def postmark_inbound(request: Request, background: BackgroundTasks,
                           authorization: str | None = Header(default=None)):
    if not _authorised(authorization):
        # Nothing about what was wrong, and nothing about what was sent. An endpoint that
        # explains its own auth failures teaches whoever is probing it.
        log.warning("inbound email: unauthorised POST refused")
        return JSONResponse({"error": "unauthorised"}, status_code=401)

    try:
        payload = await request.json()
    except Exception:
        log.warning("inbound email: body was not JSON")
        return JSONResponse({"ok": False, "reason": "not json"}, status_code=200)

    if not isinstance(payload, dict):
        return JSONResponse({"ok": False, "reason": "unexpected payload"}, status_code=200)

    try:
        result = InboundEmailService().receive(_from_postmark(payload))
    except Rejected as why:
        # Refused on purpose. 200 so Postmark stops - retrying will not change our mind,
        # and hours of redelivery would bury the real failures in the log.
        log.warning(f"inbound email refused: {why}")
        return JSONResponse({"ok": False, "reason": "refused"}, status_code=200)
    except Exception as e:
        # Our fault. 500 asks Postmark to bring it back, which is the only thing standing
        # between a database blip and an email nobody ever sees.
        log.error(f"inbound email failed, asking for a retry: {e}")
        return JSONResponse({"ok": False, "reason": "temporary failure"}, status_code=500)

    # Triage AFTER the response, never inside it. Postmark gives a webhook about ten
    # seconds and retries anything slower, so a model call in the request path would time
    # out, be redelivered, and be triaged again - repeatedly, for the same email.
    #
    # Run as soon as the row exists rather than waiting for the half-hourly sweep: a
    # founder who forwards a customer's email should not be watching nothing happen for
    # thirty minutes. The sweep stays as the backstop for whatever this misses.
    #
    # A plain sync function, deliberately: hiring found that BackgroundTasks with nested
    # async silently dropped work on some hosts, and a triage that never runs looks exactly
    # like an email nobody cared about.
    email_id = result.get("id")
    if email_id and not result.get("duplicate"):
        background.add_task(_triage_now, str(email_id))

    return JSONResponse({"ok": True, "duplicate": bool(result.get("duplicate"))},
                        status_code=200)


def _triage_now(email_id: str) -> None:
    try:
        from app.services.inbox.inbound_triage_service import InboundTriageService

        InboundTriageService().triage_one(email_id)

        # Then find who actually wrote it. After triage, not before: extraction only
        # earns its keep for something that will be replied to, and triage is what says
        # so. Both run in the same background task so a forwarded email is fully
        # understood by the time the founder next looks, rather than in two visible steps.
        from app.services.inbox.inbound_extract_service import InboundExtractService

        InboundExtractService().sweep(limit=3)

        # And settle which address a reply would come from, while the founder is still
        # here. If it needs asking, asking NOW is what makes the answer cheap - half an
        # hour later they have moved on and the question arrives without its context.
        from app.services.inbox.reply_identity_service import ReplyIdentityService

        ReplyIdentityService().sweep(limit=3)

        # And write the reply, so what the founder sees when they look is a draft waiting
        # on them rather than an email waiting on Alex. It does not send - only their
        # approval does that. Anything still waiting on the address question is skipped
        # here and drafted when they answer it.
        from app.services.inbox.inbound_reply_service import InboundReplyService

        InboundReplyService().sweep(limit=3)
    except Exception as e:
        # Never raises into the background runner. The row keeps a null `kind`, so the
        # sweep will find it - a failure here costs a delay, not the email.
        log.warning(f"inbound triage (immediate) failed for {email_id}: {e}")
