"""An outcome due by a date is run by Alex - not filed, not handed to one specialist.

Measured on "I have to launch my product next week", twice on the same code: one run saved
the deadline and replied with three questions; the next sent it to the campaign manager,
who built a Meta ads campaign and asked for a budget. The router now carries its own
judgement that a message is such an outcome, and these cover what code does with it. The
judgement itself is a model's, and is checked live.
"""
from datetime import datetime

from app.agents.ceo.turn_steering import dated_outcome_brief
from app.agents.intent_router import IntentRouter, RouteDecision

MESSAGE = "an outcome the company has to reach by a date"


def test_the_flag_is_the_route_whatever_action_came_with_it():
    router = IntentRouter()
    for paired_with in ("delegate", "coordinate", "propose_workflow", "chat"):
        out = router._decision_from(
            {"action": paired_with, "department": "Marketing", "role": "campaign_manager",
             "departments": ["Marketing", "Sales"], "dated_outcome": True,
             "needs_capture": True, "reason": "launch"},
            ["Marketing", "Sales"],
        )
        assert out.action == "chat", paired_with
        assert out.dated_outcome and out.needs_tools
        # Not a fact to file: the capture nudge is what turned it into questions.
        assert not out.needs_capture
        assert out.department is None and out.role is None


def test_without_the_flag_routing_is_unchanged():
    out = IntentRouter()._decision_from(
        {"action": "chat", "needs_capture": True, "dated_outcome": False}, ["Marketing"])
    assert out.action == "chat" and out.needs_capture and not out.dated_outcome


def test_the_second_pass_is_not_asked_to_overturn_it(monkeypatch):
    router = IntentRouter()
    calls = []
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: calls.append(1))
    first = RouteDecision(action="chat", needs_tools=True, dated_outcome=True, source="llm")
    out = router._confirm_chat_verdict(
        first, MESSAGE, [], [], "", has_pending_approval=False, role_homes={})
    assert out is first and calls == []


def test_a_second_pass_that_sees_it_wins_over_a_first_that_did_not(monkeypatch):
    router = IntentRouter()
    second = RouteDecision(action="chat", needs_tools=True, dated_outcome=True, source="llm")
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: second)
    out = router._confirm_chat_verdict(
        RouteDecision(action="chat", needs_capture=True, source="llm"),
        MESSAGE, [], [], "", has_pending_approval=False, role_homes={})
    assert out.dated_outcome and out.needs_tools


def test_no_brief_without_the_flag():
    assert dated_outcome_brief(RouteDecision(action="chat", needs_tools=True), None) is None


def test_the_brief_supplies_the_calendar_instead_of_asking_for_arithmetic():
    brief = dated_outcome_brief(RouteDecision(action="chat", dated_outcome=True), None)
    assert "initiative" in brief and "action=start" in brief
    listed = [line.split() for line in brief.splitlines() if line[:3] in
              ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")]
    assert len(listed) == 21                      # three weeks after today
    for weekday, iso in listed:
        assert datetime.strptime(iso, "%Y-%m-%d").strftime("%A") == weekday
    days = [datetime.strptime(iso, "%Y-%m-%d") for _, iso in listed]
    assert all((b - a).days == 1 for a, b in zip(days, days[1:]))


def test_the_closing_reply_is_shaped_only_for_a_dated_outcome():
    from app.agents.ceo.turn_steering import dated_outcome_reply

    delegated = [{"type": "department_delegated", "department": "Marketing"}]
    assert dated_outcome_reply(RouteDecision(action="chat", needs_tools=True), delegated) is None
    dated = RouteDecision(action="chat", needs_tools=True, dated_outcome=True)
    shape = dated_outcome_reply(dated, delegated)
    assert "THE PLAN" in shape and "ASSUMED" in shape
    # A question the turn has to ask first is asked alone, not buried under a plan.
    assert dated_outcome_reply(dated, [{"type": "needs_clarification"}]) is None
