"""A department worker cannot claim or recover another department's work."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.repositories import department_repository, initiative_repository
from app.services.company import company_clock, initiative_runner, initiative_step_receipts
from app.services.company.guardrail_service import GuardrailService


COMPANY = {"id": "company", "timezone": "UTC"}
TODAY = datetime(2026, 10, 6, 10, tzinfo=timezone.utc)


def step(step_id, owner, **changes):
    return {"id": step_id, "owner": owner, "status": "pending", "position": 0,
            "due_date": "2026-10-06", **changes}


def receipt(receipt_id, department=None, owner=None, step_id=None):
    return {"id": receipt_id, "department": department,
            "payload": {"step": {"id": step_id or receipt_id, "owner": owner}}}


@pytest.fixture
def runtime(monkeypatch):
    state = SimpleNamespace(
        steps=[step("sales", "Sales"), step("marketing", "Marketing", position=1)],
        receipts=[], claims=[], worked=[], recovered=[], attempts=[],
        departments=[{"name": "Sales", "status": "active"},
                     {"name": "Marketing", "status": "active"}],
        enabled=True,
    )

    class Repository:
        def all_active_steps(self, company_id):
            assert company_id == COMPANY["id"]
            return deepcopy(state.steps)

        def claim_step(self, step_id, company_id, **kwargs):
            assert company_id == COMPANY["id"]
            state.claims.append(step_id)
            return {"updated_at": TODAY.isoformat()}

    monkeypatch.setattr(initiative_repository, "InitiativeRepository", Repository)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company",
                        lambda *a: deepcopy(state.departments))
    monkeypatch.setattr(GuardrailService, "get_guardrails",
                        lambda *a: {"monitoring_enabled": state.enabled})
    monkeypatch.setattr(company_clock, "local_now", lambda *a, **kw: TODAY)
    monkeypatch.setattr(initiative_step_receipts, "pending", lambda *a: deepcopy(state.receipts))

    def note_attempt(row, company_id):
        state.attempts.append(row["id"])
        return row

    monkeypatch.setattr(initiative_step_receipts, "note_attempt", note_attempt)
    state.runner = initiative_runner.InitiativeRunner()

    def work(company, due_step, all_steps):
        state.worked.append({"step": due_step, "all_steps": all_steps})
        return "done"

    def recover(company, row):
        state.recovered.append(row["id"])
        return "done"

    monkeypatch.setattr(state.runner, "_work", work)
    monkeypatch.setattr(state.runner, "_finish_receipt", recover)
    return state


def test_marketing_scope_claims_only_marketing_and_preserves_dependency_context(runtime):
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY,
                                            department=" mArKeTiNg ")
    assert result == {"done": 1, "blocked": 0, "failed": 0}
    assert runtime.claims == ["marketing"]
    assert runtime.worked[0]["step"]["team"] == "Marketing"
    assert runtime.worked[0]["all_steps"] == runtime.steps


@pytest.mark.parametrize("dependency_status, expected", [("pending", []), ("done", ["marketing"])])
def test_other_departments_dependency_still_controls_marketing_work(runtime, dependency_status, expected):
    runtime.steps[0]["status"] = dependency_status
    runtime.steps[1]["depends_on"] = ["sales"]
    runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department="Marketing")
    assert runtime.claims == expected


@pytest.mark.parametrize("marketing_receipt", [
    receipt("marketing-report", department=" mArKeTiNg ", owner="Marketing"),
    receipt("marketing-report", owner="Marketing"),
    receipt("marketing-report", owner=" mArKeTiNg "),
])
def test_sales_receipts_do_not_consume_marketing_recovery_quota(runtime, marketing_receipt):
    runtime.steps = []
    runtime.receipts = [receipt("sales-report", department="Sales"), marketing_receipt]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY,
                                            department="Marketing", limit=1)
    assert result == {"done": 1, "blocked": 0, "failed": 0}
    assert runtime.recovered == runtime.attempts == ["marketing-report"]


def test_explicit_receipt_department_takes_precedence_over_legacy_owner(runtime):
    runtime.steps = []
    runtime.receipts = [receipt("sales-report", department="Sales", owner="Marketing")]
    runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department="Marketing")
    assert not runtime.recovered and not runtime.attempts


def test_similarly_named_department_is_not_marketing(runtime):
    runtime.departments.append({"name": "Marketing Operations", "status": "active"})
    runtime.steps.insert(0, step("operations", "Marketing Operations"))
    runtime.receipts = [receipt("operations-report", department="Marketing Operations"),
                        receipt("legacy-operations-report", owner="Marketing Operations")]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department="Marketing")
    assert result == {"done": 1, "blocked": 0, "failed": 0}
    assert runtime.claims == ["marketing"]
    assert not runtime.recovered


def test_saved_marketing_receipt_prevents_reclaiming_its_stale_step(runtime):
    runtime.steps = [step("marketing", "Marketing", status="in_progress",
                          updated_at="2020-01-01T00:00:00+00:00")]
    runtime.receipts = [receipt("marketing-report", owner="Marketing", step_id="marketing")]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department="Marketing")
    assert result["done"] == 1 and runtime.recovered == ["marketing-report"]
    assert not runtime.claims


@pytest.mark.parametrize("scope", ["", " ", "Unknown", "Marketing team"])
def test_invalid_scope_does_not_fall_back_to_all_departments(runtime, scope):
    runtime.receipts = [receipt("sales-report", department="Sales"),
                        receipt("marketing-report", department="Marketing")]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department=scope)
    assert result == {"done": 0, "blocked": 0, "failed": 0}
    assert not runtime.claims and not runtime.recovered


@pytest.mark.parametrize("changes", [{"status": "paused"}, {"is_temporary": True},
                                     {"name": "Marketing Operations"}])
def test_scope_only_runs_exact_active_permanent_department(runtime, changes):
    runtime.departments[1].update(changes)
    runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department="Marketing")
    assert not runtime.claims


def test_default_runner_still_recovers_and_executes_across_departments(runtime):
    runtime.receipts = [receipt("sales-report", department="Sales")]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY)
    assert result == {"done": 2, "blocked": 0, "failed": 0}
    assert runtime.recovered == ["sales-report"]
    assert runtime.claims == ["sales"]


def test_monitoring_switch_still_blocks_scoped_work_and_recovery(runtime):
    runtime.enabled = False
    runtime.receipts = [receipt("marketing-report", department="Marketing")]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, department="Marketing")
    assert result["skipped"] is True
    assert not runtime.claims and not runtime.recovered


def test_plan_scope_does_not_claim_another_plans_due_work(runtime):
    runtime.steps = [step("unrelated", "Marketing", initiative_id="launch-follow-up"),
                     step("launch-marketing", "Marketing", initiative_id="launch", position=1),
                     step("launch-sales", "Sales", initiative_id="launch", position=2)]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY,
                                            initiative_id="launch", limit=2)
    assert result == {"done": 2, "blocked": 0, "failed": 0}
    assert runtime.claims == ["launch-marketing", "launch-sales"]
    assert all(work["all_steps"] == runtime.steps for work in runtime.worked)


@pytest.mark.parametrize("dependency_status, expected", [("pending", []), ("done", ["launch"])])
def test_plan_scope_keeps_cross_plan_dependencies(runtime, dependency_status, expected):
    runtime.steps = [step("site", "Marketing", initiative_id="website", status=dependency_status),
                     step("launch", "Sales", initiative_id="launch", depends_on=["site"])]
    runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, initiative_id="launch")
    assert runtime.claims == expected
    if expected:
        assert runtime.worked[0]["all_steps"] == runtime.steps


def test_plan_scope_recovers_only_its_receipts_without_consuming_quota(runtime):
    runtime.steps = []
    unrelated = {**receipt("other-report", department="Marketing"), "initiative_id": "other"}
    target = {**receipt("launch-report", department="Marketing"), "initiative_id": "launch"}
    legacy = receipt("legacy-launch-report", department="Sales")
    legacy["payload"]["step"]["initiative_id"] = "launch"
    inconsistent = {**receipt("other-with-launch-step", department="Sales"), "initiative_id": "other"}
    inconsistent["payload"]["step"]["initiative_id"] = "launch"
    runtime.receipts = [unrelated, target, legacy, inconsistent]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY,
                                            initiative_id="launch", limit=2)
    assert result == {"done": 2, "blocked": 0, "failed": 0}
    assert runtime.recovered == runtime.attempts == ["launch-report", "legacy-launch-report"]


def test_plan_and_department_scopes_both_apply_to_work_and_recovery(runtime):
    runtime.steps = [step("other-marketing", "Marketing", initiative_id="other"),
                     step("launch-sales", "Sales", initiative_id="launch"),
                     step("launch-marketing", "Marketing", initiative_id="launch")]
    runtime.receipts = [
        {**receipt("other-marketing-report", department="Marketing"), "initiative_id": "other"},
        {**receipt("launch-sales-report", department="Sales"), "initiative_id": "launch"},
        {**receipt("launch-marketing-report", department="Marketing"), "initiative_id": "launch"},
    ]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, limit=3,
                                            department="Marketing", initiative_id="launch")
    assert result == {"done": 2, "blocked": 0, "failed": 0}
    assert runtime.claims == ["launch-marketing"]
    assert runtime.recovered == runtime.attempts == ["launch-marketing-report"]


@pytest.mark.parametrize("initiative_id", ["", " ", "missing-plan"])
def test_invalid_plan_scope_never_falls_back_to_all_work(runtime, initiative_id):
    runtime.steps[0]["initiative_id"] = "launch"
    runtime.receipts = [{**receipt("launch-report", department="Sales"), "initiative_id": "launch"}]
    result = runtime.runner.run_for_company(COMPANY["id"], company=COMPANY,
                                            initiative_id=initiative_id)
    assert result == {"done": 0, "blocked": 0, "failed": 0}
    assert not runtime.claims and not runtime.recovered and not runtime.attempts


def test_omitted_plan_scope_keeps_normal_background_work_across_plans(runtime):
    runtime.steps[0]["initiative_id"] = "other"
    runtime.steps[1]["initiative_id"] = "launch"
    runtime.runner.run_for_company(COMPANY["id"], company=COMPANY, limit=2)
    assert runtime.claims == ["sales", "marketing"]
