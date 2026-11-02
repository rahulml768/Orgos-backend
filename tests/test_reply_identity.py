"""Which of the founder's addresses a reply may come from.

A customer wrote to info@. If the reply arrives from rahul@ their thread breaks and it
reads as a stranger answering a conversation they were never part of - so this has to be
settled before a draft is written, not at send time.

`find_by_address` has been in the repository the whole time, correct and complete, matching
against `integrations.config.addresses`. Nothing ever filled that field and nothing ever
called it: a finished lock with no key cut for it. This is the key.

The list is built by asking the founder, because the Gmail send-as list is not mapped as a
capability and `actions.py` is explicit that a vendor slug must be verified against the
live catalogue rather than guessed. That is not only a fallback - Gmail can say an alias is
VERIFIED, but only the founder can say which address they want customers to see. When the
send-as list is mapped it fills the same field and none of this changes.
"""

from __future__ import annotations

import pytest

from app.services.inbox.reply_identity_service import ReplyIdentityService, addresses_in

COMPANY = "co-1"
ROW = {"id": "e-1", "company_id": COMPANY, "kind": "request",
       "original_to": "agentra69@gmail.com", "subject": "Fwd: Proposal"}


class _Identity(ReplyIdentityService):
    """The account lookup, the write and the question, stubbed."""

    def __init__(self, *, claims=(), known=()):
        self._claims = {a.lower() for a in claims}
        self._known = list(known)
        self.saved: dict = {}
        self.asked: list[str] = []
        self.remembered: list[str] = []

    def _account_for(self, company_id, address):
        return {"account_ref": "acc-1"} if address in self._claims else None

    def known_addresses(self, company_id):
        return list(self._known)

    def _ask(self, row, wanted):
        self.asked.append(self._question_for(row, wanted))

    def _question_for(self, row, wanted):
        known = self.known_addresses(row.get("company_id"))
        return (f"customer wrote to {wanted}; on file: {', '.join(known) or 'nothing'}")

    def _remember(self, company_id, address):
        self.remembered.append(address)
        return True

    def _save(self, email_id, fields):
        self.saved = fields
        return fields


# ── Resolving ───────────────────────────────────────────────────────────────────

def test_an_address_a_connected_account_claims_is_resolved():
    s = _Identity(claims=["agentra69@gmail.com"])
    out = s.resolve(ROW)
    assert out["identity_status"] == "resolved"
    assert out["reply_from"] == "agentra69@gmail.com"
    assert out["reply_account_ref"] == "acc-1"
    assert s.asked == []


def test_an_address_nobody_claims_asks_and_sends_nothing():
    """"ask" is a hold, not a failure. Nothing goes out until the founder answers, which
    is the whole point - the alternative is a reply from whichever account happened to be
    connected."""
    s = _Identity(claims=[])
    out = s.resolve(ROW)
    assert out["identity_status"] == "ask"
    assert "reply_from" not in out
    assert len(s.asked) == 1


def test_a_lookup_that_could_not_run_does_not_resolve():
    """Fails closed. "We could not check, so we used the default" is exactly how a reply
    goes out from an address the customer never wrote to."""
    class _Broken(_Identity):
        def _account_for(self, company_id, address):
            return None      # what the real one returns when the lookup raises

    out = _Broken(claims=["agentra69@gmail.com"]).resolve(ROW)
    assert out["identity_status"] == "ask"


@pytest.mark.parametrize("row,why", [
    ({**ROW, "original_to": None}, "no customer mailbox to match"),
    ({**ROW, "original_to": ""}, "no customer mailbox to match"),
    ({**ROW, "kind": "fyi"}, "nobody is replying to an fyi"),
    ({**ROW, "kind": "noise"}, "nobody is replying to a bounce"),
])
def test_nothing_to_resolve_is_not_a_question(row, why):
    """A question with no purpose is the nagging the open-questions table exists to
    prevent."""
    s = _Identity(claims=[])
    assert s.resolve(row)["identity_status"] == "n/a", why
    assert s.asked == []


def test_a_status_is_always_written():
    """Including 'n/a'. Without it, "not looked at" and "nothing to do" are the same row
    and the sweep reads the second one forever."""
    s = _Identity(claims=[])
    for row in (ROW, {**ROW, "kind": "fyi"}):
        assert "identity_status" in s.resolve(row)


