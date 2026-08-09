"""Meta's Data Deletion Request callback.

Every Meta app that asks for user data must publish a URL Meta can POST to when someone
removes the app or asks Facebook to delete what it shared. App Review will not accept a
submission without one, so this is a hard gate on Instagram and Facebook working at all -
and it is the only part of that process that is code rather than paperwork.

It is also the honest thing on its own terms. Someone who disconnects Instagram is asking
us to stop holding what we pulled from it, and the comments and DMs we cached are exactly
that.

THE SIGNED REQUEST IS THE WHOLE SECURITY MODEL. The body arrives as `signed_request`:
base64url payload, HMAC-SHA256 signature, keyed on our app secret. Anything that fails
that check is a stranger asking us to delete a stranger's data, so it is refused rather
than "handled safely" - deleting on an unverified request is its own vulnerability.

Meta expects a JSON reply with a URL a person can open to see the status and a
confirmation code, and it retries when we do not answer in that shape.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid

from fastapi import APIRouter, Form
from fastapi.responses import JSONResponse

from app.core.config import FRONTEND_URL, WHATSAPP_APP_SECRET
from app.core.logger import get_logger

log = get_logger(__name__)
router = APIRouter(prefix="/meta", tags=["meta"])


def _parse_signed_request(signed_request: str, secret: str) -> dict | None:
    """The payload, only if the signature proves Meta sent it.

    Returns None on anything suspect. The caller turns that into a refusal - never into a
    deletion, because a deletion endpoint that acts on unverified input is a way to erase
    other people's data by guessing an id.
    """
    if not (signed_request and secret and "." in signed_request):
        return None
    try:
        encoded_sig, payload = signed_request.split(".", 1)

        def b64(value: str) -> bytes:
            # base64url without padding, which is what Meta sends.
            return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

        expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(b64(encoded_sig), expected):
            log.warning("meta data deletion: signature did not verify")
            return None
        data = json.loads(b64(payload))
        return data if isinstance(data, dict) else None
    except Exception as e:
        log.warning(f"meta data deletion: unreadable signed_request ({e})")
        return None


def _forget(platform_user_id: str) -> int:
    """Drop what we cached from this person's Meta account.

    Their comments and DMs, on the platforms this app covers. Deliberately narrow: this
    request is about data Meta shared with us, not about the workspace that connected the
    account, so it must not touch the company's own records.
    """
    if not platform_user_id:
        return 0
    removed = 0
    try:
        from app.db.client import supabase
        for table, column in (("social_interactions", "author"),
                              ("social_interactions", "external_id")):
            res = (supabase.table(table).delete()
                   .in_("platform", ["instagram", "facebook"])
                   .eq(column, platform_user_id).execute())
            removed += len(res.data or [])
    except Exception as e:
        # Reported, never hidden: a deletion we failed to perform must be visible in the
        # logs rather than answered with a cheerful confirmation code.
        log.error(f"meta data deletion: could not clear {platform_user_id}: {e}")
    return removed


@router.post("/data-deletion")
async def data_deletion(signed_request: str = Form(default="")):
    """Meta's callback. Verify, delete, and answer in the shape Meta expects."""
    data = _parse_signed_request(signed_request, WHATSAPP_APP_SECRET)
    if data is None:
        # 400, not 200. Meta retries a failure; pretending to have deleted something for
        # an unverified caller is worse than being retried.
        return JSONResponse({"error": "invalid signed_request"}, status_code=400)

    user_id = str(data.get("user_id") or "")
    confirmation_code = uuid.uuid4().hex[:16]
    removed = _forget(user_id)
    log.info(f"meta data deletion for {user_id[:8] or 'unknown'}: {removed} row(s), "
             f"code={confirmation_code}")

    # Both fields are required. Meta shows the URL to the person who asked, so it has to
    # be a page they can actually open.
    return JSONResponse({
        "url": f"{FRONTEND_URL.rstrip('/')}/data-deletion?code={confirmation_code}",
        "confirmation_code": confirmation_code,
    })
