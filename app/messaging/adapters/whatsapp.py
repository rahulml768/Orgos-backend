"""
WhatsApp adapter - Meta Cloud API.

The point of this one is reach. Slack is where a founder works; WhatsApp is where they
already are, on a phone, in a taxi, an hour after the meeting Alex is asking about. It is
the same Alex either way - the gateway is platform-neutral, so nothing about delegation,
approvals or the no-fabrication guards is reimplemented here. This file does two things
only: prove a request really came from Meta, and translate between their shapes and ours.

Two differences from Slack shape everything below:

  There is no channel and no thread. A WhatsApp conversation is one flat line per person,
  so the "workspace" is our business number and the identity that matters is the SENDER's
  phone. That is also what maps them to a company - see the gateway.

  A reply carries `context.id`, the id of the message being replied to. That is the exact
  equivalent of Slack's thread_ts and the reason answering a question works here at all:
  when the founder long-presses Alex's "what came out of that call?" and replies, we know
  precisely which question they answered.

Setup (one-time), at developers.facebook.com:
  1. Create an app → Business type → add the WhatsApp product.
  2. WhatsApp → API Setup → copy the Phone number ID → WHATSAPP_PHONE_NUMBER_ID.
  3. App Settings → Basic → App Secret → WHATSAPP_APP_SECRET.
  4. Create a System User with `whatsapp_business_messaging` and generate a PERMANENT
     token → WHATSAPP_ACCESS_TOKEN. (The 24-hour token on the API Setup page is for
     curl-ing once; in production it fails the next day and looks like a broken build.)
  5. Invent any string → WHATSAPP_VERIFY_TOKEN.
  6. WhatsApp → Configuration → Webhook:
       Callback URL = https://<backend>/api/v1/messaging/whatsapp/webhook
       Verify token = the string from step 5
     → Subscribe to the `messages` field.

The 24-hour rule is Meta's, not ours: a business may only send free-form text within 24
hours of the user's last message. Outside that window Meta requires a pre-approved template,
so a proactive nudge to someone who hasn't written in days is rejected. `send_text` reports
that honestly rather than pretending it delivered - see its docstring.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re

import httpx

from app.core.config import (
    WHATSAPP_ACCESS_TOKEN,
    WHATSAPP_API_VERSION,
    WHATSAPP_APP_ID,
    WHATSAPP_APP_SECRET,
    WHATSAPP_PHONE_NUMBER_ID,
    WHATSAPP_VERIFY_TOKEN,
    WHATSAPP_WABA_ID,
)
from app.core.logger import get_logger
from app.messaging.adapters.base import PlatformAdapter
from app.messaging.adapters.whatsapp_format import split_for_whatsapp, to_whatsapp
from app.messaging.events import InboundMessage, MessageKind, Platform

log = get_logger(__name__)

_GRAPH = "https://graph.facebook.com"

#: Message types we can actually read. An image or a voice note is a real message from a
#: real person, but we have nothing to do with the bytes yet, so it gets an honest "I can
#: only read text" rather than silence - see `unsupported_note`.
_TEXT_TYPES = {"text"}


#: How a decision is written into a button id, and read back out of it.
#:
#: The id is the ONLY thing that survives a tap. Slack hands back a response_url that can be
#: used to look the interaction up and rewrite it; Meta hands back exactly the string we
#: sent and nothing else. So the id has to carry both halves - which decision, and what it
#: was about - and the two functions live next to each other because a build and a parse
#: that drift apart produce buttons that come back meaning nothing.
_DECISION_SEP = "::"
#: "edit" sits alongside the two decisions because it arrives the same way - a tapped button
#: whose id has to survive the round trip - but it is NOT one. It changes what is being
#: approved and leaves the approval open, so everything downstream has to keep the two
#: apart: a tap that edits must never fall through to a branch that decides.
DECISIONS = ("approve", "reject")
TAPS = ("approve", "reject", "edit")


def button_id(decision: str, approval_id: str) -> str:
    """The id to put on a button so the tap can be acted on when it returns."""
    return f"{decision}{_DECISION_SEP}{approval_id}"


def read_button_id(value: str) -> tuple[str, str]:
    """(tap, approval_id) from a tapped button, or ("", "") if it is not one of ours.

    Strict about the word: anything not in `TAPS` is refused rather than passed along,
    because whatever is downstream of this turns a string into an action on somebody's mail.
    An unrecognised id is a button from another feature, an older format, or a person typing
    - none of which should touch an approval.
    """
    decision, _, approval_id = str(value or "").partition(_DECISION_SEP)
    decision, approval_id = decision.strip().lower(), approval_id.strip()
    if decision not in TAPS or not approval_id:
        return "", ""
    return decision, approval_id


def _api(path: str) -> str:
    return f"{_GRAPH}/{WHATSAPP_API_VERSION}/{path}"


def normalise_phone(number: str) -> str:
    """Digits only, no +, no spaces, no dashes.

    Meta sends `919876543210`; a founder types `+91 98765 43210` into their profile. The
    same person in two formats is two people to a database, and the one that matters here
    silently stops matching - so every phone crossing this boundary is normalised once.
    """
    return re.sub(r"\D", "", number or "")


def _button_reply(message: dict) -> dict | None:
    """The tapped button inside a message, if that is what this is.

    Meta wraps two different things in `interactive`: `button_reply` (they tapped one of
    ours) and `list_reply` (a picker we do not send). Only the first is ours, and matching on
    `type == "interactive"` alone would claim the other one too.
    """
    if (message or {}).get("type") != "interactive":
        return None
    interactive = message.get("interactive") or {}
    if interactive.get("type") != "button_reply":
        return None
    reply = interactive.get("button_reply") or {}
    return reply if reply.get("id") else None


def parse_interactivity(raw_body: bytes) -> dict | None:
    """A tapped Approve/Reject button, in the shape the gateway already handles.

    Named to match the Slack adapter's function of the same name, because it answers the
    same question and the gateway should not have to care which platform a decision came
    from. What differs is carried in the fields:

      Slack sends a workspace id, and the workspace IS the authority - a click came from an
      authenticated member of it. Here there is no workspace. The authority is the SENDER'S
      PHONE, which is also how the gateway maps an ordinary WhatsApp message to a company,
      so `sender` is the field that matters and the caller must resolve it the same way.

      Slack sends a response_url that rewrites the card into its own outcome. Meta has no
      equivalent - a sent message cannot be edited - so there is none here, and the outcome
      has to arrive as a new message. Which also means the original card keeps its buttons
      and can be tapped again; whatever acts on this has to expect a second tap.

    Returns None for anything that is not one of our buttons, including a list picker, a
    delivery receipt, or an id in a format we no longer send.
    """
    try:
        payload = json.loads((raw_body or b"").decode("utf-8", "replace"))
    except ValueError:
        return None
    if payload.get("object") != "whatsapp_business_account":
        return None

    value, message = WhatsAppAdapter._first_message_public(payload)
    if not message:
        return None
    reply = _button_reply(message)
    if not reply:
        return None

    decision, approval_id = read_button_id(reply.get("id") or "")
    if not decision:
        return None
    sender = normalise_phone(message.get("from") or "")
    if not sender:
        return None

    return {
        "decision": decision,
        "approval_id": approval_id,
        "sender": sender,
        "user_name": WhatsAppAdapter._contact_name(value, sender),
        "message_id": message.get("id") or "",
        "title": (reply.get("title") or "").strip(),
    }


class WhatsAppAdapter(PlatformAdapter):

    # ── Security ──────────────────────────────────────────────────────────────

    def verify(self, headers: dict, raw_body: bytes) -> bool:
        """HMAC-SHA256 of the raw body with the app secret, as `sha256=<hex>`.

        Meta signs the bytes exactly as sent, so this must run on the raw body - re-encoding
        parsed JSON reorders keys and changes whitespace, and the signature stops matching
        for reasons that look like an attack.
        """
        secret = WHATSAPP_APP_SECRET
        if not secret:
            log.warning("WhatsApp verify: WHATSAPP_APP_SECRET not set - rejecting")
            return False
        sent = (headers.get("x-hub-signature-256") or "").strip()
        if not sent.startswith("sha256="):
            return False
        digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sent[7:], digest)

    @staticmethod
    def challenge(params: dict) -> str | None:
        """Meta activates a webhook by GETting it with a token we chose. Echo the challenge
        back only if the token matches - this endpoint is public, and answering any
        challenge would let anyone point their app at our URL.

        Returns the challenge to echo, or None if this isn't a valid handshake.
        """
        if params.get("hub.mode") != "subscribe":
            return None
        if not WHATSAPP_VERIFY_TOKEN:
            log.warning("WhatsApp challenge: WHATSAPP_VERIFY_TOKEN not set - rejecting")
            return None
        if not hmac.compare_digest(str(params.get("hub.verify_token") or ""),
                                   WHATSAPP_VERIFY_TOKEN):
            log.warning("WhatsApp challenge: verify token mismatch - rejecting")
            return None
        return str(params.get("hub.challenge") or "")

    # ── Translation ───────────────────────────────────────────────────────────

    def parse(self, headers: dict, raw_body: bytes) -> InboundMessage | None:
        try:
            payload = json.loads(raw_body.decode("utf-8", "replace"))
        except ValueError:
            return None
        if payload.get("object") != "whatsapp_business_account":
            return None

        value, message = self._first_message(payload)
        if not message:
            return None

        # A tapped button is a DECISION, not a turn in a conversation, and it arrives on
        # this same webhook. Returning None hands it to `parse_interactivity` instead of
        # putting "Approve" in front of Alex as though someone had typed it - which would
        # answer nothing and leave the approval still pending.
        if _button_reply(message):
            return None

        # Delivery receipts arrive on the same webhook as messages. Treating "your message
        # was read" as a person saying something is an instant infinite loop.
        if message.get("type") not in _TEXT_TYPES:
            return self._unsupported(value, message)

        text = ((message.get("text") or {}).get("body") or "").strip()
        if not text:
            return None

        sender = normalise_phone(message.get("from") or "")
        if not sender:
            return None
        # What they replied TO, if anything. This is our thread id: it is how an answer
        # finds the question it answers.
        context_id = (message.get("context") or {}).get("id") or ""
        business_number_id = (value.get("metadata") or {}).get("phone_number_id") or ""

        convo = _WhatsAppConversation(sender, message.get("id") or "")
        return InboundMessage(
            platform=Platform.WHATSAPP,
            # There is no workspace here; the business number is the closest thing, and
            # the gateway resolves the company from the SENDER instead.
            workspace_id=business_number_id,
            user_id=sender,
            user_name=self._contact_name(value, sender),
            channel_id=sender,
            text=text,
            # Every WhatsApp message is a direct message. There is no room to be
            # mentioned in.
            kind=MessageKind.DIRECT,
            # A reply threads to what it answered; an ordinary message is just the
            # ongoing conversation with this person.
            thread_id=context_id or sender,
            thread_reply=bool(context_id),
            event_id=message.get("id") or "",
            reply=convo.reply,
            ack=convo.ack,
            progress=convo.progress,
            send_file=convo.send_file,
            raw=payload,
        )

    @staticmethod
    def _first_message_public(payload: dict) -> tuple[dict, dict | None]:
        """`_first_message` for callers outside the class - see `parse_interactivity`."""
        return WhatsAppAdapter._first_message(payload)

    @staticmethod
    def _first_message(payload: dict) -> tuple[dict, dict | None]:
        """Meta nests one message four levels deep and can batch several. We take the
        first: each webhook delivery is acked separately and batching is rare, so handling
        one keeps the path identical to every other adapter."""
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                messages = value.get("messages") or []
                if messages:
                    return value, messages[0]
        return {}, None

    def _unsupported(self, value: dict, message: dict) -> InboundMessage | None:
        """A voice note or photo is a real person really talking to us. Saying nothing
        looks broken; saying what we can actually do costs one message."""
        sender = normalise_phone(message.get("from") or "")
        if not sender:
            return None
        kind = message.get("type") or "that"
        convo = _WhatsAppConversation(sender, message.get("id") or "")
        convo.reply(f"I can only read text right now - {kind} messages aren't something I "
                    f"can open yet. Type it and I'm on it.")
        log.info(f"whatsapp: replied to unsupported message type {kind!r}")
        return None

    @staticmethod
    def _contact_name(value: dict, sender: str) -> str:
        for contact in value.get("contacts") or []:
            if normalise_phone(contact.get("wa_id") or "") == sender:
                return ((contact.get("profile") or {}).get("name") or "").strip()
        return ""


class _WhatsAppConversation:
    """One inbound message's reply address: who wrote, and which message to reply under."""

    #: Meta clears the typing bubble at ~25s. Refreshing a little under that keeps it
    #: continuous without turning progress events into a stream of API calls.
    _TYPING_REFRESH_SECONDS = 20

    def __init__(self, to: str, source_id: str):
        self._to = to
        self._source_id = source_id
        self._typing_at = 0.0

    def ack(self) -> None:
        """The native 'seen' plus the typing bubble: read, and working on it.

        A bot posting "on it" is, on a phone, just another notification to clear. The
        typing bubble says the same thing in the idiom WhatsApp already has, and costs no
        extra request - it rides along with the read receipt.
        """
        self._show_typing()

    def progress(self, _line: str) -> None:
        """Alex's progress events, translated into the only thing WhatsApp can show.

        Slack gets a status line it can edit in place; WhatsApp has no such thing, and
        sending each step as a message would buzz a phone five times for one answer. So
        the CONTENT of each step is dropped and only its timing is used, to keep the
        bubble alive: a real SEO audit runs well past Meta's 25-second window, and a
        conversation that goes silent for two minutes reads as broken.
        """
        self._show_typing()

    def _show_typing(self) -> None:
        import time
        now = time.monotonic()
        if now - self._typing_at < self._TYPING_REFRESH_SECONDS:
            return
        self._typing_at = now
        mark_read(self._source_id, typing=True)

    def reply(self, message: str) -> None:
        send_text(self._to, message, reply_to=self._source_id)

    def send_file(self, path: str, filename: str = "") -> None:
        """The deliverable itself, in the conversation that asked for it.

        Not threaded under the original message, unlike the reply: the file follows an
        answer that is already quoting it, and a second quote of the same message reads
        as a repeat rather than a continuation.
        """
        send_document(self._to, path, filename=filename)


