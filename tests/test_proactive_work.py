"""Evidence -> durable solution -> founder conversation, without outbound tools."""
import copy
import json
from types import SimpleNamespace

import pytest

from app.services.company import proactive_work_service as work


COMPANY = {"id": "company-a", "name": "Orgos"}
SOLUTION = {
    "status": "ready", "title": "RLS remediation proposal",
    "summary": "Prepared a remediation proposal with checks and rollback steps.",
    "markdown": "## Proposed remediation\n" + (
        "The email reports missing access policies. Confirm the affected tables using "
        "the provider dashboard. The current schema is unavailable, so identifiers in "
        "the example must be replaced after verification. Test authorized and unauthorized "
        "access in staging before applying a change. Preserve existing policies for rollback.\n"
    ) * 2,
}


class Query:
    def __init__(self, db, table):
        self.db, self.table_name, self.filters = db, table, {}
        self.values = None

    def select(self, *_args): return self
    def order(self, *_args, **_kw): return self
    def limit(self, *_args): return self
    def gte(self, *_args): return self
    def eq(self, key, value):
        self.filters[key] = value
        return self

    def in_(self, key, values):
        self.filters[key] = values
        return self

    def upsert(self, row, **kwargs):
        assert kwargs["ignore_duplicates"] is True
        assert kwargs["on_conflict"] == "company_id,source_key"
        key = (row["company_id"], row["source_key"])
        if key not in self.db.jobs:
            self.db.jobs[key] = {"id": str(len(self.db.jobs)), "status": "pending",
                                 "attempts": 0, "delivery_attempts": 0, **copy.deepcopy(row)}
        return self

    def update(self, values):
        self.values = values
        return self

    def execute(self):
        if self.table_name == "proactive_work":
            rows = [r for r in self.db.jobs.values()
                    if all(r.get(k) in v if isinstance(v, list) else r.get(k) == v
                           for k, v in self.filters.items())]
        else:
            rows = [r for r in self.db.tables.get(self.table_name, [])
                    if all(r.get(k) == v for k, v in self.filters.items())]
        if self.values:
            for row in rows:
                row.update(self.values)
        self.db.queries.append((self.table_name, dict(self.filters)))
        return SimpleNamespace(data=copy.deepcopy(rows))


class DB:
    def __init__(self):
        self.jobs, self.tables, self.queries = {}, {}, []

    def table(self, name): return Query(self, name)

    def rpc(self, name, args):
        assert name == "claim_proactive_work"
        rows = [r for r in self.jobs.values() if r["company_id"] == args["p_company_id"]]
        ready = next((r for r in rows if r["status"] == "ready"), None)
        chosen = ready or next((r for r in rows if r["status"] == "pending"), None)
        if chosen:
            chosen["status"] = "delivering" if ready else "researching"
            chosen["lease_token"] = f"lease-{chosen['id']}"
            chosen["delivery_attempts" if ready else "attempts"] += 1
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=[copy.deepcopy(chosen)] if chosen else []))


@pytest.fixture
def env(monkeypatch):
    db = DB()
    monkeypatch.setattr(work, "supabase", db)
    monkeypatch.setattr("app.services.company.guardrail_service.GuardrailService.get_guardrails",
                        lambda *_: {"monitoring_enabled": True})
    svc = work.ProactiveWorkService()
    monkeypatch.setattr(svc, "_mailbox_enabled", lambda *_: True)
    # A person wrote and is waiting: the gate lets it through. Its refusals are tested
    # in test_mail_work_gate.py.
    monkeypatch.setattr(svc, "_worth_preparing", lambda *_: (True, "person waiting", "person_waiting"))
    source = {"kind": "inbox", "key": "inbox:source", "id": "email-1",
              "title": "RLS warning", "content": "Provider reports missing RLS"}
    monkeypatch.setattr(svc, "_sources", lambda *_: [source])
    return svc, db


def test_saves_solution_before_delivery_and_does_not_research_twice(env, monkeypatch):
    svc, db = env
    research, deliveries = [], []
    monkeypatch.setattr(svc, "_research", lambda *a: research.append(a) or SOLUTION)

    def deliver(company, job):
        assert next(iter(db.jobs.values()))["markdown"] == SOLUTION["markdown"]
        deliveries.append(job)
        if len(deliveries) == 1:
            raise RuntimeError("delivery unavailable")
        svc._finish(job, {"status": "delivered"})
        return True

    monkeypatch.setattr(svc, "_deliver", deliver)
    first = svc.run_for_company(COMPANY["id"], company=COMPANY)
    assert first["prepared"] == 1 and first["failed"] == 1
    assert next(iter(db.jobs.values()))["status"] == "ready"
    assert svc.run_for_company(COMPANY["id"], company=COMPANY)["delivered"] == 1
    svc.run_for_company(COMPANY["id"], company=COMPANY)
    assert len(research) == 1 and len(deliveries) == 2 and len(db.jobs) == 1


