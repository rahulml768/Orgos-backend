"""Where a sending platform tells us what happened.

The endpoint stores and returns. It does not look up a lead, does not touch a conversation
and does not call an agent, because everything it does inside the request is something that
can fail while the provider is already being told "200 OK" - and a provider that hears 200
never sends that event again.
"""

from fastapi import APIRouter, Body, Header, Path, Query, Request

from app.core.config import SALES_WEBHOOK_SECRET
from app.core.logger import get_logger
from app.core.response import error, success
from app.repositories.sales_event_repository import (
    BOUNCED, OPENED, REPLY_RECEIVED, SENT, UNSUBSCRIBED, SalesEventRepository)

router = APIRouter(prefix="/sales/webhooks", tags=["sales"])
log = get_logger(__name__)

_events = SalesEventRepository()

#: Every provider names these differently. Mapping happens here, at the edge, so the worker
#: never learns a vendor's vocabulary and swapping platforms is a change to this dict.
_EVENT_NAMES = {
    "reply_received": REPLY_RECEIVED, "email_reply": REPLY_RECEIVED,
    "lead_replied": REPLY_RECEIVED, "reply": REPLY_RECEIVED,
    "email_bounce": BOUNCED, "bounced": BOUNCED, "bounce": BOUNCED,
    "unsubscribed": UNSUBSCRIBED, "email_unsubscribe": UNSUBSCRIBED,
    "unsubscribe": UNSUBSCRIBED, "opt_out": UNSUBSCRIBED,
    "email_open": OPENED, "opened": OPENED, "open": OPENED,
    "email_sent": SENT, "sent": SENT,
}


def _normalise_type(raw: str) -> str | None:
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _EVENT_NAMES.get(key)


@router.post("/{provider}/{company_id}")
async def receive(
    request: Request,
    provider: str = Path(..., description="smartlead | instantly | lemlist | apollo"),
    company_id: str = Path(...),
    token: str = Query("", description="shared secret configured with the provider"),
    body: dict = Body(...),
    x_webhook_token: str = Header("", alias="X-Webhook-Token"),
):
    """Store one delivery and return. A worker does the rest, later.

    The response deliberately says whether this delivery was new or a duplicate: a provider
    retrying is normal, and an endpoint that reports every arrival as fresh hides the one
    case worth watching - the same event arriving over and over because our 200 is not
    reaching them.
    """
    if SALES_WEBHOOK_SECRET and (token or x_webhook_token) != SALES_WEBHOOK_SECRET:
        # A public URL that writes rows is a public URL that fills a table. Refused before
        # anything is stored, and without saying which half was wrong.
        log.warning(f"sales webhook rejected for {provider}/{company_id}")
        return error("unauthorised", status_code=401)

    kind = _normalise_type(body.get("event") or body.get("type") or body.get("event_type") or "")
    if not kind:
        # Stored anyway would mean a queue full of things no handler will ever pick up. Told
        # instead, so an unmapped event name is a five-minute fix rather than a mystery.
        log.info(f"sales webhook: unmapped event from {provider}: "
                 f"{str(body.get('event') or body.get('type'))[:40]}")
        return success(data={"stored": False, "reason": "event type not recognised"})

    result = _events.record(
        company_id,
        provider=provider.strip().lower(),
        type=kind,
        payload=body,
        provider_event_id=(str(body.get("event_id") or body.get("id") or "").strip() or None),
        lead_id=(str(body.get("lead_id") or "").strip() or None),
    )
    if not result.get("ok"):
        # A 500 is the honest answer: the provider should retry, and the unique index makes
        # that retry safe.
        return error("could not record the event", status_code=500)
    return success(data={"stored": not result["duplicate"],
                         "duplicate": result["duplicate"], "type": kind})
