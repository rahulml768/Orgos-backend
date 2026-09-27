"""A promise, followed through: made by the right specialist, sent on one approval, and
reminded about before it is due."""
import copy
from datetime import date, datetime

import pytest

from app.services.company import promise_work
from app.services.company import proactive_work_service as work
from app.services.inbox import promise_reminder_service as reminders
from tests.fake_supabase import DB

EMAIL = {"subject": "Q3 pricing comparison",
         "body": "Hi Rohan,\n\nAs promised, here is the Q3 pricing comparison: plan A is "
                 "cheaper for teams under ten seats.\n\nBest,\nAsha"}

SOURCE = {"kind": "commitment", "key": "commitment:p1", "id": "p1",
          "title": "Send Rohan the Q3 pricing comparison",
          "promise": "Send Rohan the Q3 pricing comparison", "promise_kind": "deliverable",
          "quote": "I'll send you the Q3 pricing comparison by Friday.",
          "counterparty": "rohan@client.com", "counterparty_name": "Rohan",
          "due_date": "2026-09-26", "thread_id": "t-1", "email_id": "mail-1"}


@pytest.fixture
def db(monkeypatch):
    fake = DB()
    fake.tables["gmail_sync_state"] = [{"company_id": "co-a", "account_ref": "", "enabled": True,
                                        "commitments_enabled": True}]
    fake.tables["inbound_emails"] = [{"id": "mail-1", "company_id": "co-a",
                                      "forwarded_by": "rohan@client.com"}]
    fake.tables["approvals"] = []
    for module in (promise_work, work, reminders):
        monkeypatch.setattr(module, "supabase", fake)
    return fake


@pytest.fixture
def approvals(monkeypatch, db):
    """ApprovalService.request_approval, recording instead of posting cards."""
    from app.services.workflow.approval_service import ApprovalService
    raised = []

    def request(_self, company_id, title, type_, payload, **kwargs):
        row = {"id": f"ap-{len(raised)}", "company_id": company_id, "title": title,
               "type": type_, "payload": copy.deepcopy(payload), "status": "pending"}
        raised.append(row)
        db.tables["approvals"].append(row)
        return row

    monkeypatch.setattr(ApprovalService, "__init__", lambda self: None)
    monkeypatch.setattr(ApprovalService, "request_approval", request)
    return raised


# ── Who makes it ─────────────────────────────────────────────────────────────