# ── Outbound ────────────────────────────────────────────────────────────────────

def configured() -> bool:
    return bool(WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID)


def _call(path: str, body: dict, timeout: float = 15) -> dict:
    """One POST to the Graph API. Never raises - a failed read receipt must not take down
    the answer it was decorating."""
    if not configured():
        log.warning("WhatsApp send skipped: access token / phone number id not set")
        return {}
    try:
        res = httpx.post(
            _api(path),
            headers={"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
                     "Content-Type": "application/json"},
            json=body, timeout=timeout,
        )
        data = res.json() if res.content else {}
        if res.status_code >= 400:
            err = (data.get("error") or {})
            log.warning(f"WhatsApp {path} failed ({res.status_code}): "
                        f"{err.get('code')} {err.get('message')}")
            return {"error": err}
        return data
    except Exception as e:
        log.warning(f"WhatsApp {path} error: {e}")
        return {}


def _get(path: str, params: dict | None = None, timeout: float = 15,
         *, token: str = "") -> dict:
    """One GET to the Graph API. Same contract as `_call`: never raises, errors come
    back as data so a caller can report them instead of dying on them.

    `token` overrides the business token for the one read that cannot use it: an app's own
    webhook subscriptions are only legible to an app access token. Passing it as a query
    parameter would not work - the Authorization header wins whenever both are present, so
    the override has to replace the header, not sit beside it.
    """
    bearer = token or WHATSAPP_ACCESS_TOKEN
    if not bearer:
        return {"error": {"message": "WHATSAPP_ACCESS_TOKEN is not set"}}
    try:
        res = httpx.get(
            _api(path),
            headers={"Authorization": f"Bearer {bearer}"},
            params=params or {}, timeout=timeout,
        )
        data = res.json() if res.content else {}
        if res.status_code >= 400:
            return {"error": data.get("error") or {"message": f"HTTP {res.status_code}"}}
        return data
    except Exception as e:
        return {"error": {"message": str(e)[:200]}}


