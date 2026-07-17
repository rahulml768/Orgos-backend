"""
Inbound messaging endpoints — a chat platform (Slack today) driving OrgOS.

Thin by design: verify the request via the platform adapter, hand the canonical message
to the platform-neutral gateway, return the immediate ack. All logic lives in
app/messaging/*, so a new platform is a new adapter + one route here, nothing more.
"""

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

    msg = _slack.parse(headers, raw)
    if msg is None:
        return PlainTextResponse("", status_code=200)

    reply = _gateway.handle(msg)
    return JSONResponse({
        "response_type": "ephemeral" if reply.ephemeral else "in_channel",
        "text": reply.text,
    })


@router.post("/slack/events")
async def slack_events(request: Request):
    """Slack Events API — DMs and @mentions, i.e. talking to OrgOS instead of commanding
    it. Slack wants a 200 within 3s and redelivers if it doesn't get one, so this route
    stays free of any work: verify, hand off, ack."""
    raw = await request.body()
    headers = _headers(request)

    # The URL-verification handshake is signed but carries no event, and it's how Slack
    # activates the subscription in the first place — answer it before anything else.
    challenge = _slack.challenge(raw)
    if challenge is not None:
        if not _slack.verify(headers, raw):
            return PlainTextResponse("invalid signature", status_code=401)
        return JSONResponse({"challenge": challenge})

    if not _slack.verify(headers, raw):
        return PlainTextResponse("invalid signature", status_code=401)

    # A retry means our first ack was slow, not that it failed — the original delivery is
    # already being worked on, so answering it again would double-post.
    if _slack.is_retry(headers):
        return PlainTextResponse("", status_code=200)

    msg = _slack.parse(headers, raw)
    if msg is not None:
        _gateway.handle(msg)
    return PlainTextResponse("", status_code=200)
