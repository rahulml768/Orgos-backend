"""The report-window clarify must follow INTENT, not a tool's name.

"Create a competitor dossier on Ahrefs" was answered with "which date range?" because
"ahrefs" sat in a vendor regex that meant "periodic report". The window nudge forbids every
tool, so the research never ran at all. Classification now belongs to the router LLM
(ask_report_window); these tests pin the routing behaviour around that flag.
"""

import app.agents.intent_router as ir
from app.agents.intent_router import IntentRouter, RouteDecision

DEPTS = [{"name": "Marketing"}]


def _route(monkeypatch, message, llm_decision):
    """Route `message` with the router LLM stubbed to return `llm_decision`."""
    router = IntentRouter()
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: llm_decision)
    # The cross-request cache is module-level and would leak decisions between tests.
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    return router.route(message, [], departments=DEPTS)


def test_competitor_research_on_a_tool_vendor_is_not_a_windowed_report(monkeypatch):
    """The reported bug: naming Ahrefs must not hijack the turn into a date-range question."""
    delegated = RouteDecision(action="delegate", department="Marketing",
                              role="research_analyst", task="competitor dossier on Ahrefs",
                              source="llm", reason="research")
    decision = _route(monkeypatch, "Create a competitor dossier on Ahrefs.", delegated)

    assert decision.ask_report_window is False
    assert decision.action == "delegate"
    assert decision.nudge() is None or "window" not in decision.nudge().lower()


def test_windowless_report_flips_the_turn_to_a_single_question(monkeypatch):
    """When the LLM says a window is missing, work must not start in the same turn."""
    delegated = RouteDecision(action="delegate", department="Marketing",
                              role="marketing_analyst", task="analytics report",
                              source="llm", reason="analytics",
                              ask_report_window=True)
    decision = _route(monkeypatch, "Send me the analytics report.", delegated)

    assert decision.ask_report_window is True
    # Flipped to chat so the nudge can ask, rather than delegating the report immediately.
    assert decision.action == "chat"
    assert "window" in decision.nudge().lower()


def test_window_flag_leaves_an_already_chat_turn_alone(monkeypatch):
    chat = RouteDecision(action="chat", source="llm", reason="analytics",
                         ask_report_window=True)
    decision = _route(monkeypatch, "How's our traffic doing?", chat)

    assert decision.action == "chat"
    assert decision.ask_report_window is True


def test_router_no_longer_classifies_the_window_by_vendor_name():
    """Guard against a vendor/keyword list creeping back in as the trigger."""
    assert not hasattr(ir, "_report_needs_window")
    assert not hasattr(ir, "_REPORT_NEEDS_WINDOW")
