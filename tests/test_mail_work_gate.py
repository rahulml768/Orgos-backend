"""Surfaced is not the same as work: promotions, sign-up mail and appeals get no drafts."""
import json
from types import SimpleNamespace

import pytest

from app.services.company import proactive_work_service as work
from app.services.inbox import mail_work_gate as gate
from tests.fake_supabase import DB

PERSON = {"kind": "inbox", "key": "inbox:a", "id": "m1", "title": "Pricing for 8 seats?",
          "sender": "rohan@client.com", "content": "Hi Rahul, can you send pricing for 8 seats?",
          "labels": ["INBOX", "IMPORTANT"], "bulk": [], "to_count": 1}
PROMO = {"kind": "inbox", "key": "inbox:b", "id": "m2", "title": "Welcome to HirisTech!",
         "sender": "hello@hiristech.com", "content": "Thanks for signing up. Sign in to start.",
         "labels": ["INBOX"], "bulk": ["list-unsubscribe"], "to_count": 1}


def _model(monkeypatch, answer, calls=None):
    def call(**kwargs):
        if calls is not None:
            calls.append(json.loads(kwargs["messages"][-1]["content"]))
        if isinstance(answer, Exception):
            raise answer
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", call)


# ── The gate: decided from content, with structure and history as hints ─────

def test_gmail_tabs_and_bulk_headers_are_hints_not_verdicts(monkeypatch):
    calls = []
    _model(monkeypatch, {"category": "platform_message", "why": "a recruiter asked for a call"},
           calls)
    promo_tab = {**PERSON, "labels": ["INBOX", "CATEGORY_PROMOTIONS"], "bulk": ["list-unsubscribe"]}
    worth, why, category = gate.worth_preparing(promo_tab)
    assert worth is True and category == "platform_message"
    assert calls[0]["gmail_labels"] == ["INBOX", "CATEGORY_PROMOTIONS"]
    assert calls[0]["bulk_headers"] == ["list-unsubscribe"]


@pytest.mark.parametrize("category", ["marketing", "newsletter", "account_notice", "receipt",
                                      "social", "other", "person-ish", ""])
def test_only_work_categories_pass(monkeypatch, category):
    _model(monkeypatch, {"category": category, "why": "a sign-up confirmation"})
    worth, why, _ = gate.worth_preparing(PROMO)
    assert worth is False
    assert "a sign-up confirmation" in why


@pytest.mark.parametrize("category", sorted(gate.WORK))
def test_people_platform_messages_alerts_and_obligations_pass(monkeypatch, category):
    calls = []
    _model(monkeypatch, {"category": category, "why": "asked for pricing"}, calls)
    assert gate.worth_preparing(PERSON) == (
        True, f"{category.replace('_', ' ')}: asked for pricing", category)
    assert calls[0]["sent_to_how_many"] == 1


def test_an_unreadable_answer_is_not_work_and_a_failed_call_is_retried(monkeypatch):
    _model(monkeypatch, "sure, looks important")
    assert gate.worth_preparing(PERSON)[0] is False
    _model(monkeypatch, RuntimeError("provider down"))
    with pytest.raises(RuntimeError):
        gate.worth_preparing(PERSON)


def _hirist(i, job):
    return {"id": f"h{i}", "company_id": "co-a", "source": "inbox",
            "original_from": "info@hirist.tech", "received_at": f"2099-01-{i + 1:02d}T10:00:00+00:00",
            "raw": {"TextBody": f"Hi Rahul Mittal, Opportunity at {job} looks like a strong fit. "
                                "Node.js Developer. 3-7 Yrs. Chandigarh. Apply now on hirist."}}


def test_sender_history_is_learned_from_this_mailbox(monkeypatch):
    db = DB()
    monkeypatch.setattr("app.db.client.supabase", db)
    db.tables["inbound_emails"] = [_hirist(i, "WITS Innovation Lab") for i in range(9)] + [
        {"id": "c1", "company_id": "co-a", "source": "inbox", "original_from": "rohan@client.com",
         "received_at": "2099-01-02T10:00:00+00:00", "raw": {"TextBody": "Can we move the call?"}},
        {"id": "s1", "company_id": "co-a", "source": "sent", "original_to": "rohan@client.com",
         "raw": {"TextBody": "Sure"}},
        {"id": "x1", "company_id": "co-b", "source": "sent", "original_to": "info@hirist.tech",
         "raw": {}},
    ]
    body = _hirist(9, "Uengage Services")["raw"]["TextBody"]
    template = gate.sender_history("co-a", "info@hirist.tech", body)
    assert template == {"messages_last_60_days": 10, "near_identical": 9,
                        "owner_has_written_to": False}      # another workspace's mail ignored
    person = gate.sender_history("co-a", "Rohan@Client.com", "Can we do Friday instead?",
                                 exclude_id="c1")
    assert person == {"messages_last_60_days": 1, "near_identical": 0,
                      "owner_has_written_to": True}
    assert gate.sender_history(None, "a@b.com", "x") == {}

    calls = []
    _model(monkeypatch, {"category": "marketing", "why": "a repeated job alert"}, calls)
    gate.worth_preparing({**PROMO, "sender": "info@hirist.tech", "content": body},
                         company_id="co-a")
    assert calls[0]["sender_history"]["near_identical"] == 9


