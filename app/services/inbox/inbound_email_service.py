"""What happens to a forwarded email between arriving and being understood.

Four questions, in this order, and the work stops at the first "no":

    1. WHICH company?   the +<token> suffix on the address it was sent to
    2. WHO sent it?     must be a member of that company
    3. SEEN IT BEFORE?  providers retry; a retry must not become a second draft
    4. store it

Nothing here is provider-specific. A provider adapter turns its own payload into
`InboundEmail` and calls `receive`; changing provider changes the adapter and nothing
else. That split is deliberate - the choice of inbound provider is the part of this most
likely to change, and it should not be able to reach the part that decides whose data
this is.

WHY STEP 2 IS THE WHOLE SECURITY MODEL. The address is public: it sits in the founder's
sent folder and in every thread they forward on. Anyone who has seen it can send to it.
Without a sender check, a stranger can post a fabricated "customer email" into someone's
workspace - and it would be triaged, drafted from, and eventually learned from. So an
email from an address that is not a member of that company is dropped, not quarantined:
there is no queue where it could sit and later be waved through by someone who assumed it
had been checked.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)


@dataclass
class InboundEmail:
    """One delivery, normalised. Filled by a provider adapter."""

    #: The address it was sent TO - carries the +<token> that names the workspace.
    to_address: str
    #: The address it was sent FROM - the founder's, and what membership is checked on.
    from_address: str
    #: The provider's unique id for this delivery. Used to drop retries.
    message_id: str
    subject: str = ""
    #: Everything the provider sent, untouched.
    raw: dict = field(default_factory=dict)


class Rejected(Exception):
    """Why an email was not accepted. Carried so the endpoint can log one clear line."""


def token_from_address(address: str) -> str | None:
    """The workspace token in `alex+<token>@host`, or None.

    Read from the local part rather than by splitting on '@' first, because the display
    form of a recipient is routinely `Alex <alex+abc@host>` and the raw local part may be
    quoted. Anything without a '+' is an address that names no workspace.
    """
    text = (address or "").strip()
    if "<" in text and ">" in text:
        text = text[text.rfind("<") + 1:text.rfind(">")]
    local = text.split("@", 1)[0].strip().strip('"')
    if "+" not in local:
        return None
    token = local.split("+", 1)[1].strip()
    return token or None


def normalise_address(address: str) -> str:
    """Just the address, lowercased - `Rahul <Rahul@X.com>` and `rahul@x.com` are one
    person, and a membership check that misses that rejects the founder's own mail."""
    text = (address or "").strip()
    if "<" in text and ">" in text:
        text = text[text.rfind("<") + 1:text.rfind(">")]
    return text.strip().strip('"').lower()


class InboundEmailService:

    def receive(self, email: InboundEmail) -> dict:
        """Accept a forwarded email, or say why not.

        Raises `Rejected` for anything that must not be stored. Returns the stored row,
        or `{"duplicate": True}` when this delivery has already been handled - which is a
        success, not a failure: the provider is retrying and wants a 200 so it stops.
        """
        token = token_from_address(email.to_address)
        if not token:
            raise Rejected(f"no workspace token in recipient {email.to_address!r}")

        company = self._company_for_token(token)
        if not company:
            raise Rejected(f"token does not match any workspace: {token!r}")

        sender = normalise_address(email.from_address)
        member_id = self._member_id(company["id"], sender)
        if not member_id:
            # Deliberately the same shape of refusal as an unknown token: an outsider
            # learns nothing from the difference between "no such workspace" and "you are
            # not in it", and neither answer is one we owe them.
            raise Rejected(f"{sender!r} is not a member of {company.get('name')!r}")

        if not email.message_id:
            raise Rejected("delivery has no message id - cannot tell a retry from a new email")

        stored = self._store(company["id"], member_id, sender, email)
        if stored is None:
            log.info(f"inbound email: already handled {email.message_id!r} - retry ignored")
            return {"duplicate": True, "company_id": company["id"]}

        log.info(f"inbound email stored for {company.get('name')!r} from {sender}: "
                 f"{(email.subject or '(no subject)')[:60]!r}")
        return stored

    # ── The three lookups ──────────────────────────────────────────────────────

    @staticmethod
    def _company_for_token(token: str) -> dict | None:
        try:
            rows = (supabase.table("companies").select("id,name")
                    .eq("inbound_token", token).limit(1).execute().data or [])
            return rows[0] if rows else None
        except Exception as e:
            # A lookup that could not run is not a match. Storing anyway would put a
            # stranger's email in whichever workspace happened to be guessed.
            log.warning(f"inbound email: company lookup failed: {e}")
            return None

    @staticmethod
    def _member_id(company_id: str, sender: str) -> str | None:
        """The user id behind this address, only if they are in THIS company.

        Two hops on purpose: the address identifies a person, membership decides whether
        that person may put work into this workspace. A founder who belongs to two
        companies must not be able to feed one company's mail into the other's by sending
        to the wrong token.
        """
        try:
            users = (supabase.table("users_profile").select("id")
                     .eq("email", sender).limit(2).execute().data or [])
            if not users:
                return None
            # An address on two profiles is ambiguous - refuse rather than pick one.
            if len(users) > 1:
                log.warning(f"inbound email: {sender!r} matches more than one profile")
                return None
            user_id = users[0]["id"]
            member = (supabase.table("company_members").select("id")
                      .eq("company_id", company_id).eq("user_id", user_id)
                      .limit(1).execute().data or [])
            return user_id if member else None
        except Exception as e:
            log.warning(f"inbound email: membership lookup failed: {e}")
            return None

    @staticmethod
    def _store(company_id: str, user_id: str, sender: str, email: InboundEmail) -> dict | None:
        return store_message(company_id, {
            "forwarded_by": sender,
            "forwarded_by_user": user_id,
            "message_id": email.message_id,
            "subject": (email.subject or "")[:500],
            "to_address": email.to_address,
            "raw": email.raw or {},
            "source": "forward",
        })


def store_message(company_id: str, fields: dict) -> dict | None:
    """Put one message on file, or None if it is already there.

    Shared by both doors deliberately. What differs between a forwarded email and one read
    from the mailbox is who may put it here - and that question is answered before this is
    called, by `receive` for one and by the sync for the other. What happens afterwards is
    identical, and two copies of an insert are two places for the columns to drift.

    The uniqueness lives in the indexes, not in a check here: two retries can arrive at
    once and both find nothing when they look.
    """
    try:
        res = supabase.table("inbound_emails").insert(
            {"company_id": company_id, **fields}).execute()
        return (res.data or [None])[0]
    except Exception as e:
        if _is_duplicate(e):
            return None
        raise


def _is_duplicate(err: Exception) -> bool:
    """A unique-index collision, whatever shape the client reports it in.

    Read as text rather than off a code field, because this error arrives as a dict on one
    path and an exception on another, and a duplicate misread as a failure turns a retry
    the provider is required to make into a 500 it will keep making.
    """
    text = str(err).lower()
    return "duplicate key" in text or "23505" in text or "already exists" in text