def diagnose() -> dict:
    """Is this workspace's WhatsApp actually wired up, end to end?

    Presence of the four settings was never the hard part - the setup steps that go wrong
    are the ones with no feedback anywhere. Two in particular:

      * The token may be valid and still have no access to this phone number, if the
        system user was assigned the app but not the WhatsApp account. Meta answers that
        with a permission error at send time, which reads exactly like a bad token.
      * Configuring a webhook and SUBSCRIBING THE APP TO THE WABA are different actions.
        Miss the second and everything looks configured, the webhook shows green, and not
        one message is ever delivered - which is precisely the silence this was written to
        explain.

    Every check is a real call, so this says what Meta says rather than what we hope.
    """
    out: dict = {
        "configured": configured(),
        "phone_number": {"ok": False},
        "waba_subscription": {"ok": False, "checked": False},
    }
    if not configured():
        out["verdict"] = "Set WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID first."
        return out

    number = _get(WHATSAPP_PHONE_NUMBER_ID,
                  {"fields": "display_phone_number,verified_name,quality_rating"})
    if number.get("error"):
        out["phone_number"] = {"ok": False, "error": number["error"].get("message")}
        out["verdict"] = ("The token cannot reach this phone number. Check the system user "
                          "has the WhatsApp account assigned, not only the app.")
        return out
    # Reachable, and nothing about who they are. This has to be openable from a browser
    # to be any use during setup, so it says whether things work and not what they are -
    # the number and the business name are not diagnostics, they are just identity.
    out["phone_number"] = {"ok": True, "quality": number.get("quality_rating")}

    waba = WHATSAPP_WABA_ID
    if not waba:
        out["waba_subscription"] = {
            "ok": False, "checked": False,
            "hint": "Set WHATSAPP_WABA_ID to let this check whether the app is subscribed "
                    "to the WhatsApp account - the step that silently stops delivery."}
        out["verdict"] = "Sending should work. Delivery of incoming messages is unverified."
        return out

    subs = _get(f"{waba}/subscribed_apps")
    if subs.get("error"):
        out["waba_subscription"] = {"ok": False, "checked": True,
                                    "error": subs["error"].get("message")}
        out["verdict"] = "Could not read the subscription - see the error."
        return out
    apps = subs.get("data") or []
    out["waba_subscription"] = {"ok": bool(apps), "checked": True, "apps": len(apps)}
    if not apps:
        out["verdict"] = ("THIS IS THE PROBLEM: the app is not subscribed to the WhatsApp "
                          "account, so Meta delivers nothing. Subscribe it and retry.")
        return out

    # A WhatsApp account can carry more than one subscribed app, and Meta does not promise
    # an order. Reading only the first would raise a false alarm the moment ours is not
    # listed first - a check that cries wolf is worse than no check, because the next real
    # mismatch gets waved away.
    ids = [((a.get("whatsapp_business_api_data") or {}).get("id") or "") for a in apps]
    ids = [i for i in ids if i]
    subscribed_id = (WHATSAPP_APP_ID if WHATSAPP_APP_ID in ids
                     else (ids[0] if ids else ""))
    out["waba_subscription"]["app_id"] = subscribed_id
    if len(ids) > 1:
        # Every subscribed app receives a copy of every incoming message. Ours working is
        # not the same as ours being the only one reading them.
        out["waba_subscription"]["also_subscribed"] = [i for i in ids if i != subscribed_id]

    # The one comparison that took a day to make by hand. Two Meta apps can each look
    # perfectly configured - one holds the webhook and the secret, the other holds the
    # WhatsApp subscription - and Meta then delivers to the app we are not running. There
    # is no screen anywhere that shows both ids side by side, so this does.
    if WHATSAPP_APP_ID and subscribed_id and WHATSAPP_APP_ID != subscribed_id:
        out["app"] = {"ok": False, "ours": WHATSAPP_APP_ID, "subscribed": subscribed_id}
        out["verdict"] = (
            f"THIS IS THE PROBLEM: the WhatsApp account is subscribed to app "
            f"{subscribed_id}, but this server is app {WHATSAPP_APP_ID}. Meta delivers "
            f"every incoming message to the other app's callback URL, so nothing reaches "
            f"us. Subscribe app {WHATSAPP_APP_ID} to the account - POST /whatsapp/subscribe "
            f"does it, provided WHATSAPP_ACCESS_TOKEN belongs to that app.")
        return out
    if WHATSAPP_APP_ID:
        out["app"] = {"ok": True, "ours": WHATSAPP_APP_ID}

    out["webhook"] = _webhook_fields(WHATSAPP_APP_ID or subscribed_id)
    # An unfinished check is not a passed one. Reporting "wired up" off the back of a
    # check that errored is the exact failure mode this endpoint exists to catch.
    out["verdict"] = out["webhook"].get("verdict") or (
        "Sending works and the app is subscribed, but the webhook could not be read - "
        "see webhook.error. Incoming delivery is UNVERIFIED.")
    return out


