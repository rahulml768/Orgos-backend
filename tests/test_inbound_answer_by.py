"""Whether writing back is the answer, or just an email nobody reads.

Triage answers "what is this". The reply step used to read `request` as "write back", and on
a forwarded customer email that holds: somebody wrote to a person and is waiting for that
person to write back.

Reading a mailbox broke it. Of the first nine messages this pipeline admitted from the
inbox, three were requests where writing back is the wrong move - a security alert about
their own repository, and two calendar invitations. Every one a real request. None of them
answerable with a sentence.

The expensive failure is not the email to a robot, which merely bounces around unread. It is
the reply that LOOKS like an answer while the actual ask sits untouched - a note saying
"yes, I'll be there" leaves the invite showing no response, and the founder believes it was
handled.
"""

from __future__ import annotations

import pytest

from app.services.inbox.inbound_reply_service import InboundReplyService
from app.services.inbox.inbound_triage_service import ANSWERS, _answer_by

REFUSE = InboundReplyService._not_for_drafting


def request(**kw):
    return {"kind": "request", "answer_by": "reply", "identity_status": "resolved",
            "original_from": "priya@northwind.co.uk", **kw}


# ── What triage may conclude ────────────────────────────────────────────────────

def test_the_two_answers_are_the_only_ones():
    assert ANSWERS == ("reply", "elsewhere")


def test_a_model_answer_of_reply_is_kept():
    assert _answer_by({"answer_by": "reply"}, "request") == "reply"


def test_an_unrecognised_answer_becomes_elsewhere_not_a_retry():
    """The opposite of how `kind` handles the same problem, on purpose.

    A bad `kind` leaves the row untriaged so a human eventually sees it, because the cost
    there is a delay. The cost of guessing wrong HERE is an email written to a robot, or a
    reply that reads as an answer while the real ask sits untouched. So an answer this code
    does not understand buys a message that stays in the digest and produces no draft."""
    for junk in ("", "  ", "REPLY_TO_THREAD", "maybe", "yes", None):
        assert _answer_by({"answer_by": junk}, "request") == "elsewhere"


def test_a_missing_field_becomes_elsewhere():
    """An older model, a truncated response, a prompt that regressed - none of them may
    result in a draft by default."""
    assert _answer_by({}, "request") == "elsewhere"


def test_only_a_request_is_ever_answerable():
    """fyi and noise settle here without asking - there is nothing to answer either way."""
    for kind in ("fyi", "noise", "", "banana"):
        assert _answer_by({"answer_by": "reply"}, kind) == "elsewhere"


def test_the_answer_is_case_and_space_tolerant():
    assert _answer_by({"answer_by": "  Reply "}, "request") == "reply"


# ── What the drafting step does with it ─────────────────────────────────────────

def test_a_request_answerable_by_reply_is_drafted():
    assert REFUSE(request()) is None


def test_a_request_answered_elsewhere_is_refused():
    """The alert and the invitation. Real requests, no email."""
    why = REFUSE(request(answer_by="elsewhere"))
    assert why and "not an email" in why


def test_a_row_that_predates_the_column_is_refused_rather_than_drafted():
    """Null is "not asked yet", and the queue requires 'reply' rather than excluding
    'elsewhere' - which differ on exactly these rows. Getting it the other way round turns a
    migration's worth of untouched mail into drafts on the first tick after deploy."""
    assert REFUSE(request(answer_by=None)) is not None


def test_the_queue_requires_reply_positively():
    import inspect

    src = inspect.getsource(InboundReplyService.sweep)
    assert '.eq("answer_by", "reply")' in src
    assert "neq" not in src


def test_refusing_is_not_the_same_as_the_message_disappearing():
    """The whole point of keeping this separate from `kind`. An 'elsewhere' message is still
    a request, still surfaced, still in the digest saying what is wanted - the only thing
    that changes is that nobody writes an email about it."""
    row = request(answer_by="elsewhere")
    assert row["kind"] == "request"          # not downgraded to fyi to make it go away
    why = REFUSE(row)
    assert "stays on their list" in why


@pytest.mark.parametrize("field,value", [
    ("kind", "fyi"),
    ("answer_by", "elsewhere"),
    ("identity_status", "ask"),
])
def test_each_refusal_gives_its_own_reason(field, value):
    """A refusal that cannot say why reads as a dropped email when someone goes looking."""
    why = REFUSE(request(**{field: value}))
    assert why and len(why) > 10