def test_no_work_is_quiet_and_not_retried(env, monkeypatch):
    svc, db = env
    monkeypatch.setattr(svc, "_research", lambda *_: {"status": "no_work", "reason": "Another company"})
    monkeypatch.setattr(svc, "_deliver", lambda *_: pytest.fail("No work must not notify"))
    svc.run_for_company(COMPANY["id"], company=COMPANY)
    svc.run_for_company(COMPANY["id"], company=COMPANY)
    assert next(iter(db.jobs.values()))["status"] == "ignored"


def test_revoked_mailbox_access_stops_queued_work(env, monkeypatch):
    svc, db = env
    monkeypatch.setattr(svc, "_mailbox_enabled", lambda *_: False)
    monkeypatch.setattr(svc, "_research", lambda *_: pytest.fail("Consent revoked"))
    svc.run_for_company(COMPANY["id"], company=COMPANY)
    assert next(iter(db.jobs.values()))["status"] == "ignored"


def test_disabled_monitoring_never_enqueues_or_claims(env, monkeypatch):
    svc, db = env
    monkeypatch.setattr("app.services.company.guardrail_service.GuardrailService.get_guardrails",
                        lambda *_: {"monitoring_enabled": False})
    assert svc.run_for_company(COMPANY["id"], company=COMPANY)["skipped"]
    assert not db.jobs


def test_expired_worker_cannot_overwrite_new_owner(env):
    svc, db = env
    db.jobs[("company-a", "x")] = {"id": "j1", "company_id": "company-a",
                                   "lease_token": "new", "status": "researching"}
    assert not svc._finish({"id": "j1", "company_id": "company-a", "lease_token": "old"},
                           {"status": "ready"})
    assert next(iter(db.jobs.values()))["status"] == "researching"


def test_company_scope_cannot_be_overwritten_by_other_worker(env):
    svc, db = env
    db.jobs[("company-b", "x")] = {"id": "j1", "company_id": "company-b", "lease_token": "same"}
    assert not svc._finish({"id": "j1", "company_id": "company-a", "lease_token": "same"},
                           {"status": "ready"})
    assert svc.list_recent("company-a") == []


@pytest.mark.parametrize("result", [None, {}, {"status": "ready", "markdown": "I can help"},
                                   {**SOLUTION, "markdown": "Just an alert"}])
def test_incomplete_work_is_not_delivered(result):
    with pytest.raises(ValueError):
        work.ProactiveWorkService._validate(result)