# ── Queueing ─────────────────────────────────────────────────────────────────

@pytest.fixture
def queue(monkeypatch):
    db = DB()
    monkeypatch.setattr(work, "supabase", db)
    return work.ProactiveWorkService(), db


def test_mail_that_is_not_work_is_recorded_as_ignored_and_never_asked_again(queue, monkeypatch):
    svc, db = queue
    asked = []
    verdicts = {"inbox:a": (True, "person waiting: asked for pricing", "person_waiting"),
                "inbox:b": (False, "account notice: a sign-up confirmation", "account_notice")}
    monkeypatch.setattr(svc, "_worth_preparing",
                        lambda src, _cid=None: asked.append(src["key"]) or verdicts[src["key"]])
    svc._enqueue("co-a", [PERSON, PROMO])
    rows = {r["source_key"]: r for r in db.tables["proactive_work"]}
    assert "status" not in rows["inbox:a"]                      # queued as pending
    assert rows["inbox:b"]["status"] == "ignored"
    assert rows["inbox:b"]["reason"] == "Not work: account notice: a sign-up confirmation"
    svc._enqueue("co-a", [PERSON, PROMO])
    assert asked == ["inbox:a", "inbox:b"]                      # each asked once
    assert len(db.tables["proactive_work"]) == 2


def test_unchecked_mail_is_not_queued_and_the_gate_is_bounded(queue, monkeypatch):
    svc, db = queue

    def down(_src, _cid=None):
        raise RuntimeError("provider down")

    monkeypatch.setattr(svc, "_worth_preparing", down)
    svc._enqueue("co-a", [PERSON])
    assert db.tables.get("proactive_work", []) == []            # asked again next tick

    monkeypatch.setattr(svc, "_worth_preparing", lambda _src, _cid=None: (True, "person waiting", "person_waiting"))
    many = [{**PERSON, "key": f"inbox:{i}"} for i in range(svc.GATE_PER_TICK + 3)]
    svc._enqueue("co-a", many)
    assert len(db.tables["proactive_work"]) == svc.GATE_PER_TICK


def test_promises_and_reports_are_not_put_through_the_mail_gate(queue, monkeypatch):
    svc, db = queue
    monkeypatch.setattr(svc, "_worth_preparing", lambda _src, _cid=None: pytest.fail("not inbox mail"))
    svc._enqueue("co-a", [{"kind": "commitment", "key": "commitment:p1"},
                          {"kind": "report", "key": "report:r1"}])
    assert {r["source_key"] for r in db.tables["proactive_work"]} == {"commitment:p1", "report:r1"}


def test_inbox_sources_carry_what_the_gate_reads(queue, monkeypatch):
    svc, db = queue
    monkeypatch.setattr(svc, "_mailbox_enabled", lambda *_: True)
    monkeypatch.setattr(svc, "_promises_enabled", lambda *_: False)
    monkeypatch.setattr("app.services.company.proactive_service.ProactiveService._actionable_shelf",
                        lambda *_: [])
    db.tables["inbound_emails"] = [{
        "id": "m2", "company_id": "co-a", "source": "inbox", "attention": "surface",
        "received_at": "2099-01-01T00:00:00+00:00", "subject": "Welcome to HirisTech!",
        "original_from": "hello@hiristech.com",
        "raw": {"TextBody": "Thanks for signing up.", "labelIds": ["INBOX", "CATEGORY_UPDATES"],
                "signals": {"bulk": ["list-unsubscribe", "feedback-id"], "to_count": 1}}}]
    [source] = svc._sources("co-a")
    assert source["labels"] == ["INBOX", "CATEGORY_UPDATES"]
    assert source["bulk"] == ["list-unsubscribe", "feedback-id"] and source["to_count"] == 1


