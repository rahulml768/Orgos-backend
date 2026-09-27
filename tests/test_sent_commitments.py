"""Promises the founder made in sent mail -> ledger -> prepared work, under its own consent."""
import copy
from datetime import date
from types import SimpleNamespace

import pytest

from app.core.email_text import latest_text
from app.services.inbox import sent_commitment_service as promises
from app.services.inbox.sent_commitment_service import SentCommitmentReader


class Query:
    def __init__(self, db, table):
        self.db, self.name = db, table
        self.filters, self.values, self.upserting = [], None, None

    def select(self, *_a): return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a): return self

    def eq(self, key, value):
        self.filters.append(lambda r: r.get(key) == value)
        return self

    def in_(self, key, values):
        self.filters.append(lambda r: r.get(key) in values)
        return self

    def gte(self, key, value):
        self.filters.append(lambda r: str(r.get(key) or "") >= value)
        return self

    def is_(self, key, value):
        assert value == "null"
        self.filters.append(lambda r: r.get(key) is None)
        return self

    def update(self, values):
        self.values = values
        return self

    def upsert(self, row, **kwargs):
        self.upserting = (row, kwargs)
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if self.upserting:
            row, kwargs = self.upserting
            keys = kwargs["on_conflict"].split(",")
            if any(all(r.get(k) == row.get(k) for k in keys) for r in rows):
                assert kwargs.get("ignore_duplicates") is True
                return SimpleNamespace(data=[])
            new = {**copy.deepcopy(row), "id": f"{self.name}-{len(rows)}",
                   "created_at": "2026-09-25T10:00:00+00:00"}
            rows.append(new)
            return SimpleNamespace(data=[copy.deepcopy(new)])
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.values is not None:
            for r in matched:
                r.update(self.values)
        return SimpleNamespace(data=copy.deepcopy(matched))


class DB:
    def __init__(self):
        self.tables = {}

    def table(self, name):
        return Query(self, name)


SENT = {
    "id": "mail-1", "company_id": "co-a", "message_id": "gm-1", "thread_id": "t-1",
    "source": "sent", "subject": "Re: pricing", "original_to": "rohan@client.com",
    "received_at": "2026-09-24T09:00:00+00:00", "commitments_read_at": None,
    "raw": {"to_name": "Rohan", "TextBody": (
        "Hi Rohan,\n\nThanks for the call. I'll send you the Q3 pricing comparison by "
        "Friday.\n\nBest,\nAsha\n\nOn Tue, Sep 23, 2026 at 5:00 PM Rohan wrote:\n"
        "> Can you also send the security questionnaire?\n")},
}


@pytest.fixture
def env(monkeypatch):
    db = DB()
    db.tables["gmail_sync_state"] = [{"id": "s1", "company_id": "co-a", "enabled": True,
                                      "commitments_enabled": True}]
    db.tables["inbound_emails"] = [copy.deepcopy(SENT)]
    db.tables["commitments"] = []
    monkeypatch.setattr(promises, "supabase", db)
    reader = SentCommitmentReader()
    reader._commitments._db = db
    monkeypatch.setattr(SentCommitmentReader, "_is_us", staticmethod(lambda *_: False))
    monkeypatch.setattr(SentCommitmentReader, "_sent_date",
                        staticmethod(lambda *_: date(2026, 9, 24)))
    return reader, db


def answer(monkeypatch, payload, prompts=None):
    def ask(prompt):
        if prompts is not None:
            prompts.append(prompt)
        return payload
    monkeypatch.setattr(SentCommitmentReader, "_ask", staticmethod(ask))


def test_quoted_history_is_not_the_founders_words():
    text = latest_text(SENT["raw"]["TextBody"])
    assert "Q3 pricing comparison" in text
    assert "security questionnaire" not in text


def test_records_a_real_promise_once_with_its_evidence(env, monkeypatch):
    reader, db = env
    prompts = []
    answer(monkeypatch, {"promises": [{
        "what": "Send Rohan the Q3 pricing comparison",
        "quote": "I'll send you the Q3 pricing comparison by Friday.",
        "due": "2026-09-26", "kind": "deliverable"}], "settled": []}, prompts)
    out = reader.run("co-a")
    assert out == {"read": 1, "promises": 1, "settled": 0, "failed": 0}
    [row] = db.tables["commitments"]
    assert row["origin"] == "sent_email" and row["owner"] == "founder"
    assert row["counterparty"] == "rohan@client.com" and row["due_date"] == "2026-09-26"
    assert row["evidence"].startswith("I'll send you") and row["kind"] == "deliverable"
    assert "security questionnaire" not in prompts[0]
    assert db.tables["inbound_emails"][0]["commitments_read_at"]

    # Re-reading the same message (a retry, a re-sync) must not open a second row.
    db.tables["inbound_emails"][0]["commitments_read_at"] = None
    reader.run("co-a")
    assert len(db.tables["commitments"]) == 1


