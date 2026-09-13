"""Ownership must survive a large-router outage without inventing installed teams."""
import pytest
from types import SimpleNamespace

from app.agents.intent_router import IntentRouter, RouteDecision


@pytest.mark.parametrize("role", ["sales_development_rep", "outreach_specialist"])
def test_compact_recovery_keeps_sales_owner_and_original_brief(monkeypatch, role):
    router = IntentRouter()
    monkeypatch.setattr(router, "_llm_json", lambda *a, **k: {
        "action": "delegate", "department": "Sales", "role": role})
    brief = "Research prospects and keep everything as a draft"
    result = router._route_compact(brief, [], ["Marketing", "Sales"],
                                   {role: "Installed sales employee"}, {role: {"Sales"}})
    assert (result.department, result.role, result.task) == ("Sales", role, brief)


@pytest.mark.parametrize("dept,role", [("Marketing", "outreach_specialist"),
                                       ("Sales", "invented_rep"), ("Missing", None)])
def test_compact_recovery_rejects_nonexistent_owner(monkeypatch, dept, role):
    router = IntentRouter()
    monkeypatch.setattr(router, "_llm_json", lambda *a, **k: {
        "action": "delegate", "department": dept, "role": role})
    assert router._route_compact("draft", [], ["Marketing", "Sales"],
                                {"outreach_specialist": "Casey"},
                                {"outreach_specialist": {"Sales"}}) is None


def test_recovered_broad_growth_is_not_rewritten_into_social(monkeypatch):
    router = IntentRouter()
    original = RouteDecision(action="chat", needs_tools=True, source="compact")
    monkeypatch.setattr(router, "_read_implied_need", lambda *a: pytest.fail("already classified"))
    assert router._settle_implied_need("company ko grow krna hai", original,
                                       ["Marketing", "Sales"]) is original


def test_multi_craft_sales_request_keeps_its_department(monkeypatch):
    router = IntentRouter()
    original = RouteDecision(action="delegate", department="Sales", role=None, source="llm")
    monkeypatch.setattr(router, "_read_implied_need", lambda *a: pytest.fail("Sales owns this"))
    assert router._settle_implied_need("Research two customers and draft outreach", original,
                                       ["Marketing", "Sales"]) is original


def test_sdr_refuses_a_hallucinated_approval_before_any_write():
    from app.agents.sales.sdr import SalesDevelopmentRep
    agent = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    result, action = agent._execute("request_approval", {"title": "Qualify"}, [])
    assert "qualify_leads" in result["instruction"]
    assert action["type"] == "error"


def test_director_uses_craft_ownership_for_generic_personas():
    from app.agents.sales.director import SalesDirector
    agent = SalesDirector.__new__(SalesDirector)
    agent.node = {"department_id": "sales"}
    agent._agents = SimpleNamespace(get_by_department=lambda _: [
        {"name": "Jordan", "role": "sales_development_rep", "system_prompt": "You are helpful."},
        {"name": "Sam", "role": "sales_analyst", "system_prompt": "You are helpful."}])
    brief = agent._build_team_brief()
    assert "QUALIFYING prospects" in brief
    assert "pipeline health" in brief


def test_tool_selection_prompt_contains_company_identity(monkeypatch):
    from app.agents.base import EmployeeAgent
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"name": "Casey", "role": "outreach_specialist"}
    agent._agents = SimpleNamespace(get_department=lambda _: {"name": "Sales"})
    agent._children = []
    agent._profile_line_memo = "OUR COMPANY - RealCo - builds agent infrastructure"
    monkeypatch.setattr(agent, "_has_capability", lambda _: False)
    prompt = agent._system_prompt("", "")
    assert agent._profile_line_memo in prompt


def test_casey_cannot_use_its_own_tool_argument_as_proof_of_a_percentage():
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    agent = OutreachSpecialist.__new__(OutreachSpecialist)
    agent._profile_line_memo = "RealCo provides AI infrastructure"
    agent._task = "Write a short cold email draft for our company"
    result, action = agent._write_cold_email_sequence({
        "target": "buyers", "offer": "Our SaaS saves 20% of your time"})
    assert "unsupported" in result["error"]
    assert action["type"] == "error"