def test_alex_is_told_mass_mail_is_never_work():
    for phrase in ("fundraising or NGO appeals", "sign-up / sign-in",
                   "Never draft a reply to mass mail",
                   "ONLY when a specific person"):
        assert phrase in work.WORK_PROMPT


def test_the_model_sees_who_a_relayed_message_comes_from(monkeypatch):
    relayed = {**PROMO, "reply_to": "rachel-x1@basecamp.com"}
    calls = []
    _model(monkeypatch, {"category": "person_waiting", "why": "Rachel asked for the date"}, calls)
    assert gate.worth_preparing(relayed)[0] is True
    assert calls[0]["reply_to"] == "rachel-x1@basecamp.com"


ROW = {"id": "m9", "company_id": "co-a", "source": "inbox", "original_from": "info@hirist.tech",
       "subject": "Hiring | Node.js Developer", "raw": {"TextBody": "Hi Rahul, Opportunity at WITS"}}


@pytest.mark.parametrize("category,expected", [
    ("person_waiting", None),
    ("platform_message", "answer it on the platform"),
    ("marketing", "nobody is waiting on an email reply"),
    ("account_notice", "nobody is waiting on an email reply"),
])
def test_email_replies_are_drafted_only_for_a_person_writing_directly(monkeypatch, category,
                                                                        expected):
    from app.services.inbox.inbound_reply_service import InboundReplyService
    _model(monkeypatch, {"category": category, "why": "because"})
    reason = InboundReplyService._not_a_direct_email(ROW)
    assert (reason is None) if expected is None else reason.startswith(expected)


def test_forwarded_mail_is_never_second_guessed(monkeypatch):
    from app.services.inbox.inbound_reply_service import InboundReplyService
    _model(monkeypatch, AssertionError("forwarding it was the founder asking"))
    assert InboundReplyService._not_a_direct_email({**ROW, "source": "forward"}) is None


def test_mail_queued_before_the_gate_is_asked_before_research(queue, monkeypatch):
    svc, db = queue
    import copy
    from types import SimpleNamespace
    monkeypatch.setattr("app.services.company.guardrail_service.GuardrailService.get_guardrails",
                        lambda *_: {"monitoring_enabled": True})
    monkeypatch.setattr(svc, "_sources", lambda *_: [])
    monkeypatch.setattr(svc, "_mailbox_enabled", lambda *_: True)
    db.tables["proactive_work"] = [
        {"id": "old", "company_id": "co-a", "source_kind": "inbox", "status": "pending",
         "attempts": 0, "delivery_attempts": 0, "source": PROMO, "source_key": "inbox:b"}]

    def claim(_name, _args):
        row = next((r for r in db.tables["proactive_work"] if r["status"] == "pending"), None)
        if row:
            row.update(status="researching", lease_token="t")
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=[copy.deepcopy(row)] if row else []))

    db.rpc = claim
    monkeypatch.setattr(svc, "_worth_preparing", lambda _s, _cid=None: (False, "account notice: sign-up", "account_notice"))
    monkeypatch.setattr(svc, "_research", lambda *_: pytest.fail("not work - never researched"))
    svc.run_for_company("co-a", company={"id": "co-a"})
    row = db.tables["proactive_work"][0]
    assert row["status"] == "ignored" and row["reason"] == "Not work: account notice: sign-up"

    # Mail the gate already passed is not asked a second time.
    monkeypatch.setattr(svc, "_worth_preparing", lambda _s, _cid=None: pytest.fail("already gated"))
    researched = []
    monkeypatch.setattr(svc, "_research", lambda *_: researched.append(1) or {
        "status": "no_work", "reason": "Handled"})
    db.tables["proactive_work"] = [
        {"id": "new", "company_id": "co-a", "source_kind": "inbox", "status": "pending",
         "attempts": 0, "delivery_attempts": 0, "source": {**PERSON, "gated": True},
         "source_key": "inbox:a"}]
    svc.run_for_company("co-a", company={"id": "co-a"})
    assert researched == [1]


def test_enqueued_mail_is_marked_as_gated(queue, monkeypatch):
    svc, db = queue
    monkeypatch.setattr(svc, "_worth_preparing", lambda _s, _cid=None: (True, "person waiting", "person_waiting"))
    svc._enqueue("co-a", [PERSON, {"kind": "report", "key": "report:r1"}])
    rows = {r["source_key"]: r for r in db.tables["proactive_work"]}
    assert rows["inbox:a"]["source"]["gated"] is True
    assert "gated" not in rows["report:r1"]["source"]
