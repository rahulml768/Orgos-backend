"""A disconnected Gmail stops being read, and what was read from it stops driving the workspace."""
import copy

import app.services.inbox.gmail_inbox_sync as sync
from app.services.inbox import mailbox_forget
from app.services.inbox.gmail_inbox_sync import GmailInboxSync

A, B = "founder@ourco.example", "other@ourco.example"


class FakeDB:
    """Just enough of the Supabase query builder: select/eq/in_/is_/range/update/execute."""

    def __init__(self, tables):
        self.tables = copy.deepcopy(tables)

    def table(self, name):
        return _Query(self.tables.setdefault(name, []))


class _Query:
    def __init__(self, rows):
        self.rows, self.filters, self.fields, self.window = rows, [], None, None

    def select(self, *a, **k): return self
    def order(self, *a, **k): return self
    def limit(self, *a, **k): return self
    def eq(self, col, val): self.filters.append(lambda r: r.get(col) == val); return self
    def in_(self, col, vals): self.filters.append(lambda r: r.get(col) in vals); return self
    def is_(self, col, _null): self.filters.append(lambda r: r.get(col) is None); return self
    def ilike(self, col, pattern):
        needle = pattern.strip('%').lower()
        self.filters.append(lambda r: needle in str(r.get(col) or '').lower()); return self
    def range(self, a, b): self.window = (a, b); return self
    def update(self, fields): self.fields = fields; return self

    def execute(self):
        hit = [r for r in self.rows if all(f(r) for f in self.filters)]
        if self.window:
            hit = hit[self.window[0]:self.window[1] + 1]
        if self.fields is not None:
            for r in hit:
                r.update(self.fields)
        return type("R", (), {"data": [dict(r) for r in hit]})()


def _workspace():
    return FakeDB({
        "inbound_emails": [
            {"id": "e1", "company_id": "c1", "extracted_from": "gmail", "forwarded_by": A, "thread_id": "t1", "attention": None},
            {"id": "e2", "company_id": "c1", "extracted_from": "gmail", "forwarded_by": A, "thread_id": "t2", "attention": "surface"},
            {"id": "e3", "company_id": "c1", "extracted_from": "gmail", "forwarded_by": A, "thread_id": "t3", "attention": "drop"},
            {"id": "e4", "company_id": "c1", "extracted_from": "gmail", "forwarded_by": B, "thread_id": "t4", "attention": "surface"},
        ],
        "commitments": [
            {"id": "k1", "company_id": "c1", "status": "open", "thread_id": "t1", "source_email_id": None,
             "description": "Someone: send the revised plan to the client by Friday"},
            {"id": "k2", "company_id": "c1", "status": "open", "thread_id": None, "source_email_id": "e2"},
            {"id": "k3", "company_id": "c1", "status": "open", "thread_id": "t4", "source_email_id": None},
            {"id": "k4", "company_id": "c1", "status": "done", "thread_id": "t1", "source_email_id": None},
            {"id": "k5", "company_id": "c1", "status": "open", "thread_id": None, "source_email_id": None},
        ],
        "memories": [
            {"id": "m1", "company_id": "c1", "status": "active", "content": "Open promises: - Someone: send the revised plan to the client by Friday"},
            {"id": "m2", "company_id": "c1", "status": "active", "content": "Our own launch notes, nothing from that mailbox."},
        ],
    })


def test_forgetting_a_mailbox_closes_its_promises_and_settles_its_mail():
    db = _workspace()
    out = mailbox_forget.forget_mailbox("c1", A, db=db)
    status = {r["id"]: r["status"] for r in db.tables["commitments"]}
    attention = {r["id"]: r["attention"] for r in db.tables["inbound_emails"]}
    assert out["commitments_closed"] == 2 and out["emails_settled"] == 2
    assert status == {"k1": "mailbox_disconnected", "k2": "mailbox_disconnected",
                      "k3": "open", "k4": "done", "k5": "open"}          # the other mailbox and own notes stay
    assert attention == {"e1": "drop", "e2": "drop", "e3": "drop", "e4": "surface"}
    memories = {r["id"]: r["status"] for r in db.tables["memories"]}
    assert out["memories_retired"] == 1 and memories == {"m1": "mailbox_disconnected", "m2": "active"}


def test_forgetting_every_mailbox_reaches_all_of_them():
    db = _workspace()
    mailbox_forget.forget_mailbox("c1", None, db=db)
    assert {r["id"] for r in db.tables["commitments"] if r["status"] == "open"} == {"k5"}


def test_disconnecting_gmail_stops_reading_and_using_that_mailbox(monkeypatch):
    from app.services.integrations import integration_service as svc
    calls = []
    monkeypatch.setattr(sync, "disable_for", lambda cid, account_ref="": calls.append(("disable", cid, account_ref)))
    monkeypatch.setattr(mailbox_forget, "forget_mailbox", lambda cid, ref: calls.append(("forget", cid, ref)))
    monkeypatch.setattr(svc, "_forget_prompt_snapshot", lambda cid: None)
    service = svc.IntegrationService.__new__(svc.IntegrationService)
    service._repo = type("Repo", (), {"disconnect": lambda self, *a: {"ok": True}})()
    service.disconnect_integration("c1", "gmail", A)
    assert calls == [("disable", "c1", A), ("forget", "c1", A)]
    calls.clear()
    service.disconnect_integration("c1", "slack")
    assert calls == []                                                   # only a mailbox is forgotten


def test_the_sweep_stops_reading_a_mailbox_whose_gmail_was_disconnected(monkeypatch):
    db = FakeDB({
        "gmail_sync_state": [{"id": "s1", "company_id": "c1", "account_ref": A, "enabled": True},
                             {"id": "s2", "company_id": "c1", "account_ref": B, "enabled": True}],
        "integrations": [{"company_id": "c1", "provider": "gmail", "account_ref": A, "status": "disconnected"},
                         {"company_id": "c1", "provider": "gmail", "account_ref": B, "status": "connected"}],
    })
    monkeypatch.setattr(sync.supabase, "table", db.table)
    read = []
    monkeypatch.setattr(GmailInboxSync, "run_for_company", lambda self, state: read.append(state["account_ref"]) or {"seen": 0, "stored": 0})
    out = GmailInboxSync().run_for_all_companies()
    assert read == [B] and out["companies"] == 1
    assert {r["account_ref"]: r["enabled"] for r in db.tables["gmail_sync_state"]} == {A: False, B: True}


def test_a_pass_that_cannot_reach_the_mailbox_keeps_its_error(monkeypatch):
    saved = []
    monkeypatch.setattr(GmailInboxSync, "_save_state", staticmethod(lambda state, fields: saved.append(fields)))
    monkeypatch.setattr(GmailInboxSync, "_fetch", lambda self, cid, state: self._record_error(state, "token revoked") or [])
    GmailInboxSync().run_for_company({"id": "s1", "company_id": "c1", "account_ref": A, "backfill_done": False})
    last = saved[-1]
    assert last["last_error"] == "token revoked" and "backfill_done" not in last


def test_a_pass_that_reads_clears_the_old_error(monkeypatch):
    saved = []
    monkeypatch.setattr(GmailInboxSync, "_save_state", staticmethod(lambda state, fields: saved.append(fields)))
    monkeypatch.setattr(GmailInboxSync, "_fetch", lambda self, cid, state: [])
    GmailInboxSync().run_for_company({"id": "s1", "company_id": "c1", "account_ref": A, "last_error": "old"})
    assert saved[-1]["last_error"] is None and saved[-1]["backfill_done"] is True
