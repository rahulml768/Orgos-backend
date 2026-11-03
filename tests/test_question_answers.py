"""An answer that goes nowhere.

The founder can answer an open question three ways: typing into the Alex page, telling Alex
in chat, or replying in the Slack thread (or on WhatsApp) where she asked. Those are three
different code paths, and the handling for what an answer MEANS lived on only one of them.

So answering in chat recorded the competitor names; answering the same question on the
page closed it and threw them away. Nothing errored - the list stayed as empty as it was
before they replied. The reply-address answer had the same hole: the founder says which
address to send from, the question closes, and the next customer email asks again.

Same shape as the content critic, which was written, tested, and wired into a path
production never took.
"""

from __future__ import annotations

import pytest

from app.services.question_answers import route_answer


def test_an_answer_with_nothing_in_it_is_not_routed():
    q = {"subject_kind": "inbound_reply_address"}
    assert route_answer("co-1", q, "   ")["routed"] is False


def test_a_kind_nobody_listens_for_is_not_an_error():
    """Most questions are just questions - a meeting outcome, a preference. They are
    answered and that is all, and this must not treat that as a failure."""
    out = route_answer("co-1", {"subject_kind": "meeting"}, "it went well")
    assert out["routed"] is False


@pytest.mark.parametrize("kind,service,method", [
    ("competitors", "app.services.content.competitor_intake.CompetitorIntake", "record_from_answer"),
    ("inbound_reply_address",
     "app.services.inbox.reply_identity_service.ReplyIdentityService", "record_from_answer"),
])
def test_each_kind_reaches_the_thing_that_asked(kind, service, method, monkeypatch):
    seen = {}

    module_path, cls_name = service.rsplit(".", 1)
    import importlib

    cls = getattr(importlib.import_module(module_path), cls_name)
    monkeypatch.setattr(cls, method,
                        lambda self, cid, ans, *a, **k: seen.update(
                            {"company": cid, "answer": ans}) or {"recorded": True})

    out = route_answer("co-1", {"subject_kind": kind}, "agentra69@gmail.com")
    assert out["routed"] is True
    assert seen == {"company": "co-1", "answer": "agentra69@gmail.com"}


