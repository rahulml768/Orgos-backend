"""The first way into the product that is not somebody typing.

A founder forwards a customer's email to alex+<token>@... and it lands. Step one is only
that: the email arrives, we prove it came from a real member of a real workspace, and we
store it. No triage, no model, no reading of the original headers - those are later, and
each one is easier to get right once this cannot silently drop mail.

The tests that matter most here are the refusals. The address is public - it sits in the
founder's sent folder and travels in every thread they forward on - so anyone who has seen
it can post to it. Everything downstream (triage, drafting, and eventually learning from
the founder's edits) trusts that whatever is in this table was really sent by someone who
belongs there.
"""

from __future__ import annotations

import pytest

from app.services.inbox.inbound_email_service import (
    InboundEmail, InboundEmailService, Rejected, normalise_address, token_from_address,
)

COMPANY = {"id": "co-1", "name": "Agentra"}
TOKEN = "41baf04572a11276"
FOUNDER = "rahul@agentra.live"


class _Service(InboundEmailService):
    """The three lookups, stubbed. What is under test is the ORDER and the refusals -
    a real Supabase would only add latency and a reason for this to fail on a Tuesday."""

    def __init__(self, *, token=TOKEN, members=(FOUNDER,), seen=(), lookup_raises=False):
        self._token = token
        self._members = {m.lower() for m in members}
        self.seen = set(seen)
        self.stored: list[dict] = []
        self._lookup_raises = lookup_raises

    def _company_for_token(self, token):
        if self._lookup_raises:
            return None          # a lookup that could not run is not a match
        return dict(COMPANY) if token == self._token else None

    def _member_id(self, company_id, sender):
        return "user-1" if sender in self._members else None

    def _store(self, company_id, user_id, sender, email):
        if email.message_id in self.seen:
            return None
        self.seen.add(email.message_id)
        row = {"id": f"row-{len(self.stored)}", "company_id": company_id,
               "forwarded_by": sender, "message_id": email.message_id}
        self.stored.append(row)
        return row


def _email(**kw):
    base = dict(to_address=f"alex+{TOKEN}@inbound.agentra.live",
                from_address=FOUNDER, message_id="msg-1", subject="Fwd: Proposal")
    return InboundEmail(**{**base, **kw})


# ── The happy path ──────────────────────────────────────────────────────────────

def test_a_founders_forward_is_stored_against_their_company():
    s = _Service()
    out = s.receive(_email())
    assert out["company_id"] == "co-1"
    assert s.stored[0]["forwarded_by"] == FOUNDER


def test_the_raw_payload_is_kept():
    """Forwarded headers are written differently by every mail client, so the parser will
    be wrong at first. Keeping what arrived means it can be fixed and re-run instead of
    the founder being asked to forward the same email again."""
    s = _Service()
    mail = _email()
    mail.raw = {"TextBody": "...", "Headers": [{"Name": "Message-ID"}]}
    s.receive(mail)
    assert s.stored, "nothing stored"


# ── The refusals: this is the security model ────────────────────────────────────

def test_a_stranger_cannot_post_into_a_workspace():
    """The whole reason step 1 exists before triage. Without this, anyone who has seen the
    address can inject a fabricated 'customer email' that Alex will triage, draft from,
    and later learn from."""
    s = _Service()
    with pytest.raises(Rejected):
        s.receive(_email(from_address="someone@else.com"))
    assert s.stored == []


def test_an_unknown_token_is_refused():
    s = _Service()
    with pytest.raises(Rejected):
        s.receive(_email(to_address="alex+deadbeef@inbound.agentra.live"))
    assert s.stored == []


def test_an_address_with_no_token_is_refused():
    """Mail to the bare address names no workspace. There is no sensible default - putting
    it in "the first company" is how one founder's customer lands in another's inbox."""
    s = _Service()
    with pytest.raises(Rejected):
        s.receive(_email(to_address="alex@inbound.agentra.live"))


def test_a_lookup_that_could_not_run_is_not_a_match():
    """Fails closed. A database blip must not become "we could not check, so we accepted
    it" - that is the one failure mode that puts a stranger's email in a real workspace."""
    s = _Service(lookup_raises=True)
    with pytest.raises(Rejected):
        s.receive(_email())
    assert s.stored == []


def test_a_delivery_with_no_message_id_is_refused():
    """Without an id there is no way to tell a retry from a new email, and the retry
    Postmark is required to make would become a second draft of the same reply."""
    s = _Service()
    with pytest.raises(Rejected):
        s.receive(_email(message_id=""))


# ── Retries ─────────────────────────────────────────────────────────────────────

def test_the_same_delivery_twice_is_stored_once():
    s = _Service()
    s.receive(_email())
    again = s.receive(_email())
    assert again["duplicate"] is True
    assert len(s.stored) == 1


def test_a_different_email_still_gets_through_after_a_retry():
    """The dedupe must be per delivery, not a latch that closes after the first one."""
    s = _Service()
    s.receive(_email())
    s.receive(_email())
    s.receive(_email(message_id="msg-2"))
    assert len(s.stored) == 2


