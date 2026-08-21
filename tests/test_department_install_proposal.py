"""Catalog teams missing from the org get Install & run - not 'go to Departments'."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.agents.intent_router import IntentRouter
from app.services.company.onboarding_service import match_core_department


def test_match_core_department_aliases():
    assert match_core_department("marketing") == "Marketing"
    assert match_core_department("HR") == "HR & People"
    assert match_core_department("Legal") is None
    assert match_core_department(None) is None


def test_proposal_for_marketing_is_install_and_run():
    from app.agents.ceo.agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"

    fake_svc = MagicMock()
    fake_svc.get_department_templates.return_value = [
        {"id": "tmpl-mkt", "name": "Marketing"},
        {"id": "tmpl-sales", "name": "Sales"},
    ]

    with patch("app.services.company.onboarding_service.OnboardingService", return_value=fake_svc):
        result, action = agent._agent_creation_proposal(
            "Marketing", "write a LinkedIn post about our launch")

    assert result["status"] == "department_install_proposed"
    assert action["type"] == "department_install_proposal"
    assert action["template_id"] == "tmpl-mkt"
    assert action["install_and_run"] is True
    assert "write a LinkedIn post" in action["task"]
    assert "Departments page" in result["instruction"]  # told NOT to send them there


def test_proposal_for_unknown_team_stays_ephemeral_create():
    from app.agents.ceo.agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"

    preview = {
        "display_name": "Legal Specialist",
        "department": "Legal",
        "summary": "handle legal work",
        "needs_execution": False,
    }
    with patch("app.services.company.ephemeral_agent_service.EphemeralAgentService") as Eph:
        Eph.return_value.preview_department.return_value = preview
        result, action = agent._agent_creation_proposal("Legal", "draft an NDA")

    assert result["status"] == "agent_creation_proposed"
    assert action["type"] == "agent_creation_proposal"
    assert action["display_name"] == "Legal Specialist"


def test_decision_from_uninstalled_catalog_stays_delegate():
    """Marketing named but not installed → Install & run path, not chat."""
    router = IntentRouter()
    data = {
        "action": "delegate",
        "department": "Marketing",
        "role": None,
        "task": "write a blog post",
        "user_named_team": True,
        "needs_tools": False,
        "reason": "marketing deliverable",
    }
    decision = router._decision_from(data, dept_names=[], roles_table={})
    assert decision.action == "delegate"
    assert decision.department == "Marketing"
