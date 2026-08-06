"""WhatsApp - Alex where the founder actually is.

The gateway is already platform-neutral, so almost nothing here is about Alex. It is about
the two things an adapter owns: proving a request really came from Meta, and translating
their shapes into ours. Both are security boundaries - the webhook is a public URL, and
whatever comes out of it gets to read a company's books through Alex.

The identity model is the part worth reading twice. Slack has a workspace that maps to a
company; WhatsApp has our one business number, shared by every company on the deployment.
So the PERSON is the identity, and an unknown number is a stranger who gets nothing.
"""

import hashlib
import hmac
import json

import pytest

from app.messaging.adapters import whatsapp as wa
from app.messaging.adapters.whatsapp import WhatsAppAdapter, normalise_phone
from app.messaging.adapters.whatsapp_format import split_for_whatsapp, to_whatsapp
from app.messaging.events import MessageKind, Platform
from app.messaging.gateway import MessagingGateway

SECRET = "app-secret"
SENDER = "919876543210"


@pytest.fixture(autouse=True)
def _config(monkeypatch):
    monkeypatch.setattr(wa, "WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setattr(wa, "WHATSAPP_VERIFY_TOKEN", "verify-me")
    monkeypatch.setattr(wa, "WHATSAPP_ACCESS_TOKEN", "token")
    monkeypatch.setattr(wa, "WHATSAPP_PHONE_NUMBER_ID", "PN1")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Nothing in these tests may reach Meta. Captures what would have been sent."""
    calls = []
    monkeypatch.setattr(wa, "_call", lambda path, body, timeout=15:
                        calls.append((path, body)) or {"messages": [{"id": "wamid.SENT"}]})
    return calls


def _payload(**over):
    message = {"from": SENDER, "id": "wamid.IN", "type": "text",
               "text": {"body": "went well, pricing by Friday"}}
    message.update(over.pop("message", {}))
    value = {"metadata": {"phone_number_id": "PN1"},
             "contacts": [{"wa_id": SENDER, "profile": {"name": "Rahul"}}],
             "messages": [message]}
    value.update(over.pop("value", {}))
    body = {"object": "whatsapp_business_account",
            "entry": [{"changes": [{"value": value}]}]}
    body.update(over)
    return body


def _signed(payload) -> tuple[dict, bytes]:
    raw = json.dumps(payload).encode()
    sig = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return {"x-hub-signature-256": f"sha256={sig}"}, raw


# ── Security ──────────────────────────────────────────────────────────────────

def test_a_correctly_signed_request_is_accepted():
    headers, raw = _signed(_payload())
    assert WhatsAppAdapter().verify(headers, raw) is True


def test_a_tampered_body_is_rejected():
    """Meta signs the exact bytes. One changed character and the message is not theirs."""
    headers, raw = _signed(_payload())
    assert WhatsAppAdapter().verify(headers, raw + b" ") is False


def test_an_unsigned_request_is_rejected():
    _, raw = _signed(_payload())
    assert WhatsAppAdapter().verify({}, raw) is False
    assert WhatsAppAdapter().verify({"x-hub-signature-256": "sha256=deadbeef"}, raw) is False


def test_everything_is_rejected_when_no_secret_is_configured(monkeypatch):
    """A public endpoint with verification switched off is an open door. Failing closed
    means an unconfigured deployment is silent, not exploitable."""
    monkeypatch.setattr(wa, "WHATSAPP_APP_SECRET", "")
    headers, raw = _signed(_payload())
    assert WhatsAppAdapter().verify(headers, raw) is False


def test_the_handshake_only_answers_our_own_token():
    """Anyone can GET a public URL. Echoing any challenge would let a stranger point their
    Meta app at our webhook."""
    ok = WhatsAppAdapter.challenge({"hub.mode": "subscribe",
                                    "hub.verify_token": "verify-me",
                                    "hub.challenge": "12345"})
    assert ok == "12345"
    assert WhatsAppAdapter.challenge({"hub.mode": "subscribe",
                                      "hub.verify_token": "guess",
                                      "hub.challenge": "12345"}) is None
    assert WhatsAppAdapter.challenge({"hub.mode": "unsubscribe",
                                      "hub.verify_token": "verify-me"}) is None


# ── Translation ───────────────────────────────────────────────────────────────

def test_a_text_message_becomes_a_direct_message():
    headers, raw = _signed(_payload())
    msg = WhatsAppAdapter().parse(headers, raw)

    assert msg is not None
    assert msg.platform is Platform.WHATSAPP
    assert msg.kind is MessageKind.DIRECT      # there is no room to be mentioned in
    assert msg.user_id == SENDER
    assert msg.user_name == "Rahul"
    assert msg.text == "went well, pricing by Friday"
    assert msg.thread_reply is False


def test_a_reply_carries_what_it_replied_to():
    """`context.id` is WhatsApp's thread_ts - the entire reason answering a question works
    here. Long-press Alex's nudge, reply, and we know which question was answered."""
    headers, raw = _signed(_payload(message={"context": {"id": "wamid.QUESTION"}}))
    msg = WhatsAppAdapter().parse(headers, raw)

    assert msg.thread_reply is True
    assert msg.thread_id == "wamid.QUESTION"


def test_a_delivery_receipt_is_not_a_person_talking():
    """Statuses arrive on the same webhook as messages. Treating 'your message was read'
    as someone speaking is an instant infinite loop."""
    payload = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "PN1"},
        "statuses": [{"id": "wamid.X", "status": "read"}]}}]}]}
    headers, raw = _signed(payload)
    assert WhatsAppAdapter().parse(headers, raw) is None