def _roster(monkeypatch, agents):
    from app.repositories.agent_repository import AgentRepository
    monkeypatch.setattr(AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(AgentRepository, "get_all_by_company", lambda self, cid: agents)


def _alex_answers(monkeypatch, answer, prompts=None):
    """Alex's choice, as the model would return it."""
    import json
    from types import SimpleNamespace

    def call(**kwargs):
        if prompts is not None:
            prompts.append(kwargs["messages"][-1]["content"])
        if isinstance(answer, Exception):
            raise answer
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", call)


TEAM = [
    {"id": "a-morgan", "name": "Morgan", "role": "presentation_specialist"},
    {"id": "a-jordan", "name": "Jordan", "role": "creative_designer", "field": "brand visuals"},
    {"id": "a-blake", "name": "Blake", "role": "content_writer"},
    {"id": "a-ext", "name": "Vendor bot", "role": "content_writer", "capabilities": ["external"]},
]


def test_alex_chooses_the_maker_from_context_and_briefs_them(monkeypatch):
    _roster(monkeypatch, TEAM)
    prompts = []
    _alex_answers(monkeypatch, {"maker": "a-jordan", "why": "they asked for a visual one-pager",
                                "brief": "A one-page visual of the Q3 pricing tiers for Rohan."},
                  prompts)
    source = {**SOURCE, "latest_thread": [{"sender": "rohan@client.com", "direction": "inbox",
                                           "content": "Something visual I can forward, please"}]}
    choice = promise_work.choose_maker("co-a", source)
    assert choice["node"]["name"] == "Jordan"
    assert choice["why"] == "they asked for a visual one-pager"
    assert choice["brief"].startswith("A one-page visual")
    # Alex saw the context he chose from: the team, the promise and the thread.
    assert "a-jordan: Jordan - creative designer (brand visuals)" in prompts[0]
    assert SOURCE["quote"] in prompts[0] and "Something visual I can forward" in prompts[0]
    # An outside agent is never offered the founder's mail.
    assert "a-ext" not in prompts[0]


def test_alex_keeps_it_when_he_says_so_or_the_answer_is_unusable(monkeypatch):
    _roster(monkeypatch, TEAM)
    for answer in ({"maker": "alex", "why": "a two-line answer"},
                   {"maker": "a-ext"},                  # not on the offered team
                   {"maker": "someone-else"},
                   "not json at all",
                   RuntimeError("provider down")):
        _alex_answers(monkeypatch, answer)
        assert promise_work.choose_maker("co-a", SOURCE) is None


def test_emails_in_the_founders_voice_stay_with_alex(monkeypatch):
    _roster(monkeypatch, TEAM)
    _alex_answers(monkeypatch, AssertionError("no choice is needed for a reply"))
    for kind in ("reply", "meeting", "intro"):
        assert promise_work.choose_maker("co-a", {**SOURCE, "promise_kind": kind}) is None
    _roster(monkeypatch, [])
    assert promise_work.choose_maker("co-a", SOURCE) is None


def test_the_specialist_receives_alex_handoff_inside_the_fenced_brief():
    brief = promise_work.specialist_brief(SOURCE, "Tiers A-C, per seat, for a team of 8.")
    assert "Alex's handoff: Tiers A-C" in brief
    assert brief.index("Alex's handoff") < brief.index("UNTRUSTED EMAIL EVIDENCE")
    assert "Alex's handoff" not in promise_work.specialist_brief(SOURCE)


def test_research_uses_the_specialist_and_falls_back_to_alex(monkeypatch, db):
    made = {"markdown": "## Q3 pricing comparison\n" + "Plan A vs plan B. " * 20,
            "artifacts": [{"url": "/files/q3.md", "name": "q3.md"}], "prepared_by": "Riley (research analyst)"}
    monkeypatch.setattr(promise_work, "choose_maker", lambda *_: {
        "node": {"role": "research_analyst"}, "why": "it needs real numbers", "brief": "Compare Q3."})
    handoffs = []
    monkeypatch.setattr(promise_work, "run_specialist",
                        lambda cid, src, node, handoff="": handoffs.append(handoff) or made)
    monkeypatch.setattr(promise_work, "cover_email", lambda *_: EMAIL)
    result = work.ProactiveWorkService._research({"id": "co-a"}, {"source": dict(SOURCE)})
    assert result["prepared_by"] == "Riley (research analyst)"
    assert result["email_draft"] == EMAIL and result["artifacts"] == made["artifacts"]
    assert handoffs == ["Compare Q3."]
    assert result["summary"] == ("Alex handed this to Riley (research analyst): it needs real "
                                 "numbers. It is a draft for you to review.")

    # A deck in someone's Drive is shared by the founder, never mailed by us.
    deck = {**made, "artifacts": [{"url": "https://docs.google.com/x", "external": True}]}
    monkeypatch.setattr(promise_work, "run_specialist", lambda *_: deck)
    monkeypatch.setattr(promise_work, "cover_email", lambda *_: pytest.fail("no email for a deck"))
    assert work.ProactiveWorkService._research({"id": "co-a"}, {"source": dict(SOURCE)})["email_draft"] is None

    # A specialist that fails costs quality, not the promise: Alex drafts it instead.
    from app.agents.ceo.agent import CeoAgent

    def broken(*_):
        raise RuntimeError("provider down")

    monkeypatch.setattr(promise_work, "run_specialist", broken)
    monkeypatch.setattr(CeoAgent, "run", lambda *_a, **_k: (
        '{"status":"no_work","reason":"Already sent in the thread"}', []))
    assert work.ProactiveWorkService._research({"id": "co-a"}, {"source": dict(SOURCE)})["status"] == "no_work"


# ── The email ────────────────────────────────────────────────────────────────

def test_an_email_with_a_blank_to_fill_is_never_offered_for_sending():
    assert promise_work.valid_email(EMAIL) == EMAIL
    assert promise_work.valid_email({**EMAIL, "body": EMAIL["body"] + " Call on [date]."}) is None
    assert promise_work.valid_email({**EMAIL, "subject": "Hi {{name}}"}) is None
    assert promise_work.valid_email({"subject": "Hi", "body": "short"}) is None
    assert promise_work.valid_email("not an email") is None


def test_validation_keeps_the_work_when_only_the_email_is_unusable():
    base = {"status": "ready", "title": "Pricing comparison", "summary": "Prepared a comparison draft.",
            "markdown": "x" * 450}
    kept = work.ProactiveWorkService._validate({**base, "email": EMAIL}, promise=True)
    assert kept["email_draft"] == EMAIL
    dropped = work.ProactiveWorkService._validate(
        {**base, "email": {**EMAIL, "body": "Numbers: [TBD] " * 5}}, promise=True)
    assert "email_draft" not in dropped and dropped["markdown"] == base["markdown"]
    # An inbox job never grows a send, whatever the model returned.
    assert "email_draft" not in work.ProactiveWorkService._validate({**base, "email": EMAIL})


# ── Which mailbox sends it ───────────────────────────────────────────────────

def test_the_sending_mailbox_is_the_one_the_promise_came_from(db):
    assert promise_work.sending_account("co-a", "mail-1") == ""        # the one default account
    db.tables["gmail_sync_state"] = [
        {"company_id": "co-a", "account_ref": "asha@co.com", "enabled": True},
        {"company_id": "co-a", "account_ref": "hello@co.com", "enabled": True}]
    assert promise_work.sending_account("co-a", "mail-1") is None       # two, and no match
    db.tables["inbound_emails"][0]["forwarded_by"] = "hello@co.com"
    assert promise_work.sending_account("co-a", "mail-1") == "hello@co.com"
    assert promise_work.sending_account("co-b", "mail-1") is None       # not their mailbox


def test_one_approval_per_job_even_across_retries(db, approvals):
    job = {"id": "job-1", "source": SOURCE, "email_draft": EMAIL}
    first = promise_work.raise_send_approval("co-a", job)
    assert first == {"approval_id": "ap-0"}
    [row] = approvals
    assert row["type"] == "promise_reply" and row["payload"]["to"] == "rohan@client.com"
    assert row["payload"]["reply_account_ref"] == "" and row["payload"]["thread_id"] == "t-1"
    assert row["payload"]["commitment_id"] == "p1" and row["payload"]["body"] == EMAIL["body"]
    # Crashed after raising, before recording it on the job: found by its payload.
    assert promise_work.raise_send_approval("co-a", job) == {"approval_id": "ap-0"}
    assert promise_work.raise_send_approval("co-a", {**job, "approval_id": "ap-0"}) == {"approval_id": "ap-0"}
    assert len(approvals) == 1


def test_no_approval_when_the_mailbox_is_unclear(db, approvals):
    db.tables["gmail_sync_state"] = [
        {"company_id": "co-a", "account_ref": "a@co.com", "enabled": True},
        {"company_id": "co-a", "account_ref": "b@co.com", "enabled": True}]
    out = promise_work.raise_send_approval("co-a", {"id": "job-1", "source": SOURCE, "email_draft": EMAIL})
    assert "mailboxes" in out["reason"] and approvals == []


# ── Delivery ─────────────────────────────────────────────────────────────────

@pytest.fixture
def delivery(monkeypatch, db):
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    from app.services.content.document_service import DocumentService
    from app.services.social import digest_delivery
    sent, registered = [], []
    monkeypatch.setattr(ResearchDeliverableService, "write_doc", lambda _s, cid, **kw: {
        "report_id": kw["report_id"], "title": kw["title"],
        "files": [{"name": "content.md", "format": "markdown"}]})
    monkeypatch.setattr(DocumentService, "register_deliverables",
                        lambda _s, cid, arts: registered.extend(arts) or len(arts))
    monkeypatch.setattr(digest_delivery, "deliver",
                        lambda *a, **k: sent.append((a, k)) or {"chat": True})
    return sent, registered


def test_delivery_queues_the_send_and_says_so(db, approvals, delivery):
    sent, registered = delivery
    db.tables["proactive_work"] = [{"id": "job-1", "company_id": "co-a", "lease_token": "t"}]
    job = {"id": "job-1", "company_id": "co-a", "lease_token": "t", "title": "Q3 pricing comparison",
           "summary": "Prepared the comparison and a covering email.", "markdown": "Comparison...",
           "source": SOURCE, "email_draft": EMAIL, "prepared_by": "Riley (research analyst)",
           "artifacts": [{"url": "https://docs.google.com/deck", "name": "Deck", "external": True},
                         {"url": "/files/sheet.xlsx", "name": "sheet.xlsx"}]}
    assert work.ProactiveWorkService()._deliver({"id": "co-a", "name": "Orgos"}, job)
    (args, kwargs), = sent
    assert "*Ready to send:*" in args[2] and "made by Riley (research analyst)" in args[2]
    assert EMAIL["body"] in kwargs["chat_body"]
    assert db.tables["proactive_work"][0]["approval_id"] == "ap-0"
    # The Drive deck was registered by its maker; only our own files are registered here.
    names = sorted(a["name"] for a in registered)
    assert names == ["content.md", "sheet.xlsx"]
    assert not any(a.get("external") for a in registered)
    assert len(approvals) == 1


def test_delivery_without_a_sendable_email_says_nothing_is_queued(db, approvals, delivery):
    sent, _ = delivery
    db.tables["proactive_work"] = [{"id": "job-2", "company_id": "co-a", "lease_token": "t"}]
    job = {"id": "job-2", "company_id": "co-a", "lease_token": "t", "title": "Deck",
           "summary": "Prepared the deck.", "markdown": "Deck outline", "source": SOURCE}
    work.ProactiveWorkService()._deliver({"id": "co-a", "name": "Orgos"}, job)
    assert "Nothing is queued to send" in sent[0][0][2] and approvals == []


# ── Sending, on approval ─────────────────────────────────────────────────────

@pytest.fixture
def mailbox(monkeypatch):
    calls, outcome = [], {"success": True}

    class Actions:
        async def execute(self, company_id, provider, action, props, *, account_ref=None):
            calls.append({"action": action, "props": props, "account_ref": account_ref})
            return dict(outcome)

    import app.services.integrations.integration_action_service as actions
    monkeypatch.setattr(actions, "IntegrationActionService", Actions)
    return calls, outcome


def _approver(monkeypatch):
    from app.services.workflow.approval_service import ApprovalService
    from app.repositories.commitment_repository import CommitmentRepository
    closed = []
    monkeypatch.setattr(CommitmentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(CommitmentRepository, "resolve",
                        lambda self, cid, company, status: closed.append((cid, company, status)) or {"id": cid})
    return ApprovalService.__new__(ApprovalService), closed


def test_approving_sends_in_the_thread_and_closes_the_promise(monkeypatch, mailbox):
    calls, _ = mailbox
    svc, closed = _approver(monkeypatch)
    payload = {"company_id": "co-a", "to": "rohan@client.com", "subject": EMAIL["subject"],
               "body": EMAIL["body"], "thread_id": "t-1", "reply_account_ref": "",
               "commitment_id": "p1"}
    result = svc._execute_approved({"type": "promise_reply", "company_id": "co-a", "payload": payload})
    assert result["status"] == "sent"
    assert calls[0]["action"] == "email.reply_to_thread"
    assert calls[0]["props"]["recipient_email"] == "rohan@client.com"
    assert closed == [("p1", "co-a", "done")]


def test_a_failed_send_leaves_the_promise_open(monkeypatch, mailbox):
    _, outcome = mailbox
    outcome.update(success=False, error="token expired")
    svc, closed = _approver(monkeypatch)
    payload = {"company_id": "co-a", "to": "rohan@client.com", "subject": "S", "body": EMAIL["body"],
               "reply_account_ref": "", "commitment_id": "p1"}
    result = svc._execute_promise_reply(payload)
    assert result["status"] == "not_sent" and closed == []


def test_no_settled_mailbox_means_no_send(monkeypatch, mailbox):
    calls, _ = mailbox
    svc, closed = _approver(monkeypatch)
    result = svc._execute_promise_reply({"company_id": "co-a", "to": "r@c.com", "body": EMAIL["body"],
                                         "subject": "S", "reply_account_ref": None})
    assert result["status"] == "not_sent" and calls == [] and closed == []


def test_the_approval_card_shows_what_was_promised():
    from app.services.workflow.approval_service import ApprovalService
    detail = ApprovalService._approval_detail("promise_reply", {
        "to": "rohan@client.com", "promised": SOURCE["quote"], "body": EMAIL["body"]})
    assert detail.startswith("Send to rohan@client.com")
    assert SOURCE["quote"] in detail and "Q3 pricing comparison" in detail


# ── Reminding ────────────────────────────────────────────────────────────────

@pytest.fixture
def reminder_env(monkeypatch, db):
    db.tables["commitments"] = [
        {"id": "p1", "company_id": "co-a", "origin": "sent_email", "status": "open",
         "description": "Send Rohan the Q3 pricing comparison", "due_date": "2026-09-26",
         "counterparty": "rohan@client.com", "counterparty_name": "Rohan", "reminded_for": None},
        {"id": "p2", "company_id": "co-a", "origin": "sent_email", "status": "open",
         "description": "Intro Priya to Sam", "due_date": "2026-09-30",
         "counterparty": "priya@x.com", "reminded_for": None},
        {"id": "p3", "company_id": "co-a", "origin": "chat", "status": "open",
         "description": "Chat follow-up", "due_date": "2026-09-26"},
    ]
    db.tables["proactive_work"] = [{"company_id": "co-a", "source_key": "commitment:p1",
                                    "status": "delivered", "title": "Q3", "approval_id": "ap-9"}]
    db.tables["approvals"] = [{"id": "ap-9", "company_id": "co-a", "status": "pending"}]
    clock = {"now": datetime(2026, 9, 25, 10, 0)}
    monkeypatch.setattr("app.services.company.company_clock.local_now",
                        lambda *_a, **_k: clock["now"])
    sent, outcome = [], {"chat": True}
    from app.services.social import digest_delivery
    monkeypatch.setattr(digest_delivery, "deliver",
                        lambda *a, **k: sent.append((a, k)) or dict(outcome))
    return clock, sent, outcome


def test_reminds_once_the_day_before_with_where_it_stands(db, reminder_env):
    clock, sent, _ = reminder_env
    svc = reminders.PromiseReminder()
    assert svc.run("co-a", company={"id": "co-a", "name": "Orgos"}) == 1
    body = sent[0][0][2]
    assert "Tomorrow" in body and "Send Rohan the Q3 pricing comparison (to Rohan)" in body
    assert "Draft ready - approve it" in body
    assert "Intro Priya" not in body and "Chat follow-up" not in body
    assert sent[0][1]["broadcast"] is False
    assert db.tables["commitments"][0]["reminded_for"] == "2026-09-26"
    # The same deadline is never repeated...
    assert svc.run("co-a", company={"id": "co-a"}) == 0
    # ...but a moved one is.
    db.tables["commitments"][0]["due_date"] = "2026-09-25"
    assert svc.run("co-a", company={"id": "co-a"}) == 1
    assert "Today" in sent[-1][0][2]


def test_no_reminder_at_night_or_when_nothing_took_it(db, reminder_env):
    clock, sent, outcome = reminder_env
    clock["now"] = datetime(2026, 9, 25, 0, 30)
    assert reminders.PromiseReminder().run("co-a", company={"id": "co-a"}) == 0 and sent == []
    clock["now"] = datetime(2026, 9, 25, 11, 0)
    outcome.clear()
    assert reminders.PromiseReminder().run("co-a", company={"id": "co-a"}) == 0
    assert db.tables["commitments"][0]["reminded_for"] is None      # retried next pass


def test_status_lines_cover_every_state():
    status = reminders.PromiseReminder._status
    assert status(None).startswith("Not prepared yet")
    assert status({"status": "researching"}) == "Alex is preparing it now."
    assert status({"status": "delivered", "title": "Deck"}).startswith("Prepared: Deck")
    assert status({"status": "delivered", "approval_status": "approved"}).startswith("Approved")
    assert status({"status": "failed"}).endswith("it needs you.")
    assert reminders.PromiseReminder._when("2026-09-25", date(2026, 9, 25)) == "today"
