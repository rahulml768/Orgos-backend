from datetime import datetime, timedelta, timezone

import pytest

from app.services.departments.weekly import WeeklyReview
from app.services.departments.charters import SALES
from app.services.departments.sales_reporting import backlog_text, publish_backlog

NOW = datetime(2026, 10, 5, 6, tzinfo=timezone.utc)


@pytest.fixture
def queue(monkeypatch):
    company = {"id": "co", "timezone": "Asia/Calcutta", "guardrails": {"sales_delivery": {
        "enabled": True, "resume_requested_at": (NOW-timedelta(seconds=1)).isoformat()}}}
    dept = {"id": "dept", "name": "Sales"}
    lead = {"id": "buyer", "company_name": "Buyer", "status": "researched",
            "qualification": {"sales_work": {"next_review_at": (NOW+timedelta(days=1)).isoformat()}}}
    state = {"last": {"id": "old", "created_at": (NOW-timedelta(hours=1)).isoformat(), "payload": {}},
             "work": [], "reports": [], "report_error": False}
    class Store:
        def latest(self, *a): return state["last"]
        def record(self, row):
            state["last"] = {"id": "signal", "created_at": NOW.isoformat(), **row}
            return state["last"]
        def amend(self, sid, cid, fields): state["last"].update(fields)
        def set_outcome(self, sid, cid, outcome, note): state["last"]["outcome"] = outcome
    monkeypatch.setattr("app.repositories.department_signal_repository.DepartmentSignalRepository", Store)
    monkeypatch.setattr("app.repositories.lead_repository.LeadRepository.list_for_company", lambda *a, **k: [
        lead, {"id": "test", "status": "researched", "source_detail": "sales-direct-self-test:fixture"},
        {"id": "stopped", "status": "researched", "do_not_contact": True}])
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda *a: [{"role": "sales_director", "name": "Dana"}])
    def work(self, *a, **k):
        state["work"].append(k["existing"])
        return {"approached": ["buyer"], "play": {"status": "blocked", "why": "Contact missing"}}
    def report(*a):
        state["reports"].append(a)
        if state["report_error"]:
            raise RuntimeError("Chat temporarily unavailable")
        return {"session_id": "chat", "message_id": "message"}
    monkeypatch.setattr(WeeklyReview, "_prospect", work)
    monkeypatch.setattr("app.services.departments.sales_reporting.publish_backlog", report)
    return WeeklyReview(None), company, dept, state


def test_owner_retry_is_picked_once_without_changing_old_audit_times(queue):
    review, company, dept, state = queue
    assert review.resume_prospects(company, dept, SALES, {}, NOW) == "prospects_blocked"
    assert [l["id"] for l in state["work"][0]] == ["buyer"]
    assert state["last"]["payload"]["trigger"] == "owner_retry"
    assert state["last"]["payload"]["chat"]["session_id"] == "chat"
    assert review.resume_prospects(company, dept, SALES, {}, NOW+timedelta(minutes=30)) is None
    assert len(state["work"]) == len(state["reports"]) == 1


@pytest.mark.parametrize("age", [timedelta(days=2), timedelta(seconds=-10)])
def test_stale_or_future_requests_do_not_bypass_cooldown(queue, age):
    review, company, dept, state = queue
    company["guardrails"]["sales_delivery"]["resume_requested_at"] = (NOW-age).isoformat()
    assert review.resume_prospects(company, dept, SALES, {}, NOW) is None
    assert not state["work"]


def test_chat_failure_retries_only_reporting_not_the_email_work(queue):
    review, company, dept, state = queue
    state["report_error"] = True
    assert review.resume_prospects(company, dept, SALES, {}, NOW) == "prospects_blocked"
    assert state["last"]["payload"]["report_status"] == "pending"
    state["report_error"] = False
    assert review.resume_prospects(company, dept, SALES, {}, NOW+timedelta(minutes=1)) is None
    assert state["last"]["payload"]["report_status"] == "posted"
    assert len(state["work"]) == 1 and len(state["reports"]) == 2


def test_paused_sales_never_executes_an_owner_retry(queue):
    review, company, dept, state = queue
    company["guardrails"]["sales_delivery"]["enabled"] = False
    assert review.resume_prospects(company, dept, SALES, {}, NOW) is None
    assert not state["work"]


def test_selected_owner_retry_does_not_pick_unrelated_or_suppressed_rows(queue):
    review, company, dept, state = queue
    company["guardrails"]["sales_delivery"]["resume_lead_ids"] = ["test", "stopped", "another-workspace"]
    assert review.resume_prospects(company, dept, SALES, {}, NOW) is None
    assert not state["work"]
    company["guardrails"]["sales_delivery"]["resume_lead_ids"] = ["buyer"]
    assert review.resume_prospects(company, dept, SALES, {}, NOW) == "prospects_blocked"
    assert [l["id"] for l in state["work"][0]] == ["buyer"]


def test_backlog_report_reuses_alex_thread_and_cannot_post_twice(monkeypatch):
    messages, touched, looked_up = {}, [], []
    class Messages:
        def get_by_id(self, mid): return messages.get(mid)
        def create(self, row):
            assert row["id"] not in messages
            messages[row["id"]] = row
            return row
    class Sessions:
        def find_by_external_ref(self, cid, ref):
            looked_up.append((cid, ref))
            return {"id": "existing-alex-chat"}
        def touch(self, sid): touched.append(sid)
    monkeypatch.setattr("app.repositories.chat_repository.ChatMessageRepository", Messages)
    monkeypatch.setattr("app.repositories.chat_repository.ChatSessionRepository", Sessions)
    monkeypatch.setattr("app.repositories.lead_repository.LeadRepository.list_for_company", lambda *a, **k: [
        {"id": "buyer", "company_name": "Buyer", "qualification": {"sales_work": {
            "state": "contact_missing", "owner": "sales_development_rep", "reason": "No usable email"}}}])
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department", lambda *a: [
        {"role": "sales_development_rep", "name": "Jordan"}])
    result = {"approached": ["buyer"], "play": {"status": "blocked", "approvals": [
        {"status": "approved"}, {"status": "sent"}]}}
    args = ({"id": "co"}, {"id": "dept", "name": "Sales"}, {"name": "Dana"}, "signal", result)
    first = publish_backlog(*args)
    assert publish_backlog(*args) == first
    assert len(messages) == len(touched) == len(looked_up) == 1
    row = next(iter(messages.values()))
    assert row["session_id"] == "existing-alex-chat" and row["role"] == "assistant"
    assert row["metadata"]["department_signal_id"] == "signal"
    assert "next move: Jordan" in row["content"] and "Confirmed emails sent in this pass: 1" in row["content"]
    assert looked_up == [("co", "department_report:dept")]


def test_failed_work_reports_unknown_send_count_instead_of_false_zero():
    text = backlog_text({"name": "Dana"}, {"error": "Interrupted"}, [])
    assert "not reconciled" in text and "Work failed: Interrupted" in text