def test_a_handler_that_raises_never_breaks_answering(monkeypatch):
    """The question is already closed by the time this runs. A failing handler must not
    turn a recorded answer into an error the founder sees."""
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    def _boom(self, *a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(ReplyIdentityService, "record_from_answer", _boom)
    out = route_answer("co-1", {"subject_kind": "inbound_reply_address"}, "info@x.com")
    assert out["routed"] is False


# ── An answer that does not answer it ───────────────────────────────────────────

class _FakeQuestions:
    def __init__(self):
        self.reopened: list[tuple] = []

    def reopen(self, question_id, company_id, question=None):
        self.reopened.append((question_id, company_id, question))
        return {"id": question_id}


@pytest.fixture
def questions(monkeypatch):
    import app.repositories.open_question_repository as mod

    fake = _FakeQuestions()
    monkeypatch.setattr(mod, "OpenQuestionRepository", lambda: fake)
    return fake


@pytest.mark.parametrize("answer", ["haan", "yes", "yep that's right", "the first one"])
def test_yes_is_not_an_address_and_the_question_comes_back(answer, questions, monkeypatch):
    """The one the founder actually hits. "Which address should I reply from?" - "haan".

    Closing happens before the handler runs, deliberately, so a slow handler cannot lose
    the fact that they replied. That means a useless answer still closes the question - and
    a closed address question can NEVER be asked again, because uq_open_questions_subject
    has no "still open" predicate and the answered row holds the key forever. Silent, and
    permanent: every later customer email to that mailbox waits on nobody.
    """
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    monkeypatch.setattr(ReplyIdentityService, "_remember",
                        lambda self, *a, **k: pytest.fail("nothing may be recorded"))

    q = {"id": "q-1", "subject_kind": "inbound_reply_address",
         "subject_label": "agentra69@gmail.com"}
    out = route_answer("co-1", q, answer)

    assert out["routed"] is False
    assert len(questions.reopened) == 1, "the question has to come back"
    assert questions.reopened[0][:2] == ("q-1", "co-1")


def test_the_re_ask_says_what_was_missing(questions, monkeypatch):
    """Re-asking the identical sentence that just produced "haan" produces "haan" again -
    and now it reads as not having been listened to."""
    from app.services.inbox import reply_identity_service as rid

    monkeypatch.setattr(rid.ReplyIdentityService, "_remember", lambda self, *a, **k: True)
    route_answer("co-1", {"id": "q-1", "subject_kind": "inbound_reply_address"}, "haan")

    wording = questions.reopened[0][2]
    assert wording == rid.REASK
    assert "@" in wording, "it has to show the shape of what is being asked for"


def test_an_answer_that_names_an_address_is_not_re_asked(questions, monkeypatch):
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    monkeypatch.setattr(ReplyIdentityService, "_remember", lambda self, *a, **k: True)
    monkeypatch.setattr(ReplyIdentityService, "_reresolve_waiting", lambda self, cid: 2)

    out = route_answer("co-1", {"id": "q-1", "subject_kind": "inbound_reply_address"},
                       "haan, agentra69@gmail.com se bhejo")
    assert out["routed"] is True
    assert questions.reopened == []


def test_naming_no_competitors_is_a_real_answer_and_is_not_re_asked(questions):
    """The distinction the whole opt-in exists for. "We don't really have any" answers the
    competitor question completely; asking it again would be nagging."""
    out = route_answer("co-1", {"id": "q-1", "subject_kind": "competitors"},
                       "not sure, we don't really have any")
    assert out["routed"] is False
    assert questions.reopened == [], "a valid 'none' must not be asked again"


def test_a_question_with_no_id_is_not_re_asked(questions, monkeypatch):
    """Tests and older callers pass a bare {"subject_kind": ...}. Nothing to reopen, and
    guessing an id would clear somebody else's question."""
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    monkeypatch.setattr(ReplyIdentityService, "_remember", lambda self, *a, **k: True)
    route_answer("co-1", {"subject_kind": "inbound_reply_address"}, "haan")
    assert questions.reopened == []


# ── Both ways of answering must use it ──────────────────────────────────────────

def test_the_alex_page_routes_the_answer():
    """The path the founder actually used. It recorded the answer, ran a capture pass for
    commitments, and never told anything that the answer was FOR something."""
    src = open("app/api/v1/alex_controller.py", encoding="utf-8").read()
    assert "route_answer" in src


def test_answering_in_chat_routes_the_answer():
    import inspect

    from app.agents.ceo.agent import CeoAgent

    assert "route_answer" in inspect.getsource(CeoAgent._resolve_open_question)


def test_answering_in_slack_or_on_a_phone_routes_the_answer():
    """The third way, and the one that was missed - which matters most, because Slack is
    where the approval nudge already goes, so it is where a founder is most likely to
    answer. It closed the question and dropped the answer.

    Silent AND permanent: `uq_open_questions_subject` carries no "still open" predicate, so
    an answered row holds its key forever. The address is never recorded and never asked
    for again, and every later customer email to that mailbox waits on a question nobody
    will ever be asked.
    """
    import inspect

    from app.messaging.gateway import MessagingGateway

    assert "route_answer" in inspect.getsource(MessagingGateway._close_question)


def test_every_way_of_closing_a_question_routes_it():
    """The enumeration, so a fourth route cannot be added without this failing. Each of the
    three that exist was written months apart by someone who did not know about the others,
    and the routing was added to whichever one they were looking at."""
    import re
    from pathlib import Path

    closes = re.compile(r"OpenQuestionRepository\(\)\.answer\(")
    for path in Path("app").rglob("*.py"):
        src = path.read_text(encoding="utf-8")
        if closes.search(src):
            assert "route_answer" in src, (
                f"{path} closes an open question without routing the answer - it will be "
                f"recorded as answered and the answer itself thrown away")


def test_the_dispatch_exists_in_exactly_one_place():
    """Two copies drift, and the one that drifts is the one nobody is watching."""
    import re
    from pathlib import Path

    call = re.compile(r"\.record_from_answer\(")
    callers = [str(p) for p in Path("app").rglob("*.py")
               if p.name != "question_answers.py"
               and call.search(p.read_text(encoding="utf-8"))]
    assert callers == [], f"record_from_answer called outside the router: {callers}"
