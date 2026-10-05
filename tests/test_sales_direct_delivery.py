"""Direct delivery claims, suppression, concurrency and reply handling."""
from datetime import datetime, timedelta, timezone
from threading import Event, Lock, Thread
from types import SimpleNamespace

import pytest

from app.services.outreach.sales_delivery_service import SalesDeliveryService
from app.services.workflow.approval_service import ApprovalService


class Database:
    def __init__(self):
        self.rows = {"messages": [], "conversations": [], "sales_events": [],
                     "sales_enrollments": [], "sales_automation": [], "companies": []}
        self.lock = Lock()

    def table(self, name):
        return Query(self, name)


class Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.filters, self.mode, self.fields = [], "select", None

    def select(self, *args): return self
    def eq(self, k, v):
        self.filters.append(lambda r: r.get(k) == v)
        return self
    def in_(self, k, values):
        self.filters.append(lambda r: r.get(k) in values)
        return self
    def gte(self, k, v):
        self.filters.append(lambda r: str(r.get(k) or "") >= v)
        return self
    def lte(self, k, v):
        self.filters.append(lambda r: str(r.get(k) or "") <= v)
        return self
    @property
    def not_(self): return self
    def is_(self, k, v):
        self.filters.append(lambda r: r.get(k) is not None)
        return self
    def order(self, k, desc=False):
        self.ordering = k, desc
        return self
    def limit(self, n):
        self.maximum = n
        return self
    def insert(self, fields):
        self.mode, self.fields = "insert", fields
        return self
    def update(self, fields):
        self.mode, self.fields = "update", fields
        return self
    def delete(self):
        self.mode = "delete"
        return self
    def execute(self):
        with self.db.lock:
            rows = self.db.rows[self.name]
            if self.mode == "insert":
                if any(r.get("company_id") == self.fields.get("company_id") and
                       r.get("provider") == self.fields.get("provider") and
                       r.get("provider_event_id") == self.fields.get("provider_event_id") for r in rows):
                    raise ValueError("duplicate unique provider reference")
                result = {"id": str(len(rows) + 1), "created_at": datetime.now(timezone.utc).isoformat(), **self.fields}
                rows.append(result)
                return SimpleNamespace(data=[result.copy()])
            selected = [r for r in rows if all(f(r) for f in self.filters)]
            if self.mode == "update":
                for r in selected: r.update(self.fields)
            if self.mode == "delete":
                self.db.rows[self.name] = [r for r in rows if r not in selected]
            if hasattr(self, "ordering"):
                k, desc = self.ordering
                selected = sorted(selected, key=lambda r: str(r.get(k) or ""), reverse=desc)
            return SimpleNamespace(data=[r.copy() for r in selected[:getattr(self, "maximum", 500)]])


@pytest.fixture
def delivery(monkeypatch):
    service = SalesDeliveryService.__new__(SalesDeliveryService)
    service.company_id, service.db = "co", Database()
    service.policy = {"enabled": True, "sender_email": "owner@example.com", "max_daily_emails": 2}
    state = {"calls": [], "lead": {"id": "lead", "email": "buyer@example.com", "status": "researched"},
             "refusal": None, "connected": True, "result": {"status": "sent", "tracking_warnings": []}}
    monkeypatch.setattr(ApprovalService, "_outreach_lead", staticmethod(
        lambda *a: (state["lead"], state["refusal"])))
    monkeypatch.setattr("app.repositories.integration_repository.IntegrationRepository.find_by_address",
                        lambda *a: {"status": "connected", "account_ref": "selected"} if state["connected"] else None)

    def execute(self, payload):
        state["calls"].append(payload)
        if state["result"]["status"] == "sent" and not state.get("tracking_failed"):
            service.db.rows["messages"].append({"id": "sent-" + str(len(state["calls"])),
                "company_id": "co", "lead_id": state["lead"]["id"], "direction": "outbound",
                "sent_at": datetime.now(timezone.utc).isoformat()})
        return dict(state["result"])
    monkeypatch.setattr(ApprovalService, "_execute_outreach_email", execute)
    monkeypatch.setattr(ApprovalService, "_record_inbound_send", staticmethod(lambda *a: None))
    return service, state


def send(service, **kwargs):
    return service.send({"lead_id": "lead", "to": "buyer@example.com", "subject": "Hello", "body": "A question"}, **kwargs)


def test_direct_send_and_repeat_do_not_create_a_draft_or_send_twice(delivery):
    service, state = delivery
    assert send(service)["status"] == "sent"
    assert send(service)["status"] == "already_contacted"
    assert len(state["calls"]) == 1
    assert state["calls"][0]["account_ref"] == "selected"
    assert state["calls"][0]["delivery_id"]