def _webhook_fields(app_id: str) -> dict:
    """Is the app actually listening for `messages`, and at OUR address?

    Subscribing the app to the WhatsApp account and subscribing to the `messages` FIELD
    are, maddeningly, two more separate actions - and the second one is per-app, not
    per-account, so nothing on the WhatsApp side of the dashboard reflects it. An account
    with a green webhook and no `messages` field delivers exactly nothing, forever.

    This also returns the callback URL Meta believes it is delivering to. A stale one -
    left over from a tunnel used while testing, or a backend that has since moved - is the
    other way this fails while every screen looks correct.

    Reads through an app access token (`id|secret`), which is the only credential allowed
    to read an app's own subscriptions; the user token cannot.
    """
    if not (app_id and WHATSAPP_APP_SECRET):
        return {"checked": False,
                "hint": "Set WHATSAPP_APP_SECRET to check the webhook field subscription."}

    subs = _get(f"{app_id}/subscriptions", token=f"{app_id}|{WHATSAPP_APP_SECRET}")
    if subs.get("error"):
        msg = subs["error"].get("message") or ""
        out = {"checked": True, "ok": False, "error": msg, "app_id": app_id}
        if "signature" in msg.lower() or "OAuth" in msg:
            # The pair is rejected, so the secret does not belong to the app the WhatsApp
            # account is subscribed to. That is not merely a failed check: the webhook
            # verifies every incoming request against this same secret, so nothing Meta
            # sends can ever pass. It is the likeliest reason for total silence.
            out["verdict"] = (
                f"THIS IS PROBABLY THE PROBLEM: WHATSAPP_APP_SECRET does not belong to "
                f"app {app_id}, which is the app your WhatsApp account is subscribed to. "
                f"Incoming messages are signed with THAT app's secret, so every delivery "
                f"fails our signature check. Copy the secret from app {app_id} "
                f"(App Settings -> Basic) into WHATSAPP_APP_SECRET.")
        return out

    wa = next((d for d in (subs.get("data") or [])
               if d.get("object") == "whatsapp_business_account"), None)
    if not wa:
        return {"checked": True, "ok": False, "callback_url": "",
                "verdict": "THIS IS THE PROBLEM: no WhatsApp webhook is configured on this "
                           "app at all. Add the callback URL and verify token, then "
                           "subscribe the `messages` field."}

    fields = sorted((f.get("name") or "") for f in (wa.get("fields") or []))
    has_messages = "messages" in fields
    out = {"checked": True, "ok": has_messages and bool(wa.get("active", True)),
           "fields": fields, "active": wa.get("active"),
           "callback_url": wa.get("callback_url") or ""}
    if not has_messages:
        out["verdict"] = ("THIS IS THE PROBLEM: the webhook exists but the `messages` "
                          "field is not subscribed, so Meta sends nothing when someone "
                          "writes. Subscribe `messages` and retry.")
    elif not wa.get("active", True):
        out["verdict"] = ("THIS IS THE PROBLEM: Meta has deactivated this webhook, which "
                          "it does after repeated failed deliveries. Reactivate it - and "
                          "note a server that sleeps will get it deactivated again.")
    else:
        out["verdict"] = ("Wired up end to end. If a message still gets no reply, check "
                          "the callback URL above is this server, then look for a POST to "
                          "/whatsapp/webhook in the logs.")
    return out


