"""Failure injection for mission execution: honest completion and claim ownership."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.company import initiative_runner as mod
from app.repositories.initiative_repository import InitiativeRepository


def test_unavailable_delivery_check_preserves_work_without_running_team_again(monkeypatch):
    runner = mod.InitiativeRunner()
    result = {"status": "done", "team": {"sections": "The actual draft", "files": []}}
    monkeypatch.setattr(runner, "_approvals_since", lambda *a: [])
    monkeypatch.setattr(mod, "what_was_delivered", lambda *a: {
        "delivered": "unverified", "unchecked": True})
    monkeypatch.setattr(runner, "_run_team", lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("Do not regenerate work during a judge outage")))
    got = runner._made_good({"id": "co"}, {"team": "Sales"}, [], result,
                            datetime.now(timezone.utc))
    assert got["status"] == "blocked"
    assert got["team"] == result["team"]
    assert "not been verified" in got["summary"]


def test_failed_persistence_does_not_announce_success(monkeypatch):
    from app.repositories import initiative_repository
    runner = mod.InitiativeRunner()
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "set_step_status",
                        lambda *a, **kw: None)
    monkeypatch.setattr(runner, "_run_team", lambda *a: {"status": "done"})
    monkeypatch.setattr(runner, "_made_good", lambda c, s, all_s, result, at: result)
    monkeypatch.setattr(runner, "_tell", lambda *a: (_ for _ in ()).throw(
        AssertionError("Unsaved completion must not be announced")))
    assert runner._work({"id": "co"}, {"id": "s", "team": "Sales"}, []) == "failed"


def test_completion_filters_by_tenant_and_exact_claim_timestamp():
    calls = []
    class Query:
        def table(self, name):
            return self
        def update(self, patch):
            return self
        def eq(self, key, value):
            calls.append((key, value))
            return self
        def execute(self):
            return SimpleNamespace(data=[])
    repo = InitiativeRepository.__new__(InitiativeRepository)
    repo._db = Query()
    assert repo.set_step_status("s", "co", "done", claimed_at="old-claim") is None
    assert calls == [("id", "s"), ("company_id", "co"),
                     ("status", "in_progress"), ("updated_at", "old-claim")]


def test_naive_crash_timestamp_is_recoverable():
    stale = datetime.now(timezone.utc) - timedelta(hours=1)
    step = {"id": "s", "owner": "Sales", "status": "in_progress",
            "updated_at": "2020-01-01T10:00:00"}
    assert mod.due_steps([step], ["Sales"], stale.date(), stale_before=stale)


def test_one_step_failure_does_not_stop_other_department(monkeypatch):
    from app.repositories import initiative_repository, department_repository
    from app.services.company.guardrail_service import GuardrailService
    from app.services.company import initiative_step_receipts
    monkeypatch.setattr(initiative_step_receipts, "pending", lambda *a: [])
    runner = mod.InitiativeRunner()
    steps = [{"id": name, "owner": name, "status": "pending"}
             for name in ("Marketing", "Sales", "Paused")]
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "all_active_steps", lambda *a: steps)
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "claim_step",
                        lambda *a, **kw: {"updated_at": "2026-10-06T10:00:00Z"})
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company", lambda *a: [
        {"name": "Marketing"}, {"name": "Sales"}, {"name": "Paused", "status": "paused"}])
    monkeypatch.setattr(GuardrailService, "get_guardrails", lambda *a: {})
    seen = []
    def work(company, step, all_steps):
        seen.append(step["id"])
        assert step["claim_updated_at"]
        if step["id"] == "Marketing":
            raise RuntimeError("notification storage unavailable")
        return "done"
    monkeypatch.setattr(runner, "_work", work)
    assert runner.run_for_company("co", company={"id": "co"}, limit=3) == {
        "done": 1, "blocked": 0, "failed": 1}
    assert seen == ["Marketing", "Sales"]
