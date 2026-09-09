"""
Inbound messaging endpoints - a chat platform (Slack, WhatsApp) driving Zavorik AI.

Thin by design: verify the request via the platform adapter, hand the canonical message
to the platform-neutral gateway, return the immediate ack. All logic lives in
app/messaging/*, so a new platform is a new adapter + one route here, nothing more.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.core.dependencies import get_current_user_with_session
from app.core.logger import get_logger
from app.messaging.adapters.slack import SlackAdapter
from app.messaging.adapters.whatsapp import WhatsAppAdapter
from app.messaging.gateway import MessagingGateway

router = APIRouter(prefix="/messaging", tags=["messaging"])
log = get_logger(__name__)

_slack = SlackAdapter()
_whatsapp = WhatsAppAdapter()
_gateway = MessagingGateway()


def _headers(request: Request) -> dict:
    return {k.lower(): v for k, v in request.headers.items()}


@router.get("/slack/health")
async def slack_health():
    """Config sanity check for the Slack integration - presence only, never a secret.

    The whole path is silent when misconfigured (no token → the bot can't post its own
    error), so this is the one place that says out loud what production actually has. It
    also live-checks the token against Slack, since a present-but-wrong token fails
    exactly like a missing one.
    """
    from app.core.config import (
        SLACK_BOT_OUTBOUND_COMPANY_IDS, SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET,
    )

    token_ok = False
    token_team = None
    token_err = None
    if SLACK_BOT_TOKEN:
        try:
            import httpx
            res = httpx.post("https://slack.com/api/auth.test",
                             headers={"Authorization": f"Bearer {SLACK_BOT_TOKEN}"},
                             timeout=8)
            data = res.json()
            token_ok = bool(data.get("ok"))
            token_team = data.get("team")
            token_err = None if token_ok else data.get("error")
        except Exception as e:
            token_err = f"call failed: {e}"

    return JSONResponse({
        "signing_secret_set": bool(SLACK_SIGNING_SECRET),
        "bot_token_set": bool(SLACK_BOT_TOKEN),
        "bot_token_valid": token_ok,
        "bot_token_team": token_team,
        "bot_token_error": token_err,
        # Count only - the health route is public and company ids are not diagnostics a
        # stranger needs. This says whether shared-bot outbound routing was configured.
        "outbound_company_allowlist_count": len(SLACK_BOT_OUTBOUND_COMPANY_IDS),
    })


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
    """Slack Events API - DMs and @mentions, i.e. talking to Zavorik AI instead of commanding
    it. Slack wants a 200 within 3s and redelivers if it doesn't get one, so this route
    stays free of any work: verify, hand off, ack."""
    raw = await request.body()
    headers = _headers(request)

    # The URL-verification handshake is signed but carries no event, and it's how Slack
    # activates the subscription in the first place - answer it before anything else.
    challenge = _slack.challenge(raw)
    if challenge is not None:
        if not _slack.verify(headers, raw):
            return PlainTextResponse("invalid signature", status_code=401)
        return JSONResponse({"challenge": challenge})

    if not _slack.verify(headers, raw):
        return PlainTextResponse("invalid signature", status_code=401)

    # A retry means our first ack was slow, not that it failed - the original delivery is
    # already being worked on, so answering it again would double-post.
    if _slack.is_retry(headers):
        return PlainTextResponse("", status_code=200)

    msg = _slack.parse(headers, raw)
    if msg is not None:
        _gateway.handle(msg)
    return PlainTextResponse("", status_code=200)


@router.get("/whatsapp/webhook")
async def whatsapp_verify(request: Request):
    """Meta's one-time subscription handshake: a GET carrying a token we chose, which we
    echo the challenge back for. Answered as PLAIN TEXT - Meta compares the body byte for
    byte, and a JSON-quoted challenge fails verification with no useful error."""
    challenge = _whatsapp.challenge(dict(request.query_params))
    if challenge is None:
        return PlainTextResponse("verification failed", status_code=403)
    return PlainTextResponse(challenge, status_code=200)


@router.post("/whatsapp/webhook")
async def whatsapp_events(request: Request):
    """Inbound WhatsApp messages. Meta retries on anything that isn't a fast 200, so this
    route does no work: verify the signature, hand off, ack.

    A 200 is returned even for payloads we ignore (delivery receipts, message types we
    can't read). Anything else makes Meta redeliver, and redelivering a read receipt
    forever is how a webhook gets disabled."""
    raw = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    if not _whatsapp.verify(headers, raw):
        return PlainTextResponse("invalid signature", status_code=401)

    # A tapped Approve/Reject button arrives on this same webhook, unlike Slack where
    # interactions have their own endpoint. Checked first: `parse` deliberately returns
    # None for a tap, so asking the other way round would drop the decision silently.
    from app.messaging.adapters.whatsapp import parse_interactivity
    decision = parse_interactivity(raw)
    if decision is not None:
        _gateway.handle_whatsapp_decision(decision)
        return PlainTextResponse("", status_code=200)

    msg = _whatsapp.parse(headers, raw)
    if msg is not None:
        _gateway.handle(msg)
    return PlainTextResponse("", status_code=200)


@router.get("/whatsapp/health")
async def whatsapp_health():
    """Config sanity check - presence only, never a secret. The whole path is silent when
    misconfigured (no token → nothing can post its own error), so this is the one place
    that says out loud what production actually has."""
    from app.core.config import (
        WHATSAPP_ACCESS_TOKEN, WHATSAPP_APP_SECRET,
        WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_VERIFY_TOKEN, WHATSAPP_API_VERSION,
    )
    return JSONResponse({
        "app_secret_set": bool(WHATSAPP_APP_SECRET),
        "access_token_set": bool(WHATSAPP_ACCESS_TOKEN),
        "phone_number_id_set": bool(WHATSAPP_PHONE_NUMBER_ID),
        "verify_token_set": bool(WHATSAPP_VERIFY_TOKEN),
        "api_version": WHATSAPP_API_VERSION,
    })


@router.get("/whatsapp/diagnose")
async def whatsapp_diagnose():
    """Ask Meta what is actually wired up, rather than what we think is.

    `/health` reports which settings EXIST; this reports whether they WORK. The two are
    different questions, and the gap between them is where a WhatsApp setup dies quietly:
    four green settings, a verified webhook, and not one message ever delivered.

    Unauthenticated for the same reason `/health` is: the moment you need it, nothing is
    working yet, and a check you can only reach with a bearer token is a check nobody runs
    during setup. It returns booleans and Meta's own error text - no number, no business
    name, no credentials.
    """
    from app.messaging.adapters.whatsapp import diagnose
    return JSONResponse(diagnose())


@router.post("/whatsapp/subscribe")
async def whatsapp_subscribe(token: str = ""):
    """Subscribe this app to the WhatsApp account - the step the dashboard does not do.

    Gated on the webhook verify token rather than a session: this has to be runnable
    during setup, from a browser, before anything else works. That token is already a
    shared secret between this server and Meta, and nobody else has it.
    """
    from app.core.config import WHATSAPP_VERIFY_TOKEN
    from app.messaging.adapters.whatsapp import diagnose, subscribe_to_waba

    if not WHATSAPP_VERIFY_TOKEN or token != WHATSAPP_VERIFY_TOKEN:
        return JSONResponse({"error": "pass ?token=<your WHATSAPP_VERIFY_TOKEN>"},
                            status_code=403)
    result = subscribe_to_waba()
    if result.get("error"):
        return JSONResponse({"subscribed": False, "error": result["error"].get("message")},
                            status_code=400)
    return JSONResponse({"subscribed": True, "now": diagnose()})


@router.post("/slack/interactivity")
async def slack_interactivity(request: Request):
    """Slack Block Kit interactions - the Approve/Reject buttons on an approval card.
    Slack wants a 200 within 3s, and executing the approved action can take longer, so we
    verify, hand off to the background, and ack immediately. The card is rewritten to its
    outcome later via the interaction's response_url."""
    raw = await request.body()
    headers = _headers(request)
    if not _slack.verify(headers, raw):
        return PlainTextResponse("invalid signature", status_code=401)

    from app.messaging.adapters.slack import parse_interactivity
    data = parse_interactivity(raw)
    if data is not None:
        _gateway.handle_interactivity(data)
    return PlainTextResponse("", status_code=200)