def test_a_voice_note_gets_an_honest_answer(_no_network):
    """We cannot read it yet. Silence looks broken; saying what we can do costs one
    message."""
    headers, raw = _signed(_payload(message={"type": "audio", "audio": {"id": "a1"}}))
    assert WhatsAppAdapter().parse(headers, raw) is None

    sent = [body for path, body in _no_network if body.get("type") == "text"]
    assert len(sent) == 1
    assert "only read text" in sent[0]["text"]["body"]


def test_a_payload_from_something_that_is_not_whatsapp_is_ignored():
    headers, raw = _signed(_payload(object="instagram"))
    assert WhatsAppAdapter().parse(headers, raw) is None


# ── Identity: whose company is this? ─────────────────────────────────────────

class FakeCompanies:
    def __init__(self, companies):
        self.companies = companies

    def get_by_owner(self, owner_id):
        return self.companies

    def get_by_id(self, company_id):
        return next((c for c in self.companies if c["id"] == company_id), None)


def _resolve(question=None, sender=None, text="hi"):
    """What the gateway decides for a WhatsApp message: (company, what to say if none)."""
    from app.messaging.events import InboundMessage
    msg = InboundMessage(platform=Platform.WHATSAPP, workspace_id="PN1",
                         user_id=sender or SENDER, text=text, channel_id=sender or SENDER,
                         kind=MessageKind.DIRECT)
    return MessagingGateway()._company_for_whatsapp(msg, question)


def _profiles(monkeypatch, rows, companies=(("c1", "OurCo"),), *, exact_hits=None):
    """Stand in for users_profile. `exact_hits` is what the fast indexed `.in_()` lookup
    finds; `rows` is everything, for the normalising fallback scan."""
    class _Table:
        def __init__(self):
            self.data = rows

        def select(self, *_a):
            return self

        def in_(self, _col, _values):
            self.data = exact_hits or []
            return self

        def is_(self, *_a):
            return self

        def execute(self):
            from types import SimpleNamespace
            return SimpleNamespace(data=self.data)

    class _Supabase:
        def table(self, _name):
            t = _Table()
            t.not_ = t          # the real client spells it `.not_.is_(...)`
            return t

    monkeypatch.setattr("app.db.client.supabase", _Supabase())
    monkeypatch.setattr(
        "app.repositories.company_repository.CompanyRepository",
        lambda: FakeCompanies([{"id": cid, "name": name} for cid, name in companies]))


def _session(monkeypatch, active_company_id, last_active=None):
    """The two stored answers to 'which workspace': what's open now, and where they last
    actually worked. Returns the writes each receives, so a switch can be checked."""
    written = {"session": [], "last_active": []}

    class _Sessions:
        def get_active_session(self, user_id):
            return {"active_company_id": active_company_id} if active_company_id else None

        def set_active_workspace(self, user_id, company_id):
            written["session"].append((user_id, company_id))
            return {}

    class _Users:
        def get_last_active_company(self, user_id):
            return last_active

        def set_last_active_company(self, user_id, company_id):
            written["last_active"].append((user_id, company_id))
            return True

    monkeypatch.setattr("app.repositories.user_repository.UserSessionRepository",
                        lambda: _Sessions())
    monkeypatch.setattr("app.repositories.user_repository.UserRepository",
                        lambda: _Users())
    return written


