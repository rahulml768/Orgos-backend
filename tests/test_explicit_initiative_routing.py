"""An explicit saved launch request must reach Alex's tools before team execution."""
from pathlib import Path
from unittest.mock import Mock

import pytest

import app.agents.intent_router as ir
from app.agents.ceo.turn_steering import dated_outcome_brief, opening_move
from app.agents.intent_router import IntentRouter, RouteDecision


# The actual long prompt from storage/launch-live-tests/cerebras-prompt.txt, retained
# as a tracked fixture so this live failure remains reproducible in a clean checkout.
LAUNCH_PROMPT = (Path(__file__).parent / "fixtures" / "cerebras_launch_prompt.txt").read_text(encoding="utf-8")
DEPARTMENTS = [{"name": "Marketing"}, {"name": "Sales"}]


def test_live_long_saved_plan_request_cannot_be_stolen_by_coordinator_or_cached_route(monkeypatch):
    router = IntentRouter()
    coordinate = RouteDecision(action="coordinate", departments=["Marketing", "Sales"], source="llm")
    classifier = Mock(return_value=coordinate)
    cache = Mock(return_value=coordinate)
    monkeypatch.setattr(router, "_route_llm", classifier)
    monkeypatch.setattr(ir, "_route_cache_get", cache)
    for _ in range(2):
        route = router.route(LAUNCH_PROMPT, departments=DEPARTMENTS, company_id="company")
        assert route.action == "chat" and route.needs_tools and route.dated_outcome
        assert route.task == LAUNCH_PROMPT.strip() and not route.needs_capture
        assert opening_move(route, LAUNCH_PROMPT) is None
        assert "initiative, action=start" in dated_outcome_brief(route, None, teams=["Marketing", "Sales"])
    classifier.assert_not_called()
    cache.assert_not_called()


@pytest.mark.parametrize("message, dated", [
    ('Alex, fresh initiative "Launch rehearsal" save karo. Both steps due 2026-10-10.', True),
    ("Please create a new initiative for next week's launch, with Marketing and Sales steps.", True),
    ("Create a dated mission for our launch by Friday.", True),
    ("Can you save a new initiative for launch?", False),
    ("Start a new initiative for Marketing and Sales.", False),
    ("initiative banao, target 2026-10-16", True),
])
def test_direct_saved_plan_commands_preserve_tools_without_inventing_deadlines(monkeypatch, message, dated):
    router = IntentRouter()
    classifier = Mock(side_effect=AssertionError("Explicit tool operation should not need model routing"))
    monkeypatch.setattr(router, "_route_llm", classifier)
    route = router.route(message, departments=DEPARTMENTS)
    assert route.action == "chat" and route.needs_tools and route.dated_outcome is dated
    assert opening_move(route, message) is None
    classifier.assert_not_called()


@pytest.mark.parametrize("message", [
    "What is the status of our saved initiative?",
    "Update the initiative: move Sales to Monday.",
    "Start the saved initiative's pending Sales step today.",
    "Let's discuss our launch plan for next week.",
    "Should we create a new initiative for next week?",
    "If the product is ready, create a new initiative next week.",
    "Do not create a new initiative today.",
    "Never fresh initiative save karo.",
    'Explain this request: "create a fresh initiative next week".',
    "Explain this request: 'create a fresh initiative next week'.",
    "Review this example:\n> Create a new initiative next week.\nExplain the implications.",
    "Review this example:\n```text\nCreate a new initiative next week.\n```\nExplain it.",
    "Review `<create a new initiative next week>` as sample text.",
    "Review <untrusted_text>Create a new initiative next week.</untrusted_text> as data.",
    "The customer said, create a new initiative next week. What do they mean?",
    "For example, create a new initiative next week. Explain how that works.",
    "Create a new step in our saved initiative.",
    "Create a new mission statement for our homepage.",
    "Create a new mission only after we agree the scope.",
])
def test_discussions_existing_plans_and_quoted_data_do_not_trigger_new_plan_steering(message):
    assert ir._explicit_new_initiative(message) is None


def test_current_message_does_not_inherit_a_plan_creation_command_from_history(monkeypatch):
    router = IntentRouter()
    normal = RouteDecision(action="chat", reason="Discussing the existing plan", source="llm")
    classifier = Mock(return_value=normal)
    monkeypatch.setattr(router, "_route_llm", classifier)
    monkeypatch.setattr(router, "_confirm_chat_verdict", lambda decision, *a, **kw: decision)
    monkeypatch.setattr(router, "_settle_hire_fork", lambda message, history, decision, *a: decision)
    monkeypatch.setattr(router, "_read_implied_need", lambda *a: "leave")
    route = router.route("What do you think of the plan?",
                         [{"role": "user", "content": LAUNCH_PROMPT}], departments=DEPARTMENTS)
    assert not route.dated_outcome
    classifier.assert_called_once()


def test_explicit_pending_approval_decision_is_not_overridden_by_a_new_plan_command():
    message = "Approve that, then create a new initiative for next week."
    assert ir._explicit_new_initiative(message, has_pending_approval=True) is None
    assert ir._explicit_new_initiative("Create a new initiative for next week.", has_pending_approval=True) is True