@pytest.mark.parametrize("change", ["disabled", "disconnected", "suppressed", "unknown_lead"])
def test_permission_connection_and_live_lead_status_are_required(delivery, change):
    service, state = delivery
    if change == "disabled": service.policy["enabled"] = False
    if change == "disconnected": state["connected"] = False
    if change == "suppressed": state["refusal"] = "Opt-out"
    if change == "unknown_lead": state["lead"] = None
    assert send(service)["status"] == "not_sent"
    assert not state["calls"]


def test_send_failure_and_tracking_failure_never_replay_the_same_delivery(delivery):
    service, state = delivery
    state["result"] = {"status": "not_sent", "message": "Disconnected"}
    assert send(service)["status"] == "not_sent"
    assert send(service)["duplicate"]
    assert len(state["calls"]) == 1
    service.db.rows["sales_events"].clear()
    state.update(result={"status": "sent", "tracking_warnings": ["record unavailable"]}, tracking_failed=True)
    assert send(service)["status"] == "sent"
    assert send(service)["duplicate"]
    assert len(state["calls"]) == 2


def test_concurrent_workers_claim_one_delivery(delivery, monkeypatch):
    service, state = delivery
    started, release = Event(), Event()
    def execute(self, payload):
        state["calls"].append(payload)
        started.set()
        assert release.wait(5)
        return {"status": "sent"}
    monkeypatch.setattr(ApprovalService, "_execute_outreach_email", execute)
    results = []
    worker = Thread(target=lambda: results.append(send(service)))
    worker.start()
    assert started.wait(5)
    assert send(service)["status"] == "delivery_uncertain"
    release.set()
    worker.join(5)
    assert len(state["calls"]) == 1 and results[0]["status"] == "sent"


def test_daily_slots_and_reply_deduplication(delivery):
    service, state = delivery
    assert send(service, reply_id="reply-1")["status"] == "sent"
    assert send(service, reply_id="reply-1")["duplicate"]
    assert send(service, reply_id="reply-2")["status"] == "sent"
    assert send(service, reply_id="reply-3")["status"] == "not_sent"
    assert len(state["calls"]) == 2


def test_an_existing_sequence_prevents_a_second_outreach_route(delivery):
    service, state = delivery
    service.db.rows["sales_enrollments"].append({"id": "enrollment", "company_id": "co",
                                               "lead_id": "lead", "status": "pending"})
    assert send(service)["status"] == "not_sent" and not state["calls"]


def test_followup_stops_when_mailbox_cannot_be_read_or_reply_arrives(delivery, monkeypatch):
    service, state = delivery
    service.db.rows["messages"].append({"id": "old", "company_id": "co", "lead_id": "lead",
        "direction": "outbound", "sent_at": (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()})
    from app.services.integrations.integration_action_service import IntegrationActionService
    mailbox = {"success": False}
    async def read(*a, **k): return mailbox
    monkeypatch.setattr(IntegrationActionService, "execute", read)
    assert send(service)["status"] == "not_sent"
    mailbox.update(success=True, data={"messages": [{"sender": "buyer@example.com", "body": "stop emailing"}]})
    recorded = []
    monkeypatch.setattr("app.services.outreach.sales_automation_service.SalesAutomationService._record_response",
                        lambda self, job, lead, message: recorded.append(message))
    assert send(service)["status"] == "reply_received"
    assert recorded and not state["calls"]


def test_sales_reply_sends_without_approval_and_unknown_prices_are_held(delivery, monkeypatch):
    service, state = delivery
    from app.services.departments.lead_replies import SalesReplyWriter
    monkeypatch.setattr("app.services.outreach.sales_delivery_service.SalesDeliveryService", lambda cid: service)
    writer = SalesReplyWriter(state["lead"], "", "sales", "Dana")
    writer._thread_id = lambda row: "thread"
    writer._write = lambda row: {"answers": True, "subject": "Re: Hello", "body": "Known facts", "unknowns": ""}
    saved = []
    writer._save = lambda eid, fields: saved.append(fields) or fields
    row = {"id": "inbound-1", "company_id": "co", "original_from": "buyer@example.com"}
    result = writer.draft(row)
    assert result["draft_status"] == "sent" and result["approval_id"] is None
    assert len(state["calls"]) == 1
    writer._write = lambda row: {"answers": True, "subject": "Pricing", "body": "Unknown", "unknowns": "price"}
    assert writer.draft({**row, "id": "inbound-2"})["draft_status"] == "needs_you"
    assert len(state["calls"]) == 1


def test_failed_delivery_is_not_coverage():
    from app.services.departments.loop import uncovered
    assert uncovered(["lead"], [{"type": "outreach_email", "status": "send failed",
                                "payload": {"lead_id": "lead"}}]) == ["lead"]


def test_saved_prospects_resume_once_per_day_without_waiting_for_monday(monkeypatch):
    from app.services.departments.weekly import WeeklyReview
    from app.services.departments.charters import SALES
    now = datetime(2026, 10, 6, 5, tzinfo=timezone.utc)  # Tuesday, 10:30 in India.
    company = {"id": "co", "timezone": "Asia/Calcutta", "guardrails": {"sales_delivery": {"enabled": True}}}
    dept = {"id": "sales", "name": "Sales"}
    rows = [{"id": "candidate", "company_name": "SaaS buyer", "status": "researched"},
            {"id": "stopped", "status": "researched", "do_not_contact": True},
            {"id": "test", "status": "researched", "source_detail": "sales-direct-self-test:fixture"}]
    monkeypatch.setattr("app.repositories.lead_repository.LeadRepository.list_for_company", lambda *a, **k: rows)
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda *a: [{"role": "sales_director", "name": "Dana"}])
    state = {"last": None, "worked": [], "outcome": None, "reports": []}
    def report(company, dept, director, signal_id, result):
        state["reports"].append(result)
        return {"session_id": "chat", "message_id": "message"}
    monkeypatch.setattr("app.services.departments.sales_reporting.publish_backlog", report)
    class Store:
        def latest(self, *a): return state["last"]
        def record(self, row):
            assert "department_id" not in row
            state["last"] = {"id": "signal", "created_at": now.isoformat(), **row}
            return state["last"]
        def set_outcome(self, *a): state["outcome"] = a[2]
        def amend(self, sid, cid, fields): state["last"].update(fields)
    monkeypatch.setattr("app.repositories.department_signal_repository.DepartmentSignalRepository", Store)
    def approach(self, *a, **k):
        state["worked"].extend(k["existing"])
        return {"approached": ["candidate"], "play": {"status": "done"}}
    monkeypatch.setattr(WeeklyReview, "_prospect", approach)
    review = WeeklyReview(None)
    assert review.resume_prospects(company, dept, SALES, {}, now) == "prospects_done"
    assert review.resume_prospects(company, dept, SALES, {}, now + timedelta(minutes=30)) is None
    assert [r["id"] for r in state["worked"]] == ["candidate"] and state["outcome"] == "done"
    assert len(state["reports"]) == 1
    assert state["last"]["payload"]["report_status"] == "posted"