def test_a_number_stored_exactly_is_found_by_the_indexed_lookup(monkeypatch):
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": f"+{SENDER}"}])
    company, _ = _resolve()
    assert company["id"] == "c1"


def test_a_number_stored_with_spaces_is_still_found(monkeypatch):
    """The fallback that makes this reachable at all: a founder typed their number the way
    people write numbers, and equality would never match it."""
    _profiles(monkeypatch, [{"id": "u1", "phone_number": "+91 98765 43210"}], exact_hits=[])
    company, _ = _resolve()
    assert company["id"] == "c1"


def test_a_number_nobody_claims_gets_no_company(monkeypatch):
    """An unknown number is a stranger, and whatever comes back here can read a company's
    tasks, goals and pipeline through Alex."""
    _profiles(monkeypatch, [{"id": "u1", "phone_number": "+1 555 0000"}], exact_hits=[])
    company, problem = _resolve()
    assert company is None
    # Told what to do, but nothing about who exists here.
    assert "don't recognise this number" in problem
    assert "OurCo" not in problem


def test_two_people_sharing_a_number_is_refused(monkeypatch):
    """Whoever comes back here reads a company's books. Two candidates is not a tie to
    break, it is a reason to say nothing useful."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER},
                                           {"id": "u2", "phone_number": SENDER}])
    company, problem = _resolve()
    assert company is None
    assert "OurCo" not in problem


# ── The multi-company founder ────────────────────────────────────────────────

def test_several_companies_resolve_to_the_one_open_in_the_app(monkeypatch):
    """The case that would otherwise lock a founder out of WhatsApp entirely. Same row
    the web session reads, so there is only ever one answer to 'which company am I in'."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, "c2")

    company, _ = _resolve()
    assert company["id"] == "c2"


def test_a_stale_active_workspace_is_not_a_way_back_in(monkeypatch):
    """A session pointing at a company they have since left must not still open it."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, "c-gone")

    company, problem = _resolve()
    assert company is None
    assert "2 workspaces" in problem


def test_no_session_falls_back_to_where_they_last_worked(monkeypatch):
    """The case that matters most: they haven't opened the app in days, which is normal,
    and being told to go open it is the exact friction WhatsApp exists to remove."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, None, last_active="c2")

    company, _ = _resolve()
    assert company["id"] == "c2"


def test_a_live_session_outranks_where_they_last_worked(monkeypatch):
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, "c1", last_active="c2")

    company, _ = _resolve()
    assert company["id"] == "c1"


def test_a_stale_last_active_is_also_re_checked(monkeypatch):
    """Same rule as the session: a stored pointer is not a membership."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, None, last_active="c-gone")

    company, problem = _resolve()
    assert company is None
    assert "2 workspaces" in problem


def test_working_somewhere_is_remembered_for_next_time(monkeypatch):
    """This is what keeps the fallback above populated - every resolved message records
    where they were, so tomorrow's message resolves without a session."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    written = _session(monkeypatch, "c1")

    _resolve()
    assert written["last_active"] == [("u1", "c1")]


def test_nothing_at_all_asks_and_makes_the_answer_one_word(monkeypatch):
    """A brand-new multi-workspace account. Silence here is a founder who thinks the
    product is broken and cannot find out why; they own these, so naming them leaks
    nothing."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, None)

    company, problem = _resolve()
    assert company is None
    assert "OurCo" in problem and "OtherCo" in problem
    assert "Reply with the name" in problem


# ── Switching, from the phone ────────────────────────────────────────────────

def test_saying_a_workspace_name_switches_to_it(monkeypatch):
    """The whole point: no app, no command, one word."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "Zavorik"), ("c2", "Canvas")))
    written = _session(monkeypatch, "c1")

    company, reply = _resolve(text="Canvas")
    assert company is None                       # this message was the switch itself
    assert "Switched to Canvas" in reply
    assert "you were in Zavorik" in reply
    assert "Say Zavorik to go back" in reply     # undoing it is also one word


