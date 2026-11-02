"""A local recurring Sales pass never wakes Marketing or another company's work."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from app.services.departments.charters import MARKETING, SALES
from app.services.departments.loop import DepartmentLoop
from scripts import run_company_sales_worker as worker

NOW = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)


@pytest.fixture
def scoped_departments(monkeypatch):
    from app.repositories.department_repository import DepartmentRepository
    from app.services.company.guardrail_service import GuardrailService
    from app.services.departments.marketing import MarketingLoop
    from app.services.departments.meetings import MeetingWork
    from app.services.departments import loop
    state = {"monitoring": True, "calls": [], "departments": [
        {"id": "sales", "name": "Sales"}, {"id": "marketing", "name": "Marketing"},
        {"id": "other-sales", "name": "Sales Operations"}]}
    monkeypatch.setattr(GuardrailService, "get_guardrails", lambda self, cid: {"monitoring_enabled": state["monitoring"]})
    monkeypatch.setattr(DepartmentRepository, "get_by_company", lambda self, cid: state["departments"])
    # A catalog alias can map a distinct installed department to the Sales charter;
    # the explicit filter must still compare the actual installed name exactly.
    monkeypatch.setattr(loop, "charter_for", lambda name: MARKETING if name == "Marketing" else SALES)
    def sales_pass(self, company, dept, charter, guards, now):
        state["calls"].append(("sales_review", dept["name"], company["id"]))
        return "reviewed"
    def marketing_pass(self, company, dept, charter, guards, now):
        state["calls"].append(("marketing_review", dept["name"], company["id"]))
        return "reviewed"
    def meetings(self, company, dept, charter, now):
        state["calls"].append(("meetings", dept["name"], company["id"]))
        return {}
    monkeypatch.setattr(DepartmentLoop, "_weekly_or_watch", sales_pass)
    monkeypatch.setattr(MarketingLoop, "run", marketing_pass)
    monkeypatch.setattr(MeetingWork, "run", meetings)
    return state


@pytest.mark.parametrize("scope", ["Sales", " sales ", "SALES"])
def test_exact_sales_scope_never_runs_marketing_or_a_catalog_alias(scoped_departments, scope):
    assert DepartmentLoop().run_for_company("a", company={"id": "a"}, now=NOW, department=scope) == {"reviewed": 1}
    assert scoped_departments["calls"] == [("sales_review", "Sales", "a"), ("meetings", "Sales", "a")]


def test_omitting_scope_keeps_the_existing_all_department_behavior(scoped_departments):
    assert DepartmentLoop().run_for_company("a", company={"id": "a"}, now=NOW) == {"reviewed": 3}
    assert ("marketing_review", "Marketing", "a") in scoped_departments["calls"]
    assert ("sales_review", "Sales Operations", "a") in scoped_departments["calls"]


def test_unknown_scope_never_falls_back_to_all_departments(scoped_departments):
    assert DepartmentLoop().run_for_company("a", company={"id": "a"}, now=NOW, department="Missing") == {}
    assert not scoped_departments["calls"]


@pytest.mark.parametrize("scope", ["", "   ", 7])
def test_explicit_empty_or_invalid_scope_fails_closed(scoped_departments, scope):
    with pytest.raises(ValueError):
        DepartmentLoop().run_for_company("a", company={"id": "a"}, now=NOW, department=scope)
    assert not scoped_departments["calls"]


@pytest.mark.parametrize("fields", [{"status": "paused"}, {"is_temporary": True}])
def test_scope_preserves_paused_and_temporary_department_rules(scoped_departments, fields):
    scoped_departments["departments"][0].update(fields)
    assert DepartmentLoop().run_for_company("a", company={"id": "a"}, now=NOW, department="Sales") == {}
    assert not scoped_departments["calls"]


def test_scope_preserves_monitoring_opt_out(scoped_departments):
    scoped_departments["monitoring"] = False
    assert DepartmentLoop().run_for_company("a", company={"id": "a"}, now=NOW, department="Sales") == {"skipped": 1}
    assert not scoped_departments["calls"]


@pytest.fixture
def scoped_worker(monkeypatch):
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.services.company.guardrail_service import GuardrailService
    from app.services.company.initiative_runner import InitiativeRunner
    from app.services.departments.lead_replies import LeadReplies
    from app.services.outreach.sales_automation_service import SalesAutomationService
    state = {"calls": [], "monitoring": True, "company": {
        "id": "a", "name": "Agentra", "timezone": "Asia/Calcutta",
        "guardrails": {"sales_delivery": {"enabled": True, "max_daily_emails": 10}}}}
    monkeypatch.setattr(CompanyRepository, "get_by_id", lambda self, cid: state["company"])
    state["departments"] = [{"id": "sales", "name": "Sales"}, {"id": "marketing", "name": "Marketing"},
                            {"id": "ops", "name": "Marketing Operations"}, {"id": "finance", "name": "Finance"}]
    monkeypatch.setattr(DepartmentRepository, "get_by_company", lambda self, cid: state["departments"])
    monkeypatch.setattr(GuardrailService, "get_guardrails", lambda self, cid: {"monitoring_enabled": state["monitoring"]})
    monkeypatch.setattr(worker, "lead_addresses", lambda cid: {"buyer@example.com": "lead"})
    monkeypatch.setattr(worker, "poll_business_replies", lambda company, addresses: ({"skipped": 1}, addresses))
    monkeypatch.setattr(worker, "current_time", lambda: NOW)
    def replies(self, cid, addresses, **kwargs):
        state["calls"].append(("replies", cid, addresses))
        if state.get("reply_error"):
            raise RuntimeError("reply store temporarily unavailable")
        return {"answered": 1}
    def department(self, cid, **kwargs):
        state["calls"].append(("department", cid, kwargs.get("department")))
        assert kwargs["company"]["id"] == cid
        return {"prospects_done": 1}
    def global_enrollment(*args, **kwargs):
        raise AssertionError("A company worker must never run the global enrollment sweep")
    def missions(self, cid, **kwargs):
        state["calls"].append(("missions", cid, kwargs.get("department"), kwargs.get("limit")))
        assert kwargs["company"]["id"] == cid
        return {"done": 1, "failed": 0, "blocked": 0}
    monkeypatch.setattr(LeadReplies, "run_for_company", replies)
    monkeypatch.setattr(DepartmentLoop, "run_for_company", department)
    monkeypatch.setattr(SalesAutomationService, "run_once", global_enrollment)
    monkeypatch.setattr(InitiativeRunner, "run_for_company", missions)
    return state


def test_tick_processes_only_the_requested_company_replies_then_sales(scoped_worker):
    result = worker.run_tick("a")
    assert result["status"] == "ok"
    assert scoped_worker["calls"] == [("replies", "a", {"buyer@example.com": "lead"}),
                                      ("department", "a", "Sales"), ("missions", "a", "Sales", 1)]
    assert result["direct_daily_email_cap"] == 10


@pytest.mark.parametrize("paused", ["monitoring", "delivery"])
def test_tick_does_no_work_after_the_saved_authorization_is_paused(scoped_worker, paused):
    if paused == "monitoring":
        scoped_worker["monitoring"] = False
    else:
        scoped_worker["company"]["guardrails"]["sales_delivery"]["enabled"] = False
    assert worker.run_tick("a")["status"] == "paused"
    assert not scoped_worker["calls"]


def test_tick_rejects_wrong_company_before_running_any_work(scoped_worker):
    with pytest.raises(ValueError, match="Exact saved workspace"):
        worker.run_tick("another")
    scoped_worker["company"]["name"] = "Another workspace"
    with pytest.raises(ValueError, match="name"):
        worker.run_tick("a")
    assert not scoped_worker["calls"]


def test_reply_failure_is_visible_and_does_not_disable_the_sales_pass(scoped_worker):
    scoped_worker["reply_error"] = True
    result = worker.run_tick("a")
    assert result["status"] == "failed" and result["errors"]
    assert ("department", "a", "Sales") in scoped_worker["calls"]


def test_nighttime_poll_and_replies_do_not_start_cold_standing_work(scoped_worker, monkeypatch):
    night = datetime(2026, 10, 10, 17, 20, tzinfo=timezone.utc)  # 22:50 in company timezone
    monkeypatch.setattr(worker, "current_time", lambda: night)
    polled = []
    monkeypatch.setattr(worker, "poll_business_replies", lambda company, addresses:
                        (polled.append(company["id"]) or {"stored": 1}, addresses))
    result = worker.run_tick("a")
    assert polled == ["a"]
    assert scoped_worker["calls"] == [("replies", "a", {"buyer@example.com": "lead"})]
    assert result["outcomes"]["sales_department"] == {"outside_working_hours": 1}
    assert result["outcomes"]["sales_missions"] == {"outside_working_hours": 1}


def test_explicit_marketing_flag_runs_only_exact_selected_departments_and_bounded_missions(scoped_worker):
    result = worker.run_tick("a", include_marketing=True)
    assert result["selected_departments"] == ["Sales", "Marketing"]
    assert scoped_worker["calls"] == [("replies", "a", {"buyer@example.com": "lead"}),
        ("department", "a", "Sales"), ("missions", "a", "Sales", 1),
        ("department", "a", "Marketing"), ("missions", "a", "Marketing", 1)]


def test_marketing_flag_never_runs_marketing_at_night(scoped_worker, monkeypatch):
    monkeypatch.setattr(worker, "current_time", lambda: datetime(2026, 10, 10, 17, 20, tzinfo=timezone.utc))
    result = worker.run_tick("a", include_marketing=True)
    assert not any("Marketing" in call for call in scoped_worker["calls"])
    assert not any(call[0] == "missions" for call in scoped_worker["calls"])
    assert result["outcomes"]["sales_missions"] == {"outside_working_hours": 1}
    assert result["outcomes"]["marketing_department"] == {"outside_working_hours": 1}
    assert result["outcomes"]["marketing_missions"] == {"outside_working_hours": 1}


@pytest.mark.parametrize("change", [{"status": "paused"}, {"is_temporary": True}])
def test_marketing_flag_preserves_inactive_department_rules(scoped_worker, change):
    scoped_worker["departments"][1].update(change)
    result = worker.run_tick("a", include_marketing=True)
    assert not any("Marketing" in call for call in scoped_worker["calls"])
    assert result["outcomes"]["marketing_missions"] == {"paused": 1}


def test_worker_address_read_filters_company_and_excludes_internal_fixtures(monkeypatch):
    from app.db import client
    queried = []
    rows = [{"id": "buyer", "company_id": "a", "email": "Buyer@example.com"},
        {"id": "other", "company_id": "b", "email": "another@example.com"},
        {"id": "fixture", "company_id": "a", "email": "owner@example.com", "source_detail": "sales-direct-self-test:old"}]
    class Query:
        def select(self, *args): return self
        def eq(self, key, value):
            queried.append((key, value))
            self.rows = [row for row in rows if row.get(key) == value]
            return self
        @property
        def not_(self): return self
        def is_(self, *args): return self
        def limit(self, *args): return self
        def execute(self): return SimpleNamespace(data=self.rows)
    monkeypatch.setattr(client, "supabase", SimpleNamespace(table=lambda name: Query()))
    assert worker.lead_addresses("a") == {"buyer@example.com": "buyer"}
    assert queried == [("company_id", "a")]


def test_company_lock_rejects_a_second_worker_and_is_reusable_after_exit(tmp_path):
    path = tmp_path / "company-a" / "worker.lock"
    with worker.single_instance(path) as first:
        assert first
        with worker.single_instance(path) as duplicate:
            assert duplicate is False
    with worker.single_instance(path) as after_exit:
        assert after_exit


def test_bounded_worker_persists_tick_outcomes_and_stops_without_repeating_work(monkeypatch, tmp_path):
    calls = []
    waits = []
    def tick(cid, **kwargs):
        calls.append((cid, kwargs))
        return {"status": "ok", "completed_at": NOW.isoformat(), "outcomes": {"sales_department": {"remembered": 1}}, "errors": []}
    class Event:
        def is_set(self): return False
        def wait(self, delay): waits.append(delay)
    monkeypatch.setattr(worker, "run_tick", tick)
    status = tmp_path / "status.json"
    report = worker.run_worker("a", status, interval_seconds=1800, max_ticks=2, stop_event=Event())
    assert calls == [("a", {"expected_company_name": "Agentra", "include_marketing": False})] * 2
    assert waits == [1800]
    assert report["status"] == "stopped" and report["tick_count"] == 2
    assert report["next_tick_at"] is None and len(report["recent_ticks"]) == 2
    assert json.loads(status.read_text(encoding="utf-8")) == report


def test_direct_first_email_and_followup_use_bounded_delivery_with_the_actual_purpose(monkeypatch):
    from app.agents import registry
    from app.repositories.agent_repository import AgentRepository
    from app.services.company.initiative_runner import InitiativeRunner
    from app.services.outreach import sales_delivery_service
    sent, calls = [], []
    company = {"id": "a", "guardrails": {"sales_delivery": {"enabled": True}}}
    writer = {"id": "casey", "role": SALES.outreach_role, "name": "Casey"}
    monkeypatch.setattr(AgentRepository, "get_by_department", lambda self, did: [writer])
    monkeypatch.setattr(DepartmentLoop, "_sender", staticmethod(lambda c: "Rahul Mittal, Agentra"))
    monkeypatch.setattr(DepartmentLoop, "_specialist", lambda *a: pytest.fail("Direct standing email opened an unbounded agent run"))
    monkeypatch.setattr(InitiativeRunner, "_approvals_since", staticmethod(lambda *a: []))
    monkeypatch.setattr(sales_delivery_service, "delivery_receipts", lambda *a, **k: list(sent))
    class Writer:
        def emit(self, kind, lead, company, research, sender, purpose):
            calls.append((kind, lead["id"], purpose, sender))
            sent.append({"type": "outreach_email", "status": "sent", "payload": {"lead_id": lead["id"], "execution_result": {"status": "sent"}}})
            return {"status": "sent"}
        def deliver_first_contact(self, lead, company, research, sender, *, purpose=""):
            return self.emit("first", lead, company, research, sender, purpose)
        def deliver_followup(self, lead, company, research, sender, *, purpose=""):
            return self.emit("followup", lead, company, research, sender, purpose)
    monkeypatch.setattr(registry, "agent_for", lambda *a: Writer())
    found = [{"id": "buyer", "company": "Buyer", "email": "buyer@example.com"}]
    why, ask = "Actual owner request: invite interested buyers", "Ask whether a product demo would be useful"
    for email in ("first email", "follow-up"):
        sent.clear()
        result = DepartmentLoop()._play(company, {"id": "sales", "name": "Sales"}, SALES, found,
            ["buyer"], why, ask, email=email)
        assert result["status"] == "done" and result["queued"] == ["buyer"]
    assert [row[0] for row in calls] == ["first", "followup"]
    assert all(row[2] == why + "\n\n" + ask for row in calls)
    assert all(row[3] == "Rahul Mittal, Agentra" for row in calls)
