"""
Inbound messaging endpoints — a chat platform (Slack today) driving OrgOS.

Thin by design: verify the request via the platform adapter, hand the canonical message
to the platform-neutral gateway, return the immediate ack. All logic lives in
app/messaging/*, so a new platform is a new adapter + one route here, nothing more.
"""

from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.core.logger import get_logger
from app.messaging.adapters.slack import SlackAdapter
from app.messaging.gateway import MessagingGateway

router = APIRouter(prefix="/messaging", tags=["messaging"])
log = get_logger(__name__)

_slack = SlackAdapter()
_gateway = MessagingGateway()


def _headers(request: Request) -> dict:
    return {k.lower(): v for k, v in request.headers.items()}


@router.post("/slack/command")
async def slack_command(request: Request):
    """Slack slash command (`/orgos …`). Must respond within ~3s, so we verify, kick off
    the work in the background (inside the gateway), and return an immediate ack."""
    raw = await request.body()
    headers = _headers(request)
    if not _slack.verify(headers, raw):
        return PlainTextResponse("invalid signature", status_code=401)

    # Slack slash commands are application/x-www-form-urlencoded. Parse the raw body
    # ourselves rather than request.form() — that path needs the python-multipart package,
    # which isn't a dependency here, and its absence 500'd every command in production.
    form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
    msg = _slack.parse(headers, raw, form)
    if msg is None:
        return PlainTextResponse("", status_code=200)

    reply = _gateway.handle(msg)
    return JSONResponse({
        "response_type": "ephemeral" if reply.ephemeral else "in_channel",
        "text": reply.text,
    })