def test_a_switch_moves_the_session_too(monkeypatch):
    """The chain puts the app session ABOVE last-active, so a switch that only wrote the
    durable field would be overruled by the stale session on the very next message."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "Zavorik"), ("c2", "Canvas")))
    written = _session(monkeypatch, "c1")

    _resolve(text="Canvas")
    assert written["session"] == [("u1", "c2")]
    assert written["last_active"] == [("u1", "c2")]


def test_switching_is_case_and_punctuation_insensitive(monkeypatch):
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "Zavorik"), ("c2", "Canvas")))
    _session(monkeypatch, "c1")

    for said in ("canvas", "CANVAS", " Canvas ", "Canvas."):
        _, reply = _resolve(text=said)
        assert "Switched to Canvas" in reply, said


def test_a_question_that_merely_mentions_a_workspace_is_not_a_switch(monkeypatch):
    """The reason this is an exact whole-message match and nothing looser. Guessing that
    a sentence mentioning a company means switching to it answers the wrong workspace's
    data - and 'revenue of Canvas' is a question, not a request to move."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "Zavorik"), ("c2", "Canvas")))
    _session(monkeypatch, "c1")

    for said in ("Canvas ka revenue kya hai", "revenue of Canvas", "switch to Canvas?"):
        company, _ = _resolve(text=said)
        assert company is not None and company["id"] == "c1", said


def test_switching_works_even_when_nothing_else_resolves(monkeypatch):
    """A founder with no session and no history is not stuck - the one word is enough on
    its own, which is what makes the 'which one?' answer actionable."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "Zavorik"), ("c2", "Canvas")))
    written = _session(monkeypatch, None)

    company, reply = _resolve(text="Canvas")
    assert company is None
    assert "You're in Canvas" in reply
    assert written["session"] == [("u1", "c2")]


def test_answering_a_question_needs_no_guess_at_all(monkeypatch):
    """The path the meeting follow-up actually runs on: the question itself names the
    company, so a founder with five workspaces can still just reply."""
    _profiles(monkeypatch, [], exact_hits=[{"id": "u1", "phone_number": SENDER}],
              companies=(("c1", "OurCo"), ("c2", "OtherCo")))
    _session(monkeypatch, None)          # no session, and it does not matter

    company, _ = _resolve(question={"id": "q1", "company_id": "c2"})
    assert company["id"] == "c2"


def test_the_same_number_written_differently_is_the_same_person():
    for written in ("+91 98765-43210", "91 9876543210", "+919876543210"):
        assert normalise_phone(written) == SENDER


# ── Formatting for a phone ────────────────────────────────────────────────────

def test_markdown_becomes_whatsapp_formatting():
    out = to_whatsapp("## Status\n**Revenue** is up\n- one\n- two")
    assert "*Status*" in out          # no headings exist; emphasis is the nearest thing
    assert "*Revenue*" in out         # bold is ONE asterisk here, not two
    assert "**" not in out
    assert "• one" in out             # `*` as a bullet would read as unclosed bold


def test_a_link_keeps_its_address():
    """WhatsApp has no link markup at all - the URL has to survive as itself or it is
    simply gone."""
    assert to_whatsapp("see [our pricing](https://x.com/p)") == "see our pricing: https://x.com/p"


def test_code_blocks_are_left_alone():
    assert "**keep**" in to_whatsapp("```\n**keep**\n```")


def test_a_long_answer_is_split_not_truncated(_no_network):
    """WhatsApp rejects a body over 4096 characters outright. Dropping the tail would lose
    the answer silently."""
    chunks = split_for_whatsapp("a" * 9000)
    assert len(chunks) > 1
    assert all(len(c) <= 3900 for c in chunks)
    assert "".join(chunks) == "a" * 9000


def test_splitting_prefers_a_paragraph_break():
    para = "x" * 3000 + "\n\n" + "y" * 2000
    chunks = split_for_whatsapp(para)
    assert chunks[0] == "x" * 3000
    assert chunks[1] == "y" * 2000


def test_only_the_first_chunk_quotes_their_message(_no_network):
    """Quoting from every piece of a long answer turns one reply into a wall of repeated
    quotes."""
    wa.send_text(SENDER, "b" * 9000, reply_to="wamid.IN")
    bodies = [body for path, body in _no_network]
    assert len(bodies) > 1
    assert bodies[0]["context"] == {"message_id": "wamid.IN"}
    assert all("context" not in b for b in bodies[1:])