def test_invented_or_quoted_promises_are_refused():
    text = latest_text(SENT["raw"]["TextBody"])
    sent = date(2026, 9, 24)
    items = [
        {"what": "Send the security questionnaire",           # from the quoted history
         "quote": "Can you also send the security questionnaire?", "kind": "deliverable"},
        {"what": "Send the roadmap deck to Rohan",             # paraphrase, not in the mail
         "quote": "I will share the roadmap deck", "kind": "deliverable"},
        {"what": "Send Rohan the Q3 pricing comparison",
         "quote": "I’ll send you the Q3  pricing comparison by Friday.",  # curly, spaced
         "due": "2026-09-01", "kind": "spreadsheet"},
    ]
    [kept] = SentCommitmentReader.valid_promises(items, text, sent)
    assert kept["what"].startswith("Send Rohan")
    assert kept["due"] is None            # a due date before the email is not a due date
    assert kept["kind"] == "other"


def test_failed_model_call_leaves_the_message_for_the_next_pass(env, monkeypatch):
    reader, db = env
    answer(monkeypatch, None)
    assert reader.run("co-a")["failed"] == 1
    assert db.tables["inbound_emails"][0]["commitments_read_at"] is None
    assert db.tables["commitments"] == []


def test_mail_to_ourselves_is_finished_without_a_model_call(env, monkeypatch):
    reader, db = env
    monkeypatch.setattr(SentCommitmentReader, "_is_us", staticmethod(lambda *_: True))
    answer(monkeypatch, None)  # would count as failed if it were asked
    assert reader.run("co-a")["read"] == 1
    assert db.tables["inbound_emails"][0]["commitments_read_at"]


def test_a_later_message_that_delivers_settles_the_promise(env, monkeypatch):
    reader, db = env
    db.tables["commitments"] = [
        {"id": "p1", "company_id": "co-a", "origin": "sent_email", "status": "open",
         "thread_id": "t-1", "description": "Send Rohan the pricing comparison"},
        {"id": "p2", "company_id": "co-a", "origin": "sent_email", "status": "open",
         "thread_id": "t-other", "description": "Intro Rohan to Priya"},
    ]
    prompts = []
    answer(monkeypatch, {"promises": [], "settled": [0, 0, "x", 7]}, prompts)
    assert reader.run("co-a")["settled"] == 1
    assert "[0] Send Rohan the pricing comparison" in prompts[0]
    assert "Intro Rohan" not in prompts[0]            # other threads are not offered
    statuses = {c["id"]: c["status"] for c in db.tables["commitments"]}
    assert statuses == {"p1": "done", "p2": "open"}


def test_nothing_is_read_without_the_separate_consent(env, monkeypatch):
    reader, db = env
    db.tables["gmail_sync_state"][0]["commitments_enabled"] = False
    answer(monkeypatch, None)
    assert reader.run("co-a") == {"read": 0, "promises": 0, "settled": 0, "failed": 0}
    assert promises.consenting_companies() == []


def test_consent_needs_mailbox_reading_and_off_stops_every_mailbox(env):
    _, db = env
    db.tables["gmail_sync_state"] = [{"id": "s1", "company_id": "co-b", "enabled": False}]
    assert promises.set_enabled("co-b", True) == {"enabled": False, "available": False}
    assert not db.tables["gmail_sync_state"][0].get("commitments_enabled")

    db.tables["gmail_sync_state"] = [
        {"id": "s1", "company_id": "co-b", "enabled": True, "commitments_enabled": False},
        {"id": "s2", "company_id": "co-b", "enabled": False, "commitments_enabled": True}]
    assert promises.set_enabled("co-b", True)["enabled"] is True
    assert promises.status("co-b") == {"available": True, "enabled": True}
    promises.set_enabled("co-b", False)
    assert not any(r["commitments_enabled"] for r in db.tables["gmail_sync_state"])


def test_the_sent_folder_is_read_with_its_own_backfill(monkeypatch):
    from app.services.inbox.gmail_inbox_sync import GmailInboxSync
    queries = []

    class _Actions:
        async def execute(self, company_id, provider, action, props, *, account_ref=None):
            queries.append(props["query"])
            return {"success": True, "data": {"messages": []}}

    import app.services.integrations.integration_action_service as actions_mod
    monkeypatch.setattr(actions_mod, "IntegrationActionService", _Actions)

    GmailInboxSync()._fetch("co-1", {"backfill_done": True, "backfill_days": 7,
                                     "commitments_enabled": True, "sent_backfill_done": False})
    assert queries == ["newer_than:1d in:inbox", "newer_than:7d in:sent"]
    queries.clear()
    GmailInboxSync()._fetch("co-1", {"backfill_done": True, "commitments_enabled": True,
                                     "sent_backfill_done": True})
    assert queries == ["newer_than:1d in:inbox", "newer_than:1d in:sent"]
    queries.clear()
    GmailInboxSync()._fetch("co-1", {"backfill_done": True})
    assert queries == ["newer_than:1d in:inbox"]


