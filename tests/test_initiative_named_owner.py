"""A named mission part reaches only its installed owner and retains real output."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.agents import registry
from app.agents.base import MAX_DELEGATION_DEPTH
from app.core.container import container
from app.repositories import agent_repository, department_repository, initiative_repository
from app.services.company import initiative_runner
from app.services.company.guardrail_service import GuardrailService


COMPANY = {"id": "tenant-1"}
STEP = {"id": "deck", "team": "Marketing", "owner": "Marketing", "initiative_id": "mission",
        "initiative_name": "Marketing week", "title": "Create the marketing deck", "due_date": "2026-10-06",
        "brief": "This part of the week is Morgan's (presentation specialist) - hand it to them.\n"
                 "What: Create the marketing deck\nDone when: marketing_plan.pdf exists."}
MEMBER = {"id": "employee-1", "name": "Morgan", "role": "presentation_specialist",
          "department_id": "marketing", "node_type": "specialist", "is_active": True}
FILE = {"report_id": "report-1", "title": "Marketing plan", "report_type": "presentation",
        "files": [{"name": "marketing_plan.pdf", "format": "pdf", "size_bytes": 2000}]}


@pytest.fixture
def runtime(monkeypatch):
    state = SimpleNamespace(
        departments=[{"id": "marketing", "name": "Marketing", "status": "active"}],
        members=[deepcopy(MEMBER)], initiative={"id": "mission", "company_id": COMPANY["id"], "status": "active"},
        enabled=True, result={"output": "The actual deck is attached.", "artifacts": [FILE], "failed": False})
    monkeypatch.setattr(GuardrailService, "get_guardrails", lambda *a: {"monitoring_enabled": state.enabled})
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "get_by_id", lambda *a: state.initiative)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company", lambda *a: state.departments)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda *a: state.members)
    state.specialist = SimpleNamespace(run=Mock(side_effect=lambda *a: state.result))
    state.factory = Mock(return_value=state.specialist)
    monkeypatch.setattr(registry, "agent_for", state.factory)
    state.register = Mock()
    monkeypatch.setattr(container.document, "register_deliverables", state.register)
    state.work_item = Mock(return_value="task-1")
    monkeypatch.setattr(initiative_runner, "record_work_task", state.work_item)
    state.runner = initiative_runner.InitiativeRunner()
    return state


def test_named_part_executes_one_leaf_preserves_files_and_excludes_other_pending_work(runtime):
    siblings = [{"id": "brand", "initiative_id": "mission", "status": "done", "title": "Brand positioning"},
                {"id": "blogs", "initiative_id": "mission", "status": "pending", "title": "UNRELATED BLOG TASK"}]
    result = runtime.runner._run_team(COMPANY, deepcopy(STEP), siblings, correction="Fix the missing tenth slide")

    runtime.factory.assert_called_once_with(COMPANY["id"], MEMBER, depth=MAX_DELEGATION_DEPTH)
    runtime.specialist.run.assert_called_once()
    task = runtime.specialist.run.call_args.args[0]
    assert "Create the marketing deck" in task and "Fix the missing tenth slide" in task
    assert "Brand positioning" in task and "UNRELATED BLOG TASK" not in task and "whole_plan" not in task
    assert runtime.specialist._restricted and runtime.specialist._drafts_allowed and runtime.specialist._hold_sends
    assert result["status"] == "done"
    assert result["team"]["makers"] == ["Morgan (presentation specialist), Marketing"]
    assert result["team"]["files"][0]["url"] == "/api/v1/deliverables/report-1/marketing_plan.pdf"
    assert "The actual deck is attached." in result["team"]["sections"]
    # The work is on the Work page too, as Morgan's, in Marketing.
    runtime.work_item.assert_called_once()
    args, kwargs = runtime.work_item.call_args
    assert args[0] == COMPANY["id"] and args[2]["name"] == "Marketing" and args[3] == "Morgan"
    assert kwargs["output"] == "The actual deck is attached."
    runtime.register.assert_called_once_with(COMPANY["id"], result["team"]["files"], department_id="marketing",
                                             made_by="Morgan", role="presentation_specialist")


@pytest.mark.parametrize("change", [
    {"name": "Different Morgan"}, {"role": "content_writer"}, {"department_id": "sales"},
    {"is_active": False}, {"node_type": "director"},
])
def test_wrong_or_inactive_named_owner_blocks_without_running_another_employee(runtime, change):
    runtime.members[0].update(change)
    with pytest.raises(RuntimeError, match="not uniquely installed"):
        runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    runtime.factory.assert_not_called()


def test_same_name_and_role_duplicates_block_instead_of_guessing(runtime):
    runtime.members.append({**MEMBER, "id": "employee-2"})
    with pytest.raises(RuntimeError, match="not uniquely installed"):
        runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    runtime.factory.assert_not_called()


@pytest.mark.parametrize("change", [{"status": "paused"}, {"is_temporary": True}, {"name": "Marketing Operations"}])
def test_inactive_or_wrong_department_blocks_named_run(runtime, change):
    runtime.departments[0].update(change)
    with pytest.raises(RuntimeError, match="owning department is unavailable"):
        runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    runtime.factory.assert_not_called()


@pytest.mark.parametrize("change", [{"status": "paused"}, {"status": "done"}, {"company_id": "other-tenant"}])
def test_paused_finished_or_foreign_mission_cannot_run_its_named_employee(runtime, change):
    runtime.initiative.update(change)
    with pytest.raises(RuntimeError, match="mission is no longer active"):
        runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    runtime.factory.assert_not_called()


def test_monitoring_off_prevents_named_run(runtime):
    runtime.enabled = False
    with pytest.raises(RuntimeError, match="Monitoring is disabled"):
        runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    runtime.factory.assert_not_called()


def test_malformed_owner_marker_does_not_fall_back_to_department_decomposition(runtime):
    step = {**STEP, "brief": "This part of the week is Morgan - do everything in the plan."}
    with pytest.raises(RuntimeError, match="named owner could not be read"):
        runtime.runner._run_team(COMPANY, step, [])
    runtime.factory.assert_not_called()


def test_director_is_not_an_atomic_named_specialist(runtime):
    runtime.members[0]["role"] = "marketing_director"
    step = {**STEP, "brief": STEP["brief"].replace("presentation specialist", "marketing director")}
    with pytest.raises(RuntimeError, match="not uniquely installed"):
        runtime.runner._run_team(COMPANY, step, [])
    runtime.factory.assert_not_called()


def test_failed_specialist_keeps_returned_files_but_cannot_mark_done(runtime):
    runtime.result["failed"] = True
    result = runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    assert result["status"] == "blocked" and result["team"]["files"]
    assert "preserved" in result["summary"]


def test_no_output_or_artifact_is_blocked(runtime):
    runtime.result = {"output": "", "artifacts": []}
    result = runtime.runner._run_team(COMPANY, deepcopy(STEP), [])
    assert result["status"] == "blocked" and not result["team"]["files"]


def test_generic_department_step_keeps_existing_ceo_handoff(runtime, monkeypatch):
    from app.agents.ceo import agent as ceo_module
    ceo = SimpleNamespace(run=Mock(return_value=('{}', [{"type": "department_delegated", "department": "Marketing",
                                                        "agent": "Taylor", "role": "marketing_director",
                                                        "deliverable": "The requested generic work itself."}])))
    factory = Mock(return_value=ceo)
    monkeypatch.setattr(ceo_module, "CeoAgent", factory)
    step = {**STEP, "brief": "A generic department-owned task"}

    result = runtime.runner._run_team(COMPANY, step, [step])

    factory.assert_called_once_with(COMPANY["id"])
    runtime.factory.assert_not_called()
    assert result["status"] == "done" and "whole_plan" in ceo.run.call_args.kwargs["user_message"]


def test_named_step_still_passes_delivery_verification_before_receipt(runtime, monkeypatch):
    step = {**STEP, "claim_updated_at": "2026-10-06T07:00:00+00:00"}
    checks = []
    monkeypatch.setattr(runtime.runner, "_approvals_since", lambda *a: [])
    monkeypatch.setattr(initiative_runner, "what_was_delivered",
                        lambda *a: checks.append(a) or {"delivered": "the_work", "missing": []})
    commit = Mock(return_value="done")
    monkeypatch.setattr(runtime.runner, "_save_and_finish", commit)

    assert runtime.runner._work(COMPANY, step, []) == "done"
    assert len(checks) == 1 and checks[0][1]["files"][0]["name"] == "marketing_plan.pdf"
    assert commit.call_args.args[2]["team"]["files"][0]["name"] == "marketing_plan.pdf"


def test_a_step_planned_for_a_retired_lead_goes_to_the_department_not_nowhere(runtime, monkeypatch):
    # Weeks planned before the leads were retired name them; such a step must still run.
    step = {**deepcopy(STEP), "brief": "This part of the week is Cora's (content lead) - hand it to them.\n"
                                      "What: Write the CTA"}

    def named(*a, **k):
        raise AssertionError("a retired lead must not be run by name")

    class FakeCeo:
        def __init__(self, company_id):
            pass

        def run(self, company, history, user_message):
            return ('{"status": "done", "summary": "Blake wrote it"}',
                    [{"type": "department_delegated", "department": "Marketing", "agent": "Blake",
                      "role": "content_writer", "deliverable": "Headline: Get paid faster"}])

    import app.agents.ceo.agent as ceo
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "_run_named_owner", named)
    monkeypatch.setattr(ceo, "CeoAgent", FakeCeo)
    result = runtime.runner._run_team(COMPANY, step, [])
    assert result["status"] == "done"
    assert result["team"]["makers"] == ["Blake (content writer), Marketing"]


def test_the_routers_fallback_roles_never_offer_a_retired_lead():
    from app.agents.intent_router import _roles_from_agents
    offered = _roles_from_agents([])
    assert not {"content_lead", "seo_lead", "social_lead"} & set(offered)
    assert "seo_specialist" in offered and "social_media_manager" in offered
