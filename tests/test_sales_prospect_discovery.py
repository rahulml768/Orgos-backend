from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.services.departments.charters import SALES
from app.services.departments.prospect_discovery import ProspectDiscovery
from app.repositories.department_signal_repository import DepartmentSignalRepository, SignalStoreMissing

NOW = datetime(2026, 10, 5, 6, tzinfo=timezone.utc)


@pytest.fixture
def discovery(monkeypatch):
    company = {"id": "co", "timezone": "Asia/Calcutta", "guardrails": {"sales_delivery": {
        "enabled": True, "buyer_segment": "B2B SaaS companies"}}}
    state = {"last": None, "leads": [], "rows": []}
    class Store:
        def latest(self, *a): return state["last"]
        def record(self, row):
            state["last"] = {**row, "created_at": NOW.isoformat()}
            state["rows"].append(row)
            return state["last"]
        def amend(self, sid, cid, fields): state["last"].update(fields)
        def set_outcome(self, sid, cid, outcome, note): state["last"]["outcome"] = outcome
    monkeypatch.setattr("app.repositories.department_signal_repository.DepartmentSignalRepository", Store)
    monkeypatch.setattr("app.repositories.lead_repository.LeadRepository.list_for_company",
                        lambda *a, **kw: state["leads"])
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda *a: [{"role": "sales_director", "name": "Dana"}])
    weekly = MagicMock()
    weekly._prospect.return_value = {"new": 3, "approached": ["a"], "play": {"status": "done"}}
    return ProspectDiscovery(weekly), weekly, company, {"id": "dept", "name": "Sales"}, state


def run(setup, now=NOW, guards=None):
    service, _, co, dept, _ = setup
    return service.run(co, dept, SALES, guards or {}, now)


def test_deferred_and_unreachable_records_allow_daily_discovery(discovery):
    service, weekly, company, dept, state = discovery
    state["leads"] = [{"id": "missing", "status": "researched"},
        {"id": "deferred", "status": "researched", "email": "buyer@example.com",
         "qualification": {"sales_work": {"state": "fit_deferred"}}}]
    assert run(discovery) == "discovery_done"
    wanted = weekly._prospect.call_args.args[4]
    assert wanted["segment"] == "B2B SaaS companies" and wanted["how_many"] == 3
    weekly._publish_backlog.assert_called_once()
    assert run(discovery, NOW+timedelta(minutes=30)) is None
    assert weekly._prospect.call_count == 1


def test_ready_contacts_prevent_unnecessary_search(discovery):
    discovery[4]["leads"] = [{"id": str(i), "status": "researched", "email": f"buyer{i}@example.com"}
                              for i in range(3)]
    assert run(discovery) is None
    discovery[1]._prospect.assert_not_called()


def test_test_leads_and_optouts_do_not_fill_customer_coverage(discovery):
    discovery[4]["leads"] = [{"id": str(i), "status": "researched", "email": "test@example.com",
                              "source_detail": "self-test:fixture"} for i in range(3)]
    discovery[4]["leads"].append({"id": "stopped", "status": "researched", "email": "stop@example.com",
                                 "do_not_contact": True})
    assert run(discovery) == "discovery_done"


def test_weekly_budget_caps_refill_and_stops_when_exhausted(discovery):
    discovery[4]["leads"] = [{"id": str(i), "source_detail": "lead list: B2B SaaS",
                              "captured_at": NOW.isoformat()} for i in range(14)]
    assert run(discovery) == "discovery_done"
    assert discovery[1]._prospect.call_args.args[4]["how_many"] == 1
    discovery[4]["last"] = None
    discovery[4]["leads"].append(discovery[4]["leads"][0])
    assert run(discovery) is None


@pytest.mark.parametrize("enabled,hour", [(False, 6), (True, 0)])
def test_paused_or_offhours_discovery_never_sends(discovery, enabled, hour):
    discovery[2]["guardrails"]["sales_delivery"]["enabled"] = enabled
    assert run(discovery, NOW.replace(hour=hour)) is None
    discovery[1]._prospect.assert_not_called()


def test_missing_segment_is_held_when_director_cannot_ground_it(discovery):
    del discovery[2]["guardrails"]["sales_delivery"]["buyer_segment"]
    discovery[1]._decide.return_value = {}
    assert run(discovery) == "discovery_failed"
    discovery[1]._prospect.assert_not_called()
    assert discovery[4]["last"]["payload"]["report_status"] == "pending"


def test_pending_chat_is_retried_without_replaying_discovery(discovery):
    discovery[4]["last"] = {"id": "previous", "created_at": NOW.isoformat(),
                             "payload": {"report_status": "pending"}}
    assert run(discovery) is None
    discovery[1]._publish_backlog.assert_called_once()
    discovery[1]._prospect.assert_not_called()


def test_pausing_delivery_still_reconciles_pending_alex_report(discovery):
    discovery[2]["guardrails"]["sales_delivery"]["enabled"] = False
    test_pending_chat_is_retried_without_replaying_discovery(discovery)


def test_duplicate_claim_prevents_a_second_employee_pass(discovery, monkeypatch):
    class Duplicate(Exception):
        code = "23505"
    class Store:
        def latest(self, *a): return None
        def record(self, row): raise Duplicate()
    monkeypatch.setattr("app.repositories.department_signal_repository.DepartmentSignalRepository", Store)
    assert run(discovery) == "discovery_claimed"
    discovery[1]._prospect.assert_not_called()


def test_signal_duplicate_keeps_database_error_code():
    store = DepartmentSignalRepository.__new__(DepartmentSignalRepository)
    query = MagicMock()
    error = RuntimeError('duplicate key violates department_signals_pkey')
    error.code = "23505"
    query.execute.side_effect = error
    with pytest.raises(RuntimeError) as caught:
        store._run(query)
    assert caught.value is error and not isinstance(caught.value, SignalStoreMissing)


def test_discovery_outcomes_are_first_emails_in_later_alex_reports():
    from app.services.departments.loop import results_of, results_line
    row = {"id": "discovery", "department": "Sales", "kind": "SALES_PROSPECT_DISCOVERY",
           "created_at": NOW.isoformat(), "acted_on": ["buyer"],
           "payload": {"found": [{"id": "buyer", "company": "Buyer", "status": "researched"}]}}
    result = results_of(row, {"buyer": {"status": "contacted"}}, [{"type": "outreach_email",
        "status": "sent", "created_at": NOW.isoformat(), "payload": {"lead_id": "buyer"}}])
    assert "first emails 1 sent" in results_line(result)
    assert "follow-ups" not in results_line(result)
