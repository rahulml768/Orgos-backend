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


# ── The gate ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label", ["CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS", "SPAM"])
def test_gmails_bulk_tabs_are_refused_without_asking_a_model(monkeypatch, label):
    _model(monkeypatch, AssertionError("no model call for bulk tabs"))
    worth, why = gate.worth_preparing({**PERSON, "labels": ["INBOX", label]})
    assert worth is False and why.startswith("Gmail filed it under")


@pytest.mark.parametrize("category", ["marketing", "newsletter", "account_notice", "receipt",
                                      "social", "other", "person-ish", ""])
def test_only_work_categories_pass(monkeypatch, category):
    _model(monkeypatch, {"category": category, "why": "a sign-up confirmation"})
    worth, why = gate.worth_preparing(PROMO)
    assert worth is False
    assert "a sign-up confirmation" in why


@pytest.mark.parametrize("category", sorted(gate.WORK))
def test_people_waiting_alerts_and_obligations_pass(monkeypatch, category):
    calls = []
    _model(monkeypatch, {"category": category, "why": "asked for pricing"}, calls)
    assert gate.worth_preparing(PERSON) == (True, f"{category.replace('_', ' ')}: asked for pricing")
    # The model sees what makes mass mail recognisable, not just the words.
    assert calls[0]["bulk_headers"] == [] and calls[0]["sent_to_how_many"] == 1


def test_an_unreadable_answer_is_not_work_and_a_failed_call_is_retried(monkeypatch):
    _model(monkeypatch, "sure, looks important")
    assert gate.worth_preparing(PERSON)[0] is False
    _model(monkeypatch, RuntimeError("provider down"))
    with pytest.raises(RuntimeError):
        gate.worth_preparing(PERSON)


# ── Queueing ─────────────────────────────────────────────────────────────────

@pytest.fixture
def queue(monkeypatch):
    db = DB()
    monkeypatch.setattr(work, "supabase", db)
    return work.ProactiveWorkService(), db


def test_mail_that_is_not_work_is_recorded_as_ignored_and_never_asked_again(queue, monkeypatch):
    svc, db = queue
    asked = []
    verdicts = {"inbox:a": (True, "person waiting: asked for pricing"),
                "inbox:b": (False, "account notice: a sign-up confirmation")}
    monkeypatch.setattr(svc, "_worth_preparing",
                        lambda src: asked.append(src["key"]) or verdicts[src["key"]])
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

    def down(_src):
        raise RuntimeError("provider down")

    monkeypatch.setattr(svc, "_worth_preparing", down)
    svc._enqueue("co-a", [PERSON])
    assert db.tables.get("proactive_work", []) == []            # asked again next tick

    monkeypatch.setattr(svc, "_worth_preparing", lambda _src: (True, "person waiting"))
    many = [{**PERSON, "key": f"inbox:{i}"} for i in range(svc.GATE_PER_TICK + 3)]
    svc._enqueue("co-a", many)
    assert len(db.tables["proactive_work"]) == svc.GATE_PER_TICK


def test_promises_and_reports_are_not_put_through_the_mail_gate(queue, monkeypatch):
    svc, db = queue
    monkeypatch.setattr(svc, "_worth_preparing", lambda _src: pytest.fail("not inbox mail"))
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


def test_a_tool_relaying_one_persons_comment_is_still_a_person(monkeypatch):
    relayed = {**PROMO, "labels": ["INBOX", "CATEGORY_FORUMS"], "reply_to": "rachel-x1@basecamp.com"}
    calls = []
    _model(monkeypatch, {"category": "person_waiting", "why": "Rachel asked for the date"}, calls)
    assert gate.worth_preparing(relayed)[0] is True          # asked, not refused by label
    assert calls[0]["reply_to_a_person"] == "rachel-x1@basecamp.com"


def test_reply_drafts_refuse_broadcasts_but_not_relayed_people():
    from app.services.inbox.inbound_reply_service import mass_mail_reason
    promo = {"raw": {"labelIds": ["CATEGORY_PROMOTIONS"]}}
    tool = {"raw": {"signals": {"bulk": ["list-unsubscribe", "feedback-id"]}}}
    assert "Promotions" in mass_mail_reason(promo)
    assert "list-unsubscribe" in mass_mail_reason(tool)
    assert mass_mail_reason({**tool, "reply_to": "rachel-x1@basecamp.com"}) is None
    assert mass_mail_reason({"raw": {"signals": {"bulk": ["feedback-id"]}}}) is None
    assert mass_mail_reason({"raw": {}}) is None                      # forwarded mail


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
    monkeypatch.setattr(svc, "_worth_preparing", lambda _s: (False, "account notice: sign-up"))
    monkeypatch.setattr(svc, "_research", lambda *_: pytest.fail("not work - never researched"))
    svc.run_for_company("co-a", company={"id": "co-a"})
    row = db.tables["proactive_work"][0]
    assert row["status"] == "ignored" and row["reason"] == "Not work: account notice: sign-up"

    # Mail the gate already passed is not asked a second time.
    monkeypatch.setattr(svc, "_worth_preparing", lambda _s: pytest.fail("already gated"))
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
    monkeypatch.setattr(svc, "_worth_preparing", lambda _s: (True, "person waiting"))
    svc._enqueue("co-a", [PERSON, {"kind": "report", "key": "report:r1"}])
    rows = {r["source_key"]: r for r in db.tables["proactive_work"]}
    assert rows["inbox:a"]["source"]["gated"] is True
    assert "gated" not in rows["report:r1"]["source"]
