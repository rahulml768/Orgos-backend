"""Sales department - agent classes, workflow seeds, and cross-department steps."""

from unittest.mock import patch, MagicMock

import pytest

from app.agents.registry import _REGISTRY, agent_for
from app.agents.sales.director import SalesDirector
from app.agents.sales.sdr import SalesDevelopmentRep
from app.agents.sales.outreach_specialist import OutreachSpecialist
from app.agents.sales.account_executive import AccountExecutive
from app.agents.sales.sales_analyst import SalesAnalyst
from app.workflows.seeds.sales_workflows import SALES_WORKFLOW_SEEDS
from app.workflows.validator import validate_workflow_seed, KNOWN_ROLES


# ── Registry ──────────────────────────────────────────────────────────────────

def test_sales_roles_registered():
    assert _REGISTRY["sales_director"] is SalesDirector
    assert _REGISTRY["sales_development_rep"] is SalesDevelopmentRep
    assert _REGISTRY["sdr"] is SalesDevelopmentRep  # legacy slug
    assert _REGISTRY["outreach_specialist"] is OutreachSpecialist
    assert _REGISTRY["account_executive"] is AccountExecutive
    assert _REGISTRY["sales_analyst"] is SalesAnalyst


@pytest.mark.parametrize("cls,role,read,blocked", [
    (SalesDirector, "sales_director", "sales_readiness", "use_external_tool"),
    (SalesDevelopmentRep, "sales_development_rep", "research_prospect", "build_lead_list"),
    (OutreachSpecialist, "outreach_specialist", "sales_automation_status", "configure_sales_automation"),
    (AccountExecutive, "account_executive", "discovery_call_plan", "book_meeting"),
    (SalesAnalyst, "sales_analyst", "pipeline_status", "use_external_tool"),
])
def test_restricted_sales_capabilities_reject_unlisted_writes(cls, role, read, blocked):
    agent = _make(cls, role)
    agent._restricted = True
    assert agent._restricted_tool_allowed(read)
    assert not agent._restricted_tool_allowed(blocked)
    result, action = agent._execute(blocked, {}, [])
    assert result["error"] and action["type"] == "error"


def test_unattended_sdr_can_save_research_when_internal_work_is_enabled():
    agent = _make(SalesDevelopmentRep, "sales_development_rep")
    agent._restricted = True
    agent._drafts_allowed = True
    assert agent._restricted_tool_allowed("build_lead_list")
    assert agent._restricted_tool_allowed("qualify_leads")
    assert not agent._restricted_tool_allowed("use_external_tool")


def test_sales_roles_known_to_validator():
    for role in ("sales_director", "sales_development_rep", "outreach_specialist",
                 "account_executive", "sales_analyst"):
        assert role in KNOWN_ROLES


@patch("app.agents.base.AgentRepository")
@patch("app.agents.base.MemoryRepository")
@patch("app.agents.base.ContextualSearch")
@patch("app.agents.base.NewsRepository")
def test_agent_for_resolves_sales_classes(mock_news, mock_search, mock_mem, mock_agents):
    mock_agents.return_value.get_children.return_value = []
    node = {"id": "a1", "role": "outreach_specialist", "name": "Casey",
            "department_id": "d1"}
    agent = agent_for("co-1", node)
    assert isinstance(agent, OutreachSpecialist)


# ── Specialist tool surface ───────────────────────────────────────────────────

@patch("app.agents.base.AgentRepository")
@patch("app.agents.base.MemoryRepository")
@patch("app.agents.base.ContextualSearch")
@patch("app.agents.base.NewsRepository")
def _make(cls, role, mock_news, mock_search, mock_mem, mock_agents):
    mock_agents.return_value.get_children.return_value = []
    return cls("co-1", {"id": "a1", "role": role, "name": "X", "department_id": "d1"})


def test_each_specialist_has_extra_tools():
    for cls, role, expected in [
        (SalesDevelopmentRep, "sales_development_rep", "build_lead_list"),
        (OutreachSpecialist, "outreach_specialist", "write_cold_email_sequence"),
        (AccountExecutive, "account_executive", "write_proposal"),
        (SalesAnalyst, "sales_analyst", "sales_forecast"),
    ]:
        agent = _make(cls, role)
        names = {t["function"]["name"] for t in agent._extra_tools()}
        assert expected in names, f"{role} missing {expected}"


def test_director_has_orchestration_tools():
    agent = _make(SalesDirector, "sales_director")
    names = {t["function"]["name"] for t in agent._extra_tools()}
    assert {"prospect_market_research", "plan_sales_play", "decompose_task"} <= names


def test_consult_department_is_available_only_at_bounded_depth():
    agent = _make(SalesDevelopmentRep, "sales_development_rep")
    agent.depth = 0
    names = {t["function"]["name"] for t in agent._tools()}
    assert "consult_department" in names
    # Director-delegated specialists can coordinate; their consultees cannot recurse.
    agent2 = _make(SalesDevelopmentRep, "sales_development_rep")
    agent2.depth = 1
    names2 = {t["function"]["name"] for t in agent2._tools()}
    assert "consult_department" in names2
    for depth in (2, 3):
        agent2.depth = depth
        assert 'consult_department' not in {t['function']['name'] for t in agent2._tools()}


# ── Workflow seeds ────────────────────────────────────────────────────────────

def test_all_sales_seeds_validate():
    for seed in SALES_WORKFLOW_SEEDS:
        cleaned, errors = validate_workflow_seed(seed)
        assert cleaned is not None, f"{seed.get('slug')}: {errors}"


def test_cross_department_override_survives_validation():
    seed = next(s for s in SALES_WORKFLOW_SEEDS if s["slug"] == "campaign_to_pipeline")
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors
    by_id = {s["id"]: s for s in cleaned["steps"]}
    # Marketing steps carry the override; sales steps don't.
    assert by_id["angle"].get("department") == "Marketing"
    assert by_id["content"].get("department") == "Marketing"
    assert "department" not in by_id["leads"]
    # Sales pickup depends on the campaign approval - the auto-handoff.
    assert "approve_campaign" in (by_id["leads"].get("depends_on") or [])


# ── Engine: cross-department step resolution ──────────────────────────────────

def _engine():
    from app.workflows.engine import WorkflowEngine
    eng = WorkflowEngine.__new__(WorkflowEngine)
    eng._repo = MagicMock()
    eng._agents = MagicMock()
    return eng


def test_resolve_step_department_no_override():
    eng = _engine()
    assert eng._resolve_step_department("co-1", "dept-sales", {"id": "s1"}) == "dept-sales"


def test_resolve_step_department_named_dept():
    eng = _engine()
    with patch("app.repositories.department_repository.DepartmentRepository") as repo:
        repo.return_value.get_by_company.return_value = [
            {"id": "dept-mkt", "name": "Marketing"},
            {"id": "dept-sales", "name": "Sales"},
        ]
        out = eng._resolve_step_department(
            "co-1", "dept-sales", {"id": "s1", "department": "marketing"})
    assert out == "dept-mkt"


def test_resolve_step_department_unknown_falls_back():
    eng = _engine()
    with patch("app.repositories.department_repository.DepartmentRepository") as repo:
        repo.return_value.get_by_company.return_value = [
            {"id": "dept-sales", "name": "Sales"},
        ]
        out = eng._resolve_step_department(
            "co-1", "dept-sales", {"id": "s1", "department": "Engineering"})
    assert out == "dept-sales"