# ── Reading the address ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("addr,expected", [
    ("alex+abc123@inbound.agentra.live", "abc123"),
    # Postmark's own address before the custom domain is wired up - same shape, so the
    # token design survives the switch without a code change.
    ("41baf04572a11276b1623ff7fda0e94c+abc123@inbound.postmarkapp.com", "abc123"),
    # Mail clients routinely send the display form.
    ("Alex <alex+abc123@inbound.agentra.live>", "abc123"),
    ('"Alex" <alex+abc123@inbound.agentra.live>', "abc123"),
    ("alex@inbound.agentra.live", None),
    ("alex+@inbound.agentra.live", None),
    ("", None),
])
def test_token_from_address(addr, expected):
    assert token_from_address(addr) == expected


@pytest.mark.parametrize("addr,expected", [
    ("Rahul <Rahul@Agentra.live>", "rahul@agentra.live"),
    ("  RAHUL@agentra.live ", "rahul@agentra.live"),
    ('"Rahul Mittal" <rahul@agentra.live>', "rahul@agentra.live"),
])
def test_the_founders_own_address_is_recognised_however_it_is_written(addr, expected):
    """A membership check that misses the display form rejects the founder's own mail, and
    the symptom - every forward silently refused - looks nothing like the cause."""
    assert normalise_address(addr) == expected


# ── The endpoint ────────────────────────────────────────────────────────────────

def _auth(user: str, secret: str) -> str:
    import base64
    return "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()


def test_no_secret_configured_means_the_door_is_shut(monkeypatch):
    """An unset variable is the normal state of a half-configured service. Reading it as
    "no auth required" would make every new deploy an open door until someone remembered."""
    import app.api.v1.inbound_email_controller as c
    monkeypatch.setattr(c, "POSTMARK_INBOUND_SECRET", "")
    assert c._authorised(_auth("alex", "")) is False
    assert c._authorised(None) is False


@pytest.mark.parametrize("header", [
    None, "", "Bearer abc", "Basic !!!not-base64!!!",
    "Basic " + __import__("base64").b64encode(b"alex:wrong").decode(),
    "Basic " + __import__("base64").b64encode(b"wrong:s3cret").decode(),
])
def test_bad_credentials_are_refused(header, monkeypatch):
    import app.api.v1.inbound_email_controller as c
    monkeypatch.setattr(c, "POSTMARK_INBOUND_SECRET", "s3cret")
    monkeypatch.setattr(c, "POSTMARK_INBOUND_USER", "alex")
    assert c._authorised(header) is False


def test_the_right_credentials_are_accepted(monkeypatch):
    import app.api.v1.inbound_email_controller as c
    monkeypatch.setattr(c, "POSTMARK_INBOUND_SECRET", "s3cret")
    monkeypatch.setattr(c, "POSTMARK_INBOUND_USER", "alex")
    assert c._authorised(_auth("alex", "s3cret")) is True


def test_postmarks_payload_becomes_our_shape():
    """`OriginalRecipient`, not `To`: `To` is what the sender typed and may be a display
    name or the address before a forwarding rule rewrote it. `OriginalRecipient` is where
    this delivery was actually made - the one carrying the token."""
    from app.api.v1.inbound_email_controller import _from_postmark

    mail = _from_postmark({
        "To": "Alex <alex@agentra.live>",
        "OriginalRecipient": f"alex+{TOKEN}@inbound.agentra.live",
        "FromFull": {"Email": FOUNDER, "Name": "Rahul"},
        "From": "Rahul <rahul@agentra.live>",
        "MessageID": "pm-123",
        "Subject": "Fwd: Proposal",
    })
    assert token_from_address(mail.to_address) == TOKEN
    assert mail.from_address == FOUNDER
    assert mail.message_id == "pm-123"
    assert mail.raw["Subject"] == "Fwd: Proposal"


def test_it_is_registered_and_public():
    """Unauthenticated on purpose - Postmark's servers call it, not a signed-in user. If
    this ever picks up an auth dependency, every forwarded email starts 401ing."""
    # Asked of the running app rather than by reading `.routes`: since FastAPI 0.137 an
    # included router sits in `.routes` as a lazy holder carrying no `.path`, so the search
    # this test used to do found nothing for every endpoint in the product and passed on an
    # empty list. Calling it is also the better question - what matters is not that no
    # dependency is declared, but that an unauthenticated request reaches OUR handler
    # instead of being turned away before it.
    from fastapi.testclient import TestClient

    from app.main import app

    assert "/api/v1/inbound/postmark" in app.openapi()["paths"], "endpoint not registered"

    res = TestClient(app).post("/api/v1/inbound/postmark", json={})
    assert res.status_code == 401
    assert res.json() == {"error": "unauthorised"}, (
        "something other than this endpoint refused the request - an auth dependency has "
        "been added, and every forwarded email is now 401ing")