def subscribe_to_waba() -> dict:
    """Subscribe this app to the WhatsApp account, so Meta starts delivering messages."""
    if not WHATSAPP_WABA_ID:
        return {"error": {"message": "WHATSAPP_WABA_ID is not set"}}
    return _call(f"{WHATSAPP_WABA_ID}/subscribed_apps", {})


#: What Meta will accept as a document. Anything outside this list is rejected at upload,
#: so there is no point discovering it at send time.
_DOC_MIME_OK = {
    "application/pdf",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "text/plain",
}

#: Extensions that ARE text, whatever their proper mime type says. A .csv is
#: `text/csv` and a .md is `text/markdown`, neither of which Meta takes - but both are
#: plain text, so they upload as text/plain and are saved under their real filename. The
#: phone then opens them with whatever handles that extension. This is a transport
#: detail, not a lie about the file: the bytes and the name both arrive unchanged.
_TEXT_LIKE = {".csv", ".md", ".txt", ".json", ".html", ".htm", ".xml", ".log"}

#: Meta's document ceiling. Checked here so an oversized file fails as a clear log line
#: rather than a 100MB upload that is rejected at the end.
_MAX_DOCUMENT_BYTES = 100 * 1024 * 1024


def upload_media(path, mime: str = "") -> str:
    """Put a file on Meta's servers, return its media id. "" if it cannot be sent.

    Uploading rather than linking is the whole point. A deliverable is a company's own
    report, and the alternative - a public URL Meta can fetch - would mean any deliverable
    sent to WhatsApp is readable by anyone who has, or guesses, that address.
    """
    from pathlib import Path as _Path

    p = _Path(path)
    if not p.is_file():
        log.warning(f"whatsapp: nothing to upload at {p}")
        return ""
    size = p.stat().st_size
    if size > _MAX_DOCUMENT_BYTES:
        log.warning(f"whatsapp: {p.name} is {size} bytes, over Meta's document limit")
        return ""

    suffix = p.suffix.lower()
    upload_mime = mime if mime in _DOC_MIME_OK else (
        "text/plain" if suffix in _TEXT_LIKE else "")
    if not upload_mime:
        log.info(f"whatsapp: {p.name} ({mime or suffix}) is not a type WhatsApp accepts")
        return ""

    if not configured():
        return ""
    try:
        with p.open("rb") as fh:
            res = httpx.post(
                _api(f"{WHATSAPP_PHONE_NUMBER_ID}/media"),
                headers={"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"},
                data={"messaging_product": "whatsapp", "type": upload_mime},
                files={"file": (p.name, fh, upload_mime)},
                timeout=60,
            )
        data = res.json() if res.content else {}
        if res.status_code >= 400:
            log.warning(f"whatsapp media upload failed for {p.name}: {data}")
            return ""
        return data.get("id") or ""
    except Exception as e:
        log.warning(f"whatsapp media upload errored for {p.name}: {e}")
        return ""


