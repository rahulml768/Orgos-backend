"""Sales reply polling reads only a consenting tenant's saved business senders."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services.inbox import gmail_inbox_sync as gmail
from scripts import run_company_sales_worker as worker

STATE = {"id": "sync-a", "company_id": "a", "enabled": True,
         "account_ref": "sales-account", "backfill_days": 7,
         "scope_label": "Sales Replies", "backfill_done": False,
         "sent_enabled": True, "sent_backfill_done": False}


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.payload = db, table, {}, None
    def select(self, columns): return self
    def eq(self, field, value): self.filters[field] = value; return self
    def insert(self, payload): self.payload = deepcopy(payload); return self
    def update(self, fields): self.payload = deepcopy(fields); return self
    def execute(self):
        self.db.queries.append((self.table, dict(self.filters), deepcopy(self.payload)))
        if self.table == "inbound_emails":
            key = (self.payload["company_id"], self.payload["message_id"])
            if key in self.db.messages:
                raise RuntimeError("duplicate key value violates unique constraint")
            self.db.messages[key] = self.payload
            return SimpleNamespace(data=[self.payload])
        matches = [row for row in self.db.states if all(row.get(k) == v for k, v in self.filters.items())]
        if self.payload is not None:
            for row in matches: row.update(self.payload)
        return SimpleNamespace(data=deepcopy(matches))


@pytest.fixture
def scoped_mailbox(monkeypatch):
    from app.db import client
    from app.services.inbox import inbound_email_service
    from app.services.integrations.integration_action_service import IntegrationActionService
    db = SimpleNamespace(states=[deepcopy(STATE), {**deepcopy(STATE), "id": "sync-b", "company_id": "b"}],
                         messages={}, queries=[], provider_calls=[], provider_result=None)
    db.table = lambda table: Query(db, table)
    monkeypatch.setattr(client, "supabase", db)
    monkeypatch.setattr(gmail, "supabase", db)
    monkeypatch.setattr(inbound_email_service, "supabase", db)
    async def execute(self, cid, provider, action, props, **kwargs):
        db.provider_calls.append((cid, provider, action, props, kwargs))
        return db.provider_result or {"success": True, "data": {"messages": db.batch}}
    monkeypatch.setattr(IntegrationActionService, "execute", execute)
    db.batch = []
    return db


def message(mid="real-reply", sender="Buyer <buyer@business.example>", to="Sales <sales@owned.example>"):
    return {"messageId": mid, "sender": sender, "to": to, "subject": "Demo question",
            "threadId": "real-thread", "messageText": "Can you explain the product?",
            "payload": {"headers": [{"name": "Message-ID", "value": "<provider-rfc-id>"}]}}


def test_exact_query_account_company_recipient_filter_and_normal_dedupe(scoped_mailbox):
    db = scoped_mailbox
    db.batch = [message(), message(),
                message("personal", "Friend <friend@personal.example>"),
                message("owner", "Owner <owner@owned.example>"),
                message("wrong-to", to="somebody@another.example"),
                message("subdomain", sender="buyer@sub.business.example")]
    sync = gmail.GmailInboxSync()
    before = deepcopy(db.states)
    first = sync.run_for_lead_senders(STATE, senders={"buyer@business.example"},
                                     recipients={"sales@owned.example"})
    second = sync.run_for_lead_senders(STATE, senders={"buyer@business.example"},
                                      recipients={"sales@owned.example"})
    assert first["stored"] == 1 and second["stored"] == 0
    assert len(db.messages) == 1 and db.states == before
    cid, provider, action, props, kwargs = db.provider_calls[0]
    assert (cid, provider, action) == ("a", "gmail", "email.find")
    assert kwargs == {"account_ref": "sales-account"}
    assert props == {"query": 'in:inbox newer_than:7d label:"Sales Replies" {from:"buyer@business.example"} {to:"sales@owned.example"}',
                     "max_results": gmail.PAGE_LIMIT}
    row = db.messages[("a", "real-reply")]
    assert row["source"] == "inbox" and row["original_from"] == "buyer@business.example"
    assert row["original_to"] == "sales@owned.example" and row["thread_id"] == "real-thread"
    assert row["rfc_message_id"] == "provider-rfc-id" and row["forwarded_by"] == "sales-account"
    assert row["raw"]["TextBody"] == "Can you explain the product?"
    assert all("in:sent" not in call[3]["query"] for call in db.provider_calls)


@pytest.mark.parametrize("state", [{**STATE, "enabled": False}, {**STATE, "id": None}])
def test_disabled_or_unsaved_consent_never_fetches_mail(scoped_mailbox, state):
    result = gmail.GmailInboxSync().run_for_lead_senders(state, senders={"buyer@business.example"}, recipients={"sales@owned.example"})
    assert result["skipped"] and not scoped_mailbox.provider_calls and not scoped_mailbox.messages


@pytest.mark.parametrize("senders,recipients", [([], ["sales@owned.example"]), (["buyer@business.example"], [])])
def test_empty_scope_does_not_fall_back_to_the_personal_inbox(scoped_mailbox, senders, recipients):
    result = gmail.GmailInboxSync().run_for_lead_senders(STATE, senders=senders, recipients=recipients)
    assert result["skipped"] and not scoped_mailbox.provider_calls


def test_scope_rejects_search_injection_before_provider_calls(scoped_mailbox):
    with pytest.raises(ValueError, match="invalid plain"):
        gmail.GmailInboxSync().run_for_lead_senders(STATE, senders=['buyer@business.example" OR in:anywhere'], recipients=["sales@owned.example"])
    assert not scoped_mailbox.provider_calls


def test_sender_groups_are_bounded_and_never_follow_a_broad_next_page(scoped_mailbox):
    db = scoped_mailbox
    db.provider_result = {"success": True, "data": {"messages": [], "nextPageToken": "another-page"}}
    senders = {f"buyer{i}@business.example" for i in range(26)}
    result = gmail.GmailInboxSync().run_for_lead_senders(STATE, senders=senders, recipients=["sales@owned.example"])
    assert result["queries"] == 2 and len(db.provider_calls) == 2
    assert all(call[3]["query"].count("from:") <= 25 for call in db.provider_calls)
    assert all("page_token" not in call[3] for call in db.provider_calls)


@pytest.mark.parametrize("result", [{"success": False, "error": "disconnected"}, {"success": True, "data": {}},
                                   {"success": True, "data": {"messages": "invalid", "resultSizeEstimate": 0}}])
def test_failed_or_incomplete_read_is_visible_and_state_error_is_company_scoped(scoped_mailbox, result):
    db = scoped_mailbox
    db.provider_result = result
    foreign = deepcopy(db.states[1])
    with pytest.raises(RuntimeError, match="Scoped Sales mailbox"):
        gmail.GmailInboxSync().run_for_lead_senders(STATE, senders=["buyer@business.example"], recipients=["sales@owned.example"])
    assert db.states[1] == foreign and db.states[0].get("last_error")
    assert db.states[0]["backfill_done"] is False and db.states[0]["sent_backfill_done"] is False
    assert not db.messages


@pytest.fixture
def worker_poll(scoped_mailbox, monkeypatch):
    from app.repositories.integration_repository import IntegrationRepository
    from app.repositories.user_repository import UserRepository
    account = {"id": "integration-a", "account_ref": "sales-account", "status": "connected",
               "config": {"addresses": ["sales@owned.example", "alias@owned.example"]}}
    monkeypatch.setattr(IntegrationRepository, "find_by_address", lambda self, cid, provider, address: account)
    monkeypatch.setattr(UserRepository, "get_by_user_id", lambda self, uid: {"email": "owner@owned.example"})
    company = {"id": "a", "owner_id": "owner-a", "guardrails": {"sales_delivery": {"sender_email": "sales@owned.example"}}}
    return scoped_mailbox, company, account


def test_worker_polls_only_enabled_sender_account_and_excludes_owner_and_aliases(worker_poll):
    db, company, account = worker_poll
    result, addresses = worker.poll_business_replies(company, {
        "buyer@business.example": "buyer", "owner@owned.example": "owner",
        "sales@owned.example": "sender", "alias@owned.example": "alias"})
    assert addresses == {"buyer@business.example": "buyer"}
    assert result["queries"] == 1
    query = next(query for query in db.queries if query[0] == "gmail_sync_state")
    assert query[1] == {"company_id": "a", "enabled": True, "account_ref": "sales-account"}
    assert db.provider_calls[0][0] == "a" and db.provider_calls[0][4] == {"account_ref": "sales-account"}
    assert 'from:"owner@owned.example"' not in db.provider_calls[0][3]["query"]
    assert 'from:"alias@owned.example"' not in db.provider_calls[0][3]["query"]


def test_worker_does_not_enable_or_read_a_missing_sender_sync_state(worker_poll):
    db, company, account = worker_poll
    db.states[0]["enabled"] = False
    result, _ = worker.poll_business_replies(company, {"buyer@business.example": "buyer"})
    assert result["skipped"] and not db.provider_calls
    assert all(payload is None for _, _, payload in db.queries)


def test_worker_cannot_substitute_a_disconnected_or_nonprimary_legacy_mailbox(worker_poll, monkeypatch):
    from app.repositories.integration_repository import IntegrationRepository
    db, company, account = worker_poll
    account["status"] = "disconnected"
    assert worker.poll_business_replies(company, {"buyer@business.example": "buyer"})[0]["skipped"]
    account.update(status="connected", account_ref="")
    monkeypatch.setattr(IntegrationRepository, "get_by_company_and_provider", lambda *args: {"id": "different-mailbox"})
    assert worker.poll_business_replies(company, {"buyer@business.example": "buyer"})[0]["skipped"]
    assert not db.provider_calls
