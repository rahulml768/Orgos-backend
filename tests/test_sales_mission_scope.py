"""Sales recurrence completes only its own due missions and saved result recovery."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.services.company import initiative_runner as runner_module
from app.services.company import initiative_step_receipts as receipts

TODAY = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)
COMPANY = {"id": "tenant-a", "timezone": "UTC"}


@pytest.fixture
def runtime(monkeypatch):
    from app.repositories.department_repository import DepartmentRepository
    from app.repositories.initiative_repository import InitiativeRepository
    from app.services.company.company_clock import local_now
    from app.services.company.guardrail_service import GuardrailService
    state = {"departments": [{"name": "Sales"}, {"name": "Marketing"}, {"name": "Marketing Operations"}],
        "steps": [{"id": "sales", "owner": "Sales", "status": "pending", "due_date": "2026-10-10", "initiative_id": "sales-plan"},
                  {"id": "marketing", "owner": "Marketing", "status": "pending", "due_date": "2026-10-10", "initiative_id": "marketing-plan"}],
        "receipts": [{"id": "sales-result", "department": "Sales", "outcome": "prepared", "payload": {"step": {"id": "old-sales", "owner": "Sales"}}},
                     {"id": "marketing-result", "department": "Marketing", "outcome": "prepared", "payload": {"step": {"id": "old-marketing", "owner": "Marketing"}}}],
        "attempted": [], "claimed": [], "worked": []}
    class Repo:
        def all_active_steps(self, cid):
            assert cid == COMPANY["id"]
            return deepcopy(state["steps"])
        def claim_step(self, step_id, cid, **kwargs):
            assert cid == COMPANY["id"]
            row = next(row for row in state["steps"] if row["id"] == step_id)
            if row["status"] != "pending": return None
            row["status"] = "in_progress"
            state["claimed"].append(step_id)
            return {"updated_at": TODAY.isoformat()}
    monkeypatch.setattr("app.repositories.initiative_repository.InitiativeRepository", Repo)
    monkeypatch.setattr(DepartmentRepository, "get_by_company", lambda self, cid: state["departments"])
    monkeypatch.setattr(GuardrailService, "get_guardrails", lambda self, cid: {"monitoring_enabled": True})
    monkeypatch.setattr("app.services.company.company_clock.local_now", lambda *args, **kwargs: TODAY)
    monkeypatch.setattr(receipts, "pending", lambda cid: deepcopy([row for row in state["receipts"] if row["outcome"] == "prepared"]))
    def attempted(row, cid):
        assert cid == COMPANY["id"]
        state["attempted"].append(row["id"])
        return row
    def recover(self, company, row):
        next(item for item in state["receipts"] if item["id"] == row["id"])["outcome"] = "reported"
        return "done"
    def work(self, company, step, all_steps):
        assert company["id"] == COMPANY["id"]
        state["worked"].append(step["id"])
        next(item for item in state["steps"] if item["id"] == step["id"])["status"] = "done"
        return "done"
    monkeypatch.setattr(receipts, "note_attempt", attempted)
    monkeypatch.setattr(runner_module.InitiativeRunner, "_finish_receipt", recover)
    monkeypatch.setattr(runner_module.InitiativeRunner, "_work", work)
    return state


def test_sales_worker_completes_one_sales_step_and_receipt_without_touching_marketing_or_repeating(runtime):
    marketing_step, marketing_receipt = deepcopy(runtime["steps"][1]), deepcopy(runtime["receipts"][1])
    runner = runner_module.InitiativeRunner()
    result = runner.run_for_company(COMPANY["id"], company=COMPANY, department="Sales", limit=1)
    assert result == {"done": 2, "blocked": 0, "failed": 0}
    assert runtime["claimed"] == runtime["worked"] == ["sales"]
    assert runtime["attempted"] == ["sales-result"]
    assert runtime["steps"][1] == marketing_step and runtime["receipts"][1] == marketing_receipt
    again = runner.run_for_company(COMPANY["id"], company=COMPANY, department="Sales", limit=1)
    assert again == {"done": 0, "blocked": 0, "failed": 0}
    assert runtime["claimed"] == ["sales"] and runtime["attempted"] == ["sales-result"]


@pytest.mark.parametrize("owner", ["Sales and Marketing", "Company", "Marketing Operations"])
def test_scoped_runner_never_claims_shared_global_or_other_department_owners(runtime, owner):
    runtime["steps"][0]["owner"] = owner
    runtime["receipts"] = []
    result = runner_module.InitiativeRunner().run_for_company(COMPANY["id"], company=COMPANY, department="Sales")
    assert result == {"done": 0, "blocked": 0, "failed": 0}
    assert not runtime["claimed"] and not runtime["worked"]


def test_shared_or_conflicting_saved_receipt_owner_is_rejected_before_any_attempt(runtime):
    runtime["steps"] = []
    runtime["receipts"][0]["payload"]["step"]["owner"] = "Sales and Marketing"
    result = runner_module.InitiativeRunner().run_for_company(COMPANY["id"], company=COMPANY, department="Sales")
    assert result["done"] == 0 and not runtime["attempted"]
    assert all(row["outcome"] == "prepared" for row in runtime["receipts"])


@pytest.mark.parametrize("change", [{"status": "paused"}, {"is_temporary": True}])
def test_inactive_scoped_department_cannot_recover_results_or_work(runtime, change):
    runtime["departments"][0].update(change)
    runner_module.InitiativeRunner().run_for_company(COMPANY["id"], company=COMPANY, department="Sales")
    assert not runtime["attempted"] and not runtime["claimed"]


def test_pure_due_filter_preserves_cross_department_dependencies_and_rejects_shared_ownership():
    steps = [{"id": "marketing", "owner": "Marketing", "status": "pending"},
             {"id": "sales", "owner": "Sales", "status": "pending", "depends_on": ["marketing"]},
             {"id": "shared", "owner": "Sales and Marketing", "status": "pending"}]
    assert runner_module.due_steps(steps, ["Sales", "Marketing"], TODAY.date(), department="Sales") == []
    steps[0]["status"] = "done"
    assert [row["id"] for row in runner_module.due_steps(steps, ["Sales", "Marketing"], TODAY.date(), department="Sales")] == ["sales"]