def send_document(to: str, path, *, filename: str = "", caption: str = "",
                  mime: str = "", reply_to: str = "") -> dict:
    """Send a file as a WhatsApp document. Returns {} if it could not be sent.

    `filename` is what lands on the phone, so it keeps the real extension even when the
    upload had to be declared as plain text - that name is what decides which app opens it.
    """
    from pathlib import Path as _Path

    number = normalise_phone(to)
    p = _Path(path)
    if not number:
        return {}
    media_id = upload_media(p, mime or "")
    if not media_id:
        return {}

    document: dict = {"id": media_id, "filename": filename or p.name}
    if caption:
        document["caption"] = caption[:1024]
    body: dict = {"messaging_product": "whatsapp", "recipient_type": "individual",
                  "to": number, "type": "document", "document": document}
    if reply_to:
        body["context"] = {"message_id": reply_to}
    return _call(f"{WHATSAPP_PHONE_NUMBER_ID}/messages", body)


def send_text(to: str, message: str, *, reply_to: str = "") -> dict:
    """Send a message, splitting it if WhatsApp won't take it in one.

    Returns Meta's response for the FIRST chunk, because that is the message a later reply
    will quote - the continuation pieces are not something anyone answers.

    Outside Meta's 24-hour customer-service window this is rejected (error 131047) and the
    caller gets `{"error": ...}` rather than a false success. That is deliberate: a nudge
    that silently evaporated is worse than one that never claimed to have been sent.
    """
    number = normalise_phone(to)
    chunks = split_for_whatsapp(to_whatsapp(message))
    if not (number and chunks):
        return {}

    first: dict = {}
    for i, chunk in enumerate(chunks):
        body: dict = {"messaging_product": "whatsapp", "to": number,
                      "type": "text", "text": {"body": chunk, "preview_url": False}}
        # Only the opening chunk quotes their message; quoting it from every piece of a
        # long answer turns one reply into a wall of repeated quotes.
        if reply_to and i == 0:
            body["context"] = {"message_id": reply_to}
        res = _call(f"{WHATSAPP_PHONE_NUMBER_ID}/messages", body)
        if i == 0:
            first = res
        if res.get("error"):
            break
    return first


