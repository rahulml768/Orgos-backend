from types import SimpleNamespace

import pytest

from app.services.inbox import mailbox_read_service as mailbox
from app.services.inbox.inbox_filter_service import InboxFilter


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.filters = db, name, {}
        self.columns, self.maximum = "", 100
    def select(self, columns):
        self.columns = columns
        return self
    def eq(self, key, value):
        self.filters[key] = value
        return self
    def in_(self, key, value): return self.eq(key, value)
    def order(self, *_a, **_k): return self
    def ilike(self, key, value):
        self.db.search = (key, value)
        return self
    def limit(self, count):
        self.maximum = count
        return self
    def execute(self):
        self.db.queries.append(self)
        rows = [r for r in self.db.rows[self.name] if all(
            r.get(k) in v if isinstance(v, list) else r.get(k) == v
            for k, v in self.filters.items())]
        return SimpleNamespace(data=[{k: v for k, v in r.items() if k in self.columns.split(",")}
                                     for r in rows[:self.maximum]])


@pytest.fixture
def db(monkeypatch):
    data = SimpleNamespace(queries=[], search=None, rows={
        "gmail_sync_state": [{"company_id": "a", "enabled": True}],
        "inbound_emails": [
            {"id": "a640818c-382e-4b93-a5b1-975f825cff21", "company_id": "a", "source": "inbox",
             "attention": "drop", "subject": "Promotion", "attention_reason": "bulk",
             "raw": {"text_body": "Private mail body"}},
            {"id": "alert", "company_id": "a", "source": "inbox", "attention": "surface"},
            {"id": "foreign", "company_id": "b", "source": "inbox", "attention": "surface"},
        ]})
    data.table = lambda name: Query(data, name)
    monkeypatch.setattr(mailbox, "supabase", data)
    return data


def test_default_read_is_actionable_and_company_scoped(db):
    out = mailbox.MailboxReadService().read("a")
    assert [m["id"] for m in out["messages"]] == ["alert"]
    assert "raw" not in db.queries[-1].columns


def test_can_investigate_dropped_mail_without_changing_it(db):
    svc = mailbox.MailboxReadService()
    dropped = svc.read("a", attention="drop")["messages"][0]
    assert dropped["attention_reason"] == "bulk"
    assert "body" not in dropped
    message = svc.read("a", email_id=dropped["id"])["messages"][0]
    assert message["body"] == "Private mail body"
    assert message["attention"] == "drop"
    assert "raw" not in message


def test_disabled_mailbox_never_reads_messages(db):
    assert not mailbox.MailboxReadService().read("b")["available"]
    assert [q.name for q in db.queries] == ["gmail_sync_state"]


def test_subject_wildcards_are_literal_and_result_count_is_bounded(db):
    mailbox.MailboxReadService().read("a", attention="all", query="100%_match", limit=999)
    assert db.search == ("subject", "%100\\%\\_match%")
    assert db.queries[-1].maximum == 20


def test_body_is_bounded_and_reports_truncation(db):
    row = db.rows["inbound_emails"][0]
    row["raw"] = {"text_body": "x" * 20000}
    message = mailbox.MailboxReadService().read("a", email_id=row["id"])["messages"][0]
    assert len(message["body"]) == 16000 and message["body_truncated"]


def test_sender_history_cannot_hide_new_incident_or_surface_new_promotion():
    filt = InboxFilter()
    sender = "updates@provider.example"
    for learned, subject in [("hold", "Your database security warning"),
                             ("surface", "New product announcement")]:
        result = filt.classify({"original_from": sender, "subject": subject, "raw": {}},
                               rules={sender: {"verdict": learned, "created_by": "model"}})
        assert result["attention"] == "review"


def test_tool_is_callable_and_available_to_restricted_research():
    from app.agents.ceo.agent import CeoAgent
    from app.agents.ceo.tools import TOOLS
    from app.services.company.proactive_work_service import RESEARCH_TOOLS
    agent = CeoAgent.__new__(CeoAgent)
    agent.auto_mode = True
    agent._tools_override = RESEARCH_TOOLS
    names = {t["function"]["name"] for t in TOOLS}
    assert "read_mailbox" in names
    assert "read_mailbox" in {t["function"]["name"] for t in agent._get_tools()}
