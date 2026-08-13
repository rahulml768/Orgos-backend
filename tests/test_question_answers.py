"""An answer that goes nowhere.

The founder can answer an open question two ways: typing into the Alex page, or telling
Alex in chat. Those are different code paths, and the handling for what an answer MEANS
lived on only one of them.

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
    ("competitors", "app.services.competitor_intake.CompetitorIntake", "record_from_answer"),
    ("inbound_reply_address",
     "app.services.reply_identity_service.ReplyIdentityService", "record_from_answer"),
])
def test_each_kind_reaches_the_thing_that_asked(kind, service, method, monkeypatch):
    seen = {}

    module_path, cls_name = service.rsplit(".", 1)
    import importlib

    cls = getattr(importlib.import_module(module_path), cls_name)
    monkeypatch.setattr(cls, method,
                        lambda self, cid, ans, *a, **k: seen.update(
                            {"company": cid, "answer": ans}) or {"recorded": True})

    out = route_answer("co-1", {"subject_kind": kind}, "info@zavorik.com")
    assert out["routed"] is True
    assert seen == {"company": "co-1", "answer": "info@zavorik.com"}


def test_a_handler_that_raises_never_breaks_answering(monkeypatch):
    """The question is already closed by the time this runs. A failing handler must not
    turn a recorded answer into an error the founder sees."""
    from app.services.reply_identity_service import ReplyIdentityService

    def _boom(self, *a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(ReplyIdentityService, "record_from_answer", _boom)
    out = route_answer("co-1", {"subject_kind": "inbound_reply_address"}, "info@x.com")
    assert out["routed"] is False


# ── Both ways of answering must use it ──────────────────────────────────────────

def test_the_alex_page_routes_the_answer():
    """The path the founder actually used. It recorded the answer, ran a capture pass for
    commitments, and never told anything that the answer was FOR something."""
    src = open("app/api/v1/alex_controller.py", encoding="utf-8").read()
    assert "route_answer" in src


def test_answering_in_chat_routes_the_answer():
    import inspect

    from app.agents.ceo_agent import CeoAgent

    assert "route_answer" in inspect.getsource(CeoAgent._resolve_open_question)


def test_the_dispatch_exists_in_exactly_one_place():
    """Two copies drift, and the one that drifts is the one nobody is watching."""
    import re
    from pathlib import Path

    call = re.compile(r"\.record_from_answer\(")
    callers = [str(p) for p in Path("app").rglob("*.py")
               if p.name != "question_answers.py"
               and call.search(p.read_text(encoding="utf-8"))]
    assert callers == [], f"record_from_answer called outside the router: {callers}"