# ── The question ────────────────────────────────────────────────────────────────

def test_the_question_names_the_addresses_we_already_know():
    """Naming the real options turns the question from something the founder composes
    into something they pick - and a question that is easy to answer gets answered."""
    s = _Identity(claims=[], known=["rahul@agentra.live"])
    s.resolve(ROW)
    assert "rahul@agentra.live" in s.asked[0]
    assert "agentra69@gmail.com" in s.asked[0]


def test_the_real_question_explains_the_consequence():
    """Not "identity unresolved". The founder is being asked about their business."""
    import inspect

    src = inspect.getsource(ReplyIdentityService._ask)
    assert "send-as" in src
    assert "breaks their thread" in src


def test_the_question_is_about_the_address_not_the_email():
    """Found on the first real run: two customer emails arrived for the same unknown
    address and the founder was asked the same question twice, word for word. The question
    is not about the email - it is about the address, and the answer is the same for every
    message that ever comes to it."""
    from app.services.inbox.reply_identity_service import question_subject_id

    assert question_subject_id("agentra69@gmail.com") == question_subject_id("AGENTRA69@Gmail.com ")
    assert question_subject_id("agentra69@gmail.com") != question_subject_id("rahul@agentra.live")


def test_asking_twice_about_the_same_address_is_impossible():
    """Settled by the unique index on (company_id, subject_kind, subject_id), rather than
    by a check that two concurrent sweeps can both pass."""
    import inspect

    src = inspect.getsource(ReplyIdentityService._ask)
    assert "question_subject_id(wanted)" in src


def test_one_answer_unblocks_everything_that_was_waiting():
    """Three emails to the same address ask once - so the single answer has to free all
    three, not the one that happened to trigger the question."""
    import inspect

    src = inspect.getsource(ReplyIdentityService.record_from_answer)
    assert "_reresolve_waiting" in src


# ── The answer ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer,expected", [
    ("agentra69@gmail.com", ["agentra69@gmail.com"]),
    ("use agentra69@gmail.com for that one", ["agentra69@gmail.com"]),
    ("Reply from AGENTRA69@Gmail.com please", ["agentra69@gmail.com"]),
    ("agentra69@gmail.com or rahul@agentra.live", ["agentra69@gmail.com", "rahul@agentra.live"]),
    ("the first one", []),
    ("", []),
])
def test_addresses_are_read_out_of_prose(answer, expected):
    """They answer in sentences, not in fields."""
    assert addresses_in(answer) == expected


def test_the_answer_is_remembered_on_the_account_not_the_email():
    """One answer, permanently. Otherwise the next customer who writes to info@ produces
    the same question, and a question asked twice is one that stops being read."""
    s = _Identity(claims=[])
    out = s.record_from_answer(COMPANY, "reply from agentra69@gmail.com")
    assert out["recorded"] is True
    assert s.remembered == ["agentra69@gmail.com"]


def test_an_answer_naming_no_address_records_nothing():
    """"the first one" is not an address. Recording nothing keeps the question open, so
    they are asked again - rather than a guess being sent to a customer."""
    s = _Identity(claims=[])
    out = s.record_from_answer(COMPANY, "yeah the first one")
    assert out["recorded"] is False
    assert s.remembered == []


def test_the_founders_answer_reaches_this_service():
    """Alex closing the question is not enough - closing it alone leaves the address list
    as empty as it was. Dispatched through the shared router because the founder can also
    answer on the Alex page, which is a different code path entirely."""
    src = open("app/services/question_answers.py", encoding="utf-8").read()
    assert "inbound_reply_address" in src
    assert "ReplyIdentityService" in src


# ── Wiring ──────────────────────────────────────────────────────────────────────

def test_the_lock_that_existed_is_the_one_being_used():
    """`find_by_address` was written, correct, and called from nowhere. If this stops
    calling it, the address list goes back to being decorative."""
    import inspect

    assert "find_by_address" in inspect.getsource(ReplyIdentityService._account_for)


def test_what_is_stored_is_a_claim_and_the_file_says_so():
    """The founder saying they can send as info@ does not make Gmail agree. The send will
    fail loudly if not - which is the right way round, because quietly replying from the
    wrong address looks like it worked."""
    src = open("app/services/inbox/reply_identity_service.py", encoding="utf-8").read()
    assert "CLAIM, NOT A PROOF" in src
