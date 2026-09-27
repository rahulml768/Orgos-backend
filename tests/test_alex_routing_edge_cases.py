"""Alex's routing boundaries: tenants, continuations, model JSON and handoffs."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import app.agents.intent_router as ir
from app.agents.ceo import turn_steering as steering
from app.agents.intent_router import IntentRouter, RouteDecision


DEPTS = [{"id": "marketing", "name": "Marketing"}]
ROSTER = [{"id": "researcher", "role": "research_analyst", "name": "Morgan",
           "departments": {"name": "Marketing"}}]
MESSAGE = "Please continue the research we discussed and produce the complete company dossier with all the constraints from the previous message."


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    ir._route_cache.clear()
    def unavailable(*args, **kwargs):
        raise RuntimeError("Live model calls disabled in this regression suite")
    monkeypatch.setattr(ir, "_llm_call", unavailable)
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", unavailable)
    yield
    ir._route_cache.clear()


def router(monkeypatch, task="research"):
    r = IntentRouter()
    classify = Mock(return_value=RouteDecision(
        action="delegate", department="Marketing", role="research_analyst",
        task=task, source="llm",
    ))
    monkeypatch.setattr(r, "_route_llm", classify)
    monkeypatch.setattr(r, "_confirm_chat_verdict", lambda decision, *a, **kw: decision)
    monkeypatch.setattr(r, "_settle_hire_fork", lambda message, history, decision, *a: decision)
    monkeypatch.setattr(r, "_read_implied_need", lambda *a: "leave")
    return r, classify


def route(r, *, company="co1", history=None, agents=None, message=MESSAGE):
    return r.route(message, history or [], company_id=company, departments=DEPTS,
                   agents=agents if agents is not None else ROSTER)


def test_shared_routes_never_cross_companies(monkeypatch):
    a, _ = router(monkeypatch, "Company A's private brief")
    b, classify = router(monkeypatch, "Company B's private brief")
    route(a, company="company-a")
    assert route(b, company="company-b").task == "Company B's private brief"
    classify.assert_called_once()


def test_identical_context_reuses_cache_without_sharing_mutable_decisions(monkeypatch):
    a, _ = router(monkeypatch, "original")
    first = route(a)
    first.task = "caller rewrote this"
    assert route(a).task == "original"
    b, classify = router(monkeypatch, "should not execute")
    assert route(b).task == "original"
    classify.assert_not_called()


@pytest.mark.parametrize("change", ["long-follow-up", "late-context", "roster", "teams"])
def test_cache_tracks_context_and_roster_changes(monkeypatch, change):
    r, classify = router(monkeypatch)
    history = [{"role": "user", "content": "Research company-a.example"},
               {"role": "assistant", "content": "Context " + "x" * 500 + " first"}]
    route(r, history=history)
    if change == "long-follow-up":
        history[0]["content"] = "Research company-b.example"
        route(r, history=history)
    elif change == "late-context":
        history[1]["content"] = "Context " + "x" * 500 + " different"
        route(r, history=history)
    elif change == "roster":
        route(r, history=history, agents=[{**ROSTER[0], "name": "New colleague"}])
    else:
        r.route(MESSAGE, history, company_id="co1", departments=[{"name": "Growth"}], agents=ROSTER)
    assert classify.call_count == 2


def test_unscoped_callers_do_not_share_cross_request_cache(monkeypatch):
    a, _ = router(monkeypatch, "one")
    b, classify = router(monkeypatch, "two")
    route(a, company=None)
    assert route(b, company=None).task == "two"
    classify.assert_called_once()


@pytest.mark.parametrize("raw", [
    'Here is the result: {"action":"delegate","task":"explain } and { in JSON"} trailing prose',
    '```json\n{"action":"chat", "reason":"quote: \\\" and }"}\n```',
    'First {"example": true}, then {"action":"chat"}',
])
def test_json_parser_handles_wrappers_quotes_and_literal_braces(raw):
    assert ir._extract_json(raw)["action"] in {"delegate", "chat"}


def test_json_without_required_key_is_not_a_route():
    assert ir._extract_json('{"reason":"no decision"}') is None


@pytest.mark.parametrize("flag", [False, "false", "False", "", None, [], {}])
def test_false_model_flags_do_not_enable_tools_or_capture(flag):
    result = IntentRouter()._decision_from({
        "action": "chat", "needs_tools": flag, "wants_visual": flag, "needs_capture": flag,
    }, [])
    assert not result.needs_tools and not result.wants_visual and not result.needs_capture


@pytest.mark.parametrize("choice", [None, "", "maybe", "not approved", False, {}, []])
def test_malformed_approval_never_defaults_to_approved(choice):
    result = IntentRouter()._decision_from({"action": "review_approval", "approval_decision": choice}, DEPTS)
    assert result.action != "review_approval"
    assert result.approval_decision != "approved"
    assert "Do not change approval status" in RouteDecision(action="review_approval").nudge()


def test_malformed_shapes_and_duplicate_owners_do_not_crash_or_create_a_fork():
    r = IntentRouter()
    assert r._decision_from({"action": [], "reason": {}, "task": 7}, []).action == "chat"
    decision = r._decision_from({"action": "ask_owner", "options": ["Marketing", "Marketing", None]}, ["Marketing"])
    assert ir._ask_owner_needs_owners(decision).action == "chat"
    assert r._decision_from({"action": "ask_owner", "options": "Marketing"}, ["Marketing"]).options == []


@pytest.mark.parametrize("message", ["send email", "ads check karo", "calendar dikhao", "pause campaign", "आज का कैलेंडर दिखाओ"])
def test_short_work_requests_get_a_real_lookup_decision(monkeypatch, message):
    model = Mock(return_value=SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content='{"needs_tool": true}'))]))
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", model)
    assert not ir._chat_verdict_is_safe_to_cache(message)
    assert steering.needs_a_lookup(message)
    model.assert_called_once()


def test_lookup_does_not_treat_string_false_as_true(monkeypatch):
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", lambda **kw: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"needs_tool":"false"}'))]))
    assert not steering.needs_a_lookup("give me advice")


def test_short_chat_misclassification_can_be_corrected(monkeypatch):
    r = IntentRouter()
    monkeypatch.setattr(r, "_route_llm", lambda *a, **kw: RouteDecision(action="delegate", department="Marketing", role="google_ads_manager"))
    out = r._confirm_chat_verdict(RouteDecision(action="chat"), "ads check karo", [], [], {},
                                  has_pending_approval=False, role_homes={})
    assert out.role == "google_ads_manager"


@pytest.mark.parametrize("message", ["yes, check my calendar", "ok send the invoice", "show pending approvals", "please send 30 emails"])
def test_new_tasks_do_not_accept_old_deep_dive_offer(message):
    assert not ir._accepts_deep_dive(message)


def test_stale_audit_offer_does_not_steal_a_new_confirmation(monkeypatch):
    r, classify = router(monkeypatch, "current job")
    history = [{"role": "assistant", "content": "SEO audit of example.com. Want a deep dive?"},
               {"role": "user", "content": "prepare an invoice"},
               {"role": "assistant", "content": "Ready to create the invoice?"}]
    assert route(r, message="yes", history=history).task == "current job"
    classify.assert_called_once()


def test_deep_dive_uses_audited_domain_and_actual_specialist_team(monkeypatch):
    r, classify = router(monkeypatch)
    history = [{"role": "assistant", "content": "SEO Executive Report - example.com\nOpen https://storage.example.org/report.html"}]
    out = r.route("Yes, show the Deep Dive report", history,
                  departments=[{"name": "Growth"}], agents=[{
                      "role": "seo_specialist", "departments": {"name": "Growth"}}])
    assert out.department == "Growth"
    assert out.task == "Deep Dive SEO audit report for example.com"
    classify.assert_not_called()


@pytest.mark.parametrize("message", ["send 30 emails", "cancel tomorrow's meeting", "budget 5000", "may I see approvals"])
def test_new_request_is_not_a_reporting_window(message):
    assert not ir._is_window_answer(message)


def test_window_continuation_preserves_company_and_connected_accounts(monkeypatch):
    r, classify = router(monkeypatch)
    observed = []
    def classify_connected(*args, **kw):
        observed.append(list(r._connected))
        return RouteDecision(action="delegate", department="Marketing", role="google_ads_manager", source="llm")
    monkeypatch.setattr(r, "_route_llm", classify_connected)
    r.route("30 days", [{"role": "user", "content": "Google Ads performance report"},
                        {"role": "assistant", "content": "Which date range would you like?"}],
            departments=DEPTS, agents=ROSTER, connected=["google_ads"], company_id="co1")
    assert observed == [["google_ads"]]
    assert ir._route_cache  # recursive result remains scoped and cacheable


def test_correct_role_in_wrong_department_is_corrected(monkeypatch):
    monkeypatch.setattr(steering, "_role_exists", lambda *a: True)
    name, args = steering.correct_tool_call("delegate_to_specialist", {
        "department": "HR", "role": "research_analyst", "task": "research competitors",
    }, route=RouteDecision(action="delegate", department="Marketing", role="research_analyst"),
        user_message="research competitors", iteration=0, force_first_tool=True,
        routed_tool="delegate_to_specialist", company_id="co1")
    assert args["department"] == "Marketing"


@pytest.mark.parametrize("tool,args", [
    ("dynamic_team", {"action": "discrad", "id": "team-1"}),
    ("playbook", {"action": "preview", "id": "playbook-1"}),
    ("task", {"action": "delete", "task_id": "task-1"}),
    ("resolve", {"kind": "unknown", "id": "record-1"}),
    ("report", {"source": "unknown"}),
])
def test_unknown_tool_selector_never_runs_the_default_action(tool, args):
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    result, action = agent._dispatch_tool(tool, args)
    assert "error" in result
    assert "No action was taken" in result["instruction"]
    assert action["type"] == "error"


@pytest.mark.parametrize("args", [[], ["value"], "text", 42])
def test_malformed_tool_arguments_return_a_recoverable_error(args):
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    result, action = agent._dispatch_tool("dynamic_team", args)
    assert "JSON object" in result["error"]
    assert action["type"] == "error"


def test_alex_passes_workspace_and_only_connected_providers_to_router(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-a"
    agent._departments = Mock()
    agent._dept_employees = Mock()
    agent._approvals = Mock()
    agent._collect = lambda *a, **kw: {"departments": DEPTS, "agents": ROSTER, "pending": 0}
    agent._router = Mock()
    repo = Mock()
    repo.get_by_company.return_value = [
        {"provider": "google_ads", "status": "connected"},
        {"provider": "gmail", "status": "configured"},
        {"provider": "slack", "status": "disconnected"},
        {"provider": "google_analytics"},
    ]
    monkeypatch.setattr("app.repositories.integration_repository.IntegrationRepository", lambda: repo)
    agent._route("what is connected", [])
    args = agent._router.route.call_args.kwargs
    assert args["company_id"] == "company-a"
    assert args["connected"] == ["google_ads"]