def test_research_has_no_write_or_delegation_tools_and_requires_complete_json(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    captured = []

    def run(agent, company, history, user_message):
        captured.append(agent)
        assert "Provider reports missing RLS" in user_message
        assert agent._response_reminder("हिंदी")["content"] == work.WORK_PROMPT
        return json.dumps(SOLUTION), []

    monkeypatch.setattr(CeoAgent, "run", run)
    result = work.ProactiveWorkService._research(COMPANY, {"source": {"content": "Provider reports missing RLS"}})
    assert result == {key: value.strip() for key, value in SOLUTION.items()}
    agent = captured[0]
    assert agent._max_delegations == agent._max_autonomous_actions == 0
    assert not {"send_email", "write_deliverable", "prepare_tool_action", "delegate_to_specialist"} & agent._tools_override
    monkeypatch.setattr(CeoAgent, "run", lambda *_a, **_k: ('{"status":"ready","markdown":"unfinished', []))
    with pytest.raises(ValueError):
        work.ProactiveWorkService._research(COMPANY, {"source": {}})


def test_source_body_is_read_and_already_shown_mail_can_still_produce_work(env, monkeypatch):
    svc, db = env
    monkeypatch.setattr("app.services.company.proactive_service.ProactiveService._actionable_shelf", lambda *_: [])
    db.tables["inbound_emails"] = [{"id": "email-1", "company_id": "company-a", "source": "inbox",
        "attention": "surface", "shown_at": "yesterday", "subject": "RLS warning",
        "original_from": "provider@example.com", "raw": {"text_body": "Actual policy warning evidence"}}]
    sources = work.ProactiveWorkService._sources(svc, "company-a")
    assert sources[0]["content"] == "Actual policy warning evidence"
    db.tables["inbound_emails"][0]["id"] = "reimported"
    assert work.ProactiveWorkService._sources(svc, "company-a")[0]["key"] == sources[0]["key"]
    assert work.ProactiveWorkService._sources(svc, "company-b") == []


def test_report_source_works_without_mailbox_consent(env, monkeypatch):
    svc, db = env
    monkeypatch.setattr(svc, "_mailbox_enabled", lambda *_: False)
    monkeypatch.setattr("app.services.company.proactive_service.ProactiveService._actionable_shelf",
                        lambda *_: [{"report_id": "audit-1"}])
    monkeypatch.setattr("app.services.analytics.research_deliverable_service.ResearchDeliverableService.read",
                        lambda *_: {"title": "SEO audit", "content": "Evidence from audit"})
    sources = work.ProactiveWorkService._sources(svc, "company-a")
    assert sources == [{"kind": "report", "key": "report:audit-1", "id": "audit-1",
                        "title": "SEO audit", "date": None, "content": "Evidence from audit"}]
    assert not any(table == "inbound_emails" for table, _ in db.queries)


def test_delivery_registers_once_and_keeps_full_solution_in_chat(env, monkeypatch):
    svc, db = env
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    from app.services.content.document_service import DocumentService
    from app.services.social import digest_delivery
    writes, notifications = [], []

    def write_doc(_self, cid, **kwargs):
        writes.append(kwargs)
        return {"report_id": kwargs["report_id"], "title": kwargs["title"],
                "files": [{"name": "content.md", "format": "markdown"}]}

    def register(_self, cid, artifacts):
        db.tables.setdefault("company_documents", []).append(
            {"id": "doc-1", "company_id": cid, "file_url": artifacts[0]["url"]})
        return 1

    def deliver(*args, **kwargs):
        notifications.append((args, kwargs))
        return {"chat": len(notifications) > 1, "in_app": False, "email": False}

    monkeypatch.setattr(ResearchDeliverableService, "write_doc", write_doc)
    monkeypatch.setattr(DocumentService, "register_deliverables", register)
    monkeypatch.setattr(digest_delivery, "deliver", deliver)
    job = {**SOLUTION, "id": "stable-id", "company_id": COMPANY["id"], "lease_token": "token",
           "source": {"id": "email-1", "kind": "inbox", "title": "Alert"}}
    assert not svc._deliver(COMPANY, job)
    assert svc._deliver(COMPANY, job)
    assert len(db.tables["company_documents"]) == 1
    assert {entry["report_id"] for entry in writes} == {"stable-id"}
    args, kwargs = notifications[-1]
    assert SOLUTION["markdown"] not in args[2]
    assert SOLUTION["markdown"] in kwargs["chat_body"]
    assert kwargs["broadcast"] is False
    assert kwargs["subject_id"] == "stable-id"


def test_write_doc_retry_uses_one_directory_and_rejects_path_traversal(monkeypatch):
    from pathlib import Path
    from uuid import uuid4
    import shutil
    from app.services.analytics import research_deliverable_service as reports
    # pytest's mode-0700 temp directories are inaccessible under this Windows
    # sandbox identity. Use inherited workspace ACLs for this file round-trip.
    parent = (Path(__file__).resolve().parents[1] / "storage").resolve()
    test_root = parent / f"test-proactive-{uuid4()}"
    test_root.mkdir(parents=True)   # storage/ is not in a fresh checkout
    monkeypatch.setattr(reports, "_STORAGE_ROOT", test_root / "storage" / "research")
    service = reports.ResearchDeliverableService()
    rid = "9e6e0c3b-a35d-4569-92c2-6f28c9f961e1"
    try:
        for _ in range(2):
            manifest = service.write_doc("company-a", agent_role="ceo", title="Solution",
                                         markdown=SOLUTION["markdown"], report_id=rid)
            assert manifest["report_id"] == rid
        assert len(list((reports._STORAGE_ROOT / "company-a").iterdir())) == 1
        with pytest.raises(ValueError):
            service.write_doc("company-a", agent_role="ceo", title="Invalid", markdown="x",
                              report_id="../../escape")
    finally:
        assert test_root.resolve().parent == parent
        shutil.rmtree(test_root)


def test_research_refreshes_thread_with_tenant_scope(env, monkeypatch):
    svc, db = env
    from app.agents.ceo.agent import CeoAgent
    db.tables["inbound_emails"] = [
        {"id": "new-reply", "company_id": "company-a", "thread_id": "t1",
         "source": "sent", "raw": {"text_body": "Already resolved"}},
        {"id": "other-company", "company_id": "company-b", "thread_id": "t1",
         "raw": {"text_body": "Other tenant secret"}},
    ]

    def run(_agent, _company, **kwargs):
        assert "Already resolved" in kwargs["user_message"]
        assert "Other tenant secret" not in kwargs["user_message"]
        return '{"status":"no_work","reason":"Already resolved in the thread"}', []

    monkeypatch.setattr(CeoAgent, "run", run)
    result = svc._research(COMPANY, {"source": {"kind": "inbox", "thread_id": "t1"}})
    assert result["status"] == "no_work"


def test_daily_review_does_not_reopen_an_already_prepared_report(env, monkeypatch):
    svc, db = env
    from app.services.company.proactive_service import ProactiveService
    monkeypatch.setattr("app.db.client.supabase", db)
    db.jobs[("company-a", "report:handled")] = {
        "company_id": "company-a", "source_kind": "report", "source_key": "report:handled",
        "status": "delivered"}
    monkeypatch.setattr("app.services.analytics.research_deliverable_service.ResearchDeliverableService.list_recent",
                        lambda *_a, **_k: [{"report_id": "handled", "report_type": "seo_audit"},
                                          {"report_id": "fresh", "report_type": "seo_audit"}])
    assert [r["report_id"] for r in ProactiveService()._actionable_shelf("company-a")] == ["fresh"]
    assert len(ProactiveService()._actionable_shelf("company-b")) == 2