def test_pause_disables_both_sales_modes_preserving_other_guardrails():
    from app.services.outreach.sales_automation_service import SalesAutomationService
    service = SalesAutomationService.__new__(SalesAutomationService)
    service._db, service._table = Database(), "sales_automation"
    service._db.rows["companies"] = [{"id": "co", "guardrails": {
        "monitoring_enabled": True, "sales_delivery": {
            "enabled": True, "sender_email": "owner@example.com", "max_daily_emails": 10}}}]
    service._db.rows["sales_automation"] = [{"company_id": "co", "enabled": True, "provider": "gmail"}]
    service.find_one = lambda **kwargs: service._db.rows["sales_automation"][0]
    assert service.status("co")["direct_enabled"] is True
    result = service.configure("co", {"enabled": False})
    status = service.status("co")
    assert result["enabled"] is False
    assert status["direct_enabled"] is False and status["inbound_enabled"] is False
    assert status["direct_delivery"]["sender_email"] == "owner@example.com"
    assert status["direct_delivery"]["max_daily_emails"] == 10
    assert service._db.rows["companies"][0]["guardrails"]["monitoring_enabled"] is True


def test_pause_fails_visibly_when_company_policy_cannot_be_read():
    from app.services.outreach.sales_automation_service import SalesAutomationService
    service = SalesAutomationService.__new__(SalesAutomationService)
    service._db, service._table = Database(), "sales_automation"
    with pytest.raises(RuntimeError, match="company policy could not be read"):
        service.configure("missing", {"enabled": False})


def test_internal_email_description_is_outside_the_product_claim_check(monkeypatch):
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    casey = OutreachSpecialist.__new__(OutreachSpecialist)
    casey._grounded_context = lambda *a, **k: "Zavorik coordinates Marketing and Sales employees"
    casey._read_this_run = lambda: ""
    text = '{"claims":[{"sentence":"This is an internal email delivery test.","asserts":"email delivery",' \
           '"scope":"this_email","treats_it_as":"states"}]}'
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))]))
    assert casey._unsupported_product_claims("Test", "This is an internal email delivery test.") == []
    assert casey._claim_check_failed is False


def test_public_general_inbox_must_be_a_business_contact():
    from app.services.departments.weekly import WeeklyReview
    lead = {"id": "buyer", "email": None}
    class Leads:
        def list_for_company(self, *a, **k): return [lead]
        def update(self, lid, cid, fields):
            lead.update(fields)
            return lead
    source = "https://buyer.example/contact"
    looked = {"company_addresses": [["", "privacy@buyer.example", source],
                                     ["", "support@buyer.example", source],
                                     ["", "sales@buyer.example", source]]}
    assert WeeklyReview._use_general_inbox(Leads(), "co", "buyer", {"domain": "buyer.example"}, looked)
    assert lead["email"] == "sales@buyer.example"
