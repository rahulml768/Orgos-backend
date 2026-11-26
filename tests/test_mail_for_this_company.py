"""One founder's mailbox carries more than one business. Mail about another firm stays in the
mailbox and out of THIS workspace's review, waiting list, promises and prepared work - and a
digest says nothing addressed to a chat user. Mocked: no database, no model."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.services.inbox import mail_work_gate as gate
from tests.fake_supabase import DB

NOTICE = {"id": "m9", "title": "Reminder: 150 calls left to complete today's goal",
          "sender": "info@crm.example", "content": "You have not completed today's call goal yet.",
          "labels": ["INBOX"], "bulk": [], "to_count": 1}


@pytest.fixture
def our_co(monkeypatch):
    monkeypatch.setattr(gate, "_COMPANY_LINES", {})
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_company",
                        lambda self, cid: {"name": "Our Co", "website": "https://ourco.example",
                                           "knowledge": "Our Co makes scheduling software for clinics."})


def _model(monkeypatch, answer, calls):
    def call(**kwargs):
        calls.append(kwargs["messages"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer)))])
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", call)


def test_the_classifier_is_told_who_this_company_is(monkeypatch, our_co):
    calls = []
    _model(monkeypatch, {"category": "other_business", "why": "another firm's CRM notice"}, calls)
    category, _ = gate.classify(NOTICE, company_id="co")
    system, user = calls[0][0]["content"], json.loads(calls[0][1]["content"])
    assert "other_business" in system and "this_company" in system
    assert user["this_company"].startswith("Our Co | https://ourco.example")
    assert "scheduling software" in user["this_company"]
    assert category == "other_business"


def test_another_business_s_mail_is_neither_work_nor_a_person_waiting(monkeypatch, our_co):
    _model(monkeypatch, {"category": "other_business", "why": "another firm's lead note"}, [])
    worth, _, category = gate.worth_preparing(NOTICE, company_id="co")
    assert worth is False and category == gate.OTHER_BUSINESS
    assert gate.OTHER_BUSINESS not in gate.WORK | gate.PERSON


def test_promises_from_another_business_s_threads_are_left_out(monkeypatch):
    db = DB()
    db.tables["inbound_emails"] = [
        {"id": "e1", "company_id": "co", "thread_id": "t-other", "mail_category": "other_business"},
        {"id": "e2", "company_id": "co", "thread_id": "t-ours", "mail_category": "person_waiting"},
        {"id": "e3", "company_id": "elsewhere", "thread_id": "t-ours", "mail_category": "other_business"},
    ]
    monkeypatch.setattr("app.db.client.supabase", db)
    rows = [{"thread_id": "t-other"}, {"thread_id": "t-ours"}, {"thread_id": None}]
    assert gate.about_this_company("co", rows) == [{"thread_id": "t-ours"}, {"thread_id": None}]


def test_open_commitments_are_this_company_s_only(monkeypatch):
    from app.repositories.commitment_repository import CommitmentRepository
    db = DB()
    db.tables["commitments"] = [
        {"id": "c1", "company_id": "co", "status": "open", "thread_id": "t-other",
         "description": "Correct the missing categories for three parts"},
        {"id": "c2", "company_id": "co", "status": "open", "thread_id": "t-ours",
         "description": "Send the pilot proposal"},
    ]
    db.tables["inbound_emails"] = [
        {"id": "e1", "company_id": "co", "thread_id": "t-other", "mail_category": "other_business"}]
    monkeypatch.setattr("app.db.client.supabase", db)
    repo = CommitmentRepository.__new__(CommitmentRepository)
    repo._db, repo._table = db, "commitments"
    assert [c["id"] for c in repo.get_open("co")] == ["c2"]


def test_the_review_reads_no_surfaced_mail_about_another_business(monkeypatch):
    from app.services.company.proactive_service import ProactiveService
    seen = []

    class Q:
        def __getattr__(self, name):
            def chain(*a, **k):
                seen.append((name, a))
                return self
            return chain

        def execute(self):
            return SimpleNamespace(data=[])

    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda t: Q()))
    ProactiveService.__new__(ProactiveService)._inbox("co")
    assert ("or_", ("mail_category.is.null,mail_category.neq.other_business",)) in seen


def test_work_classified_before_the_question_existed_is_asked_once_more():
    src = open("app/services/inbox/mail_work_gate.py", encoding="utf-8").read()
    assert '.lt("mail_classified_at", self.RELEVANCE_FROM)' in src
    assert gate.MailClassifier.RELEVANCE_FROM <= "2026-11-26T04:20:00+00:00"   # never after the release


# ── what an unattended digest must not say ───────────────────────────────────────

def test_tool_failures_are_logged_not_mailed():
    from app.services.company.proactive_service import ProactiveService
    svc = ProactiveService.__new__(ProactiveService)
    digest = "*What needs you*\n- Connect Google Analytics\n\n*What I assumed*\n- The property exists"
    out = svc._reconcile_did(digest, actions=[
        {"type": "error", "tool": "write_deliverable", "message": "fabrication gate blocked unsourced claims"}])
    assert "fabrication gate" not in out and "Some tools failed" not in out
    assert out.count("*What I assumed*") == 1


def test_a_sign_off_with_a_server_time_is_taken_out():
    from app.services.company.proactive_service import ProactiveService
    text = "*What needs you*\n- Connect GA\n\nPrepared by Alex, Chief of Staff – 26 Nov 2026, 04:04 AM\n"
    assert ProactiveService._without_sign_off(text) == "*What needs you*\n- Connect GA"


def test_the_review_promises_only_moves_the_team_can_make():
    from app.services.company import proactive_service as ps
    prompts = " ".join(str(v) for v in vars(ps).values() if isinstance(v, str))
    assert "ONLY MOVES YOUR TEAM CAN MAKE" in prompts
    assert "No sign-off, no 'Prepared by' line" in prompts


@pytest.mark.parametrize("unattended,shown", [(True, False), (False, True)])
def test_chat_caveats_never_reach_an_unattended_digest(unattended, shown):
    from app.agents.ceo.agent import CeoAgent
    a = CeoAgent.__new__(CeoAgent)
    a._tools_override = {"get_tasks"} if unattended else None
    a._unchecked_platform_claim = lambda reply, actions: "The GA property is set up"
    a._claimed_a_change = lambda reply, actions: ""
    a._detect_anomalies = lambda reply, actions: ["ungrounded_figures", "placeholder_leak"]
    a._next_steps = lambda *x: []
    a.company_id = "co"
    events = asyncio.run(a._stream_finalize("", "Traffic is up 22%. Learn more [link].", []))
    said = "".join(e.get("content", "") for e in events if e.get("type") == "token")
    for line in ("Say \"check it\"", "say \"verify this\"", "Tell me what goes there"):
        assert (line in said) is shown
    assert any(e.get("type") == "action" for e in events)          # still recorded either way