#: Meta's limits on an interactive button message. Enforced here rather than discovered at
#: send time: the Graph API rejects the whole message for any one of them, and the rejection
#: arrives as a generic 400 that reads like a broken integration rather than a title two
#: characters too long.
BUTTON_MAX = 3           # buttons per message
BUTTON_TITLE_MAX = 20    # characters on the button face
BUTTON_ID_MAX = 256      # characters in the id that comes back to us
BODY_MAX = 1024          # characters of message body


def send_buttons(to: str, message: str, buttons: list[tuple[str, str]], *,
                 reply_to: str = "") -> dict:
    """A message with tappable reply buttons - Meta's `interactive` type.

    WHAT THIS IS FOR. An approval is the one thing that genuinely needs the person rather
    than a conversation with them, and asking for it in prose ("reply YES to approve") puts
    the work of composing an answer on someone who is on a phone. Slack solved this with
    Block Kit; this is the same idea in the place the founder actually is.

    `buttons` is [(id, title)]. The id comes back verbatim in the webhook when they tap, so
    it is what carries the decision AND what it was about - there is no equivalent of
    Slack's response_url to look anything up with afterwards.

    NO SPLITTING, unlike `send_text`. A long body is truncated instead, because Meta allows
    exactly one interactive message and a second chunk would arrive as a separate text with
    no buttons on it - which reads as the question being asked twice and answered once.
    Callers put the detail in a text message before this one.

    Meta's 24-hour rule applies exactly as it does to text: outside it this is rejected and
    the caller gets `{"error": ...}` rather than a false success.
    """
    number = normalise_phone(to)
    body = (to_whatsapp(message) or "").strip()
    if not (number and body and buttons):
        return {}

    rows = []
    for bid, title in buttons[:BUTTON_MAX]:
        bid, title = str(bid or "").strip(), str(title or "").strip()
        if not (bid and title):
            # A button with no id cannot be acted on when it comes back, and one with no
            # title renders as a blank the founder is invited to tap. Neither is worth
            # sending; dropping it beats failing the whole approval.
            continue
        rows.append({"type": "reply",
                     "reply": {"id": bid[:BUTTON_ID_MAX], "title": title[:BUTTON_TITLE_MAX]}})
    if not rows:
        return {}

    payload: dict = {
        "messaging_product": "whatsapp", "to": number, "type": "interactive",
        "interactive": {"type": "button",
                        "body": {"text": body[:BODY_MAX]},
                        "action": {"buttons": rows}},
    }
    if reply_to:
        payload["context"] = {"message_id": reply_to}
    return _call(f"{WHATSAPP_PHONE_NUMBER_ID}/messages", payload)


def sent_message_id(response: dict) -> str:
    """The wamid of a message we just sent - what an answer to it will quote back."""
    messages = (response or {}).get("messages") or []
    return (messages[0].get("id") or "") if messages else ""


def mark_read(message_id: str, *, typing: bool = False) -> None:
    """Blue ticks, and optionally the typing bubble.

    Meta carries both on one call, so showing that we are working costs nothing on top of
    showing that we read it. The bubble clears itself after about 25 seconds or the moment
    we send anything - we never have to take it down, which matters because a crash
    mid-answer would otherwise leave Alex typing forever.
    """
    if not message_id:
        return
    body = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
    if typing:
        body["typing_indicator"] = {"type": "text"}
    _call(f"{WHATSAPP_PHONE_NUMBER_ID}/messages", body)