# ── Prepared work ────────────────────────────────────────────────────────────

from app.services.company import proactive_work_service as work  # noqa: E402


@pytest.fixture
def work_env(monkeypatch):
    db = DB()
    db.tables["gmail_sync_state"] = [{"id": "s1", "company_id": "co-a", "enabled": True,
                                      "commitments_enabled": True}]
    db.tables["commitments"] = [{
        "id": "p1", "company_id": "co-a", "origin": "sent_email", "status": "open",
        "description": "Book a call with Rohan (promised to Rohan)", "kind": "meeting",
        "evidence": "Let me set up a call next week.", "counterparty": "rohan@client.com",
        "counterparty_name": "Rohan", "due_date": "2026-09-29", "thread_id": "t-1",
        "source_email_id": "mail-1", "created_at": "2099-01-01T00:00:00+00:00"}]
    monkeypatch.setattr(work, "supabase", db)
    monkeypatch.setattr("app.repositories.commitment_repository.CommitmentRepository.__init__",
                        lambda self: (setattr(self, "_db", db), setattr(self, "_table", "commitments"))[0])
    return db


def test_open_promises_become_queue_sources_only_with_consent(work_env):
    [source] = work.ProactiveWorkService._promise_sources("co-a")
    assert source["key"] == "commitment:p1" and source["promise_kind"] == "meeting"
    assert source["quote"] == "Let me set up a call next week."
    assert work.ProactiveWorkService._promises_enabled("co-a")
    work_env.tables["gmail_sync_state"][0]["commitments_enabled"] = False
    assert not work.ProactiveWorkService._promises_enabled("co-a")
    assert work.ProactiveWorkService._promise_closed_reason("co-a", source)


def test_a_closed_promise_is_not_prepared(work_env):
    source = {"id": "p1"}
    assert work.ProactiveWorkService._promise_closed_reason("co-a", source) is None
    work_env.tables["commitments"][0]["status"] = "done"
    assert work.ProactiveWorkService._promise_closed_reason("co-a", source) == "Promise already closed"
    # Another workspace cannot see this promise as its own.
    assert work.ProactiveWorkService._promise_closed_reason("co-b", source)


def test_meeting_promise_research_gets_the_brief_real_slots_and_the_thread(work_env, monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    work_env.tables["inbound_emails"] = [
        {"id": "r1", "company_id": "co-a", "thread_id": "t-1", "source": "inbox",
         "raw": {"TextBody": "Great, next week works"}}]
    monkeypatch.setattr(work.ProactiveWorkService, "_open_slots",
                        staticmethod(lambda *_: ["2026-09-29T10:00:00+05:30"]))
    seen = {}

    def run(agent, _company, **kwargs):
        seen["contract"] = agent._response_contract
        seen["message"] = kwargs["user_message"]
        return '{"status":"no_work","reason":"Founder already booked it"}', []

    monkeypatch.setattr(CeoAgent, "run", run)
    [source] = work.ProactiveWorkService._promise_sources("co-a")
    result = work.ProactiveWorkService._research({"id": "co-a"}, {"source": source})
    assert result["status"] == "no_work"
    assert "PROMISE THE FOUNDER MADE" in seen["contract"]
    assert "2026-09-29T10:00:00+05:30" in seen["message"]
    assert "Great, next week works" in seen["message"]


def test_promise_delivery_quotes_what_was_promised(work_env, monkeypatch):
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    from app.services.content.document_service import DocumentService
    from app.services.social import digest_delivery
    sent = []
    monkeypatch.setattr(ResearchDeliverableService, "write_doc", lambda _s, cid, **kw: {
        "report_id": kw["report_id"], "title": kw["title"],
        "files": [{"name": "content.md", "format": "markdown"}]})
    monkeypatch.setattr(DocumentService, "register_deliverables", lambda *_: 1)
    monkeypatch.setattr(digest_delivery, "deliver",
                        lambda *a, **k: sent.append((a, k)) or {"chat": True})
    work_env.tables["proactive_work"] = [{"id": "j1", "company_id": "co-a", "lease_token": "t"}]
    [source] = work.ProactiveWorkService._promise_sources("co-a")
    job = {"id": "j1", "company_id": "co-a", "lease_token": "t", "title": "Call proposal",
           "summary": "Prepared a proposal email with three real times.",
           "markdown": "Draft...", "source": source}
    assert work.ProactiveWorkService()._deliver({"id": "co-a", "name": "Orgos"}, job)
    body = sent[0][0][2]
    assert body.startswith("*You promised Rohan* - due 2026-09-29")
    assert "Let me set up a call next week." in body
