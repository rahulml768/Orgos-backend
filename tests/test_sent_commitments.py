"""Promises the founder made in sent mail -> ledger -> prepared work, under its own consent."""
import copy
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.email_text import latest_text
from app.services.inbox import sent_commitment_service as promises
from app.services.inbox.sent_commitment_service import SentCommitmentReader
from tests.fake_supabase import DB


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
    # The sent fixture is intentionally fresh on this date. Freeze only this
    # reader's clock so its real lookback query remains stable as time passes.
    class FixtureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = datetime(2026, 9, 25, 10, tzinfo=timezone.utc)
            return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)

    monkeypatch.setattr(promises, "datetime", FixtureDatetime)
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
        "due": "2026-09-26", "kind": "deliverable", "certainty": "definite"}], "settled": []}, prompts)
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
    for item in items:
        item["certainty"] = "definite"      # the first two are refused for their quote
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


def test_sent_mail_outside_the_lookback_is_not_read(env, monkeypatch):
    reader, db = env
    row = db.tables["inbound_emails"][0]
    row["received_at"] = (
        promises.datetime.now(timezone.utc)
        - timedelta(days=promises.LOOKBACK_DAYS, seconds=1)
    ).isoformat()
    monkeypatch.setattr(
        SentCommitmentReader, "_ask",
        staticmethod(lambda *_: pytest.fail("Expired sent mail must not reach the model")),
    )

    assert reader.run("co-a") == {"read": 0, "promises": 0, "settled": 0, "failed": 0}
    assert row["commitments_read_at"] is None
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


def test_without_gmail_nothing_is_turned_on(env, monkeypatch):
    _, db = env
    monkeypatch.setattr(promises, "_primary_gmail", lambda *_: None)
    db.tables["gmail_sync_state"] = [{"id": "s1", "company_id": "co-b", "enabled": False}]
    out = promises.set_enabled("co-b", True)
    assert out == {"ready": True, "gmail_connected": False, "available": False, "enabled": False}
    assert not db.tables["gmail_sync_state"][0].get("commitments_enabled")


def test_opting_in_turns_on_reading_for_the_primary_account_only(env, monkeypatch):
    _, db = env
    monkeypatch.setattr(promises, "_primary_gmail", lambda *_: {"account_ref": "asha@co.com"})
    enabled = []

    def enable_for(company_id, *, account_ref=""):
        enabled.append(account_ref)
        db.tables["gmail_sync_state"].append(
            {"id": "s9", "company_id": company_id, "account_ref": account_ref, "enabled": True})
        return {"id": "s9"}

    monkeypatch.setattr("app.services.inbox.gmail_inbox_sync.enable_for", enable_for)
    db.tables["gmail_sync_state"] = []
    out = promises.set_enabled("co-b", True)
    assert enabled == ["asha@co.com"]
    assert out == {"ready": True, "gmail_connected": True, "available": True, "enabled": True}
    assert db.tables["gmail_sync_state"][0]["commitments_enabled"] is True


def test_off_stops_every_mailbox_and_leaves_inbox_reading_alone(env, monkeypatch):
    _, db = env
    monkeypatch.setattr(promises, "_primary_gmail", lambda *_: {"account_ref": ""})
    monkeypatch.setattr("app.services.inbox.gmail_inbox_sync.enable_for",
                        lambda *a, **k: pytest.fail("reading is already on"))
    db.tables["gmail_sync_state"] = [
        {"id": "s1", "company_id": "co-b", "enabled": True, "commitments_enabled": False},
        {"id": "s2", "company_id": "co-b", "enabled": False, "commitments_enabled": True}]
    assert promises.set_enabled("co-b", True)["enabled"] is True
    promises.set_enabled("co-b", False)
    assert not any(r["commitments_enabled"] for r in db.tables["gmail_sync_state"])
    assert db.tables["gmail_sync_state"][0]["enabled"] is True


def test_status_says_when_the_migration_is_missing(env, monkeypatch):
    monkeypatch.setattr(promises, "_primary_gmail", lambda *_: {"account_ref": ""})

    class Broken:
        def table(self, _name):
            raise RuntimeError('column "commitments_enabled" does not exist')

    monkeypatch.setattr(promises, "supabase", Broken())
    assert promises.status("co-b") == {"ready": False, "gmail_connected": True,
                                       "available": False, "enabled": False}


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


# ── Things that are not promises ─────────────────────────────────────────────

OFFERS = (
    "Happy to share the deck if useful.",
    "If you want I can send the pricing sheet.",
    "Feel free to ping me for the numbers.",
    "Should I set up a call next week?",
    "I can help with the onboarding plan.",
)


def test_offers_questions_and_unsure_promises_are_not_recorded():
    text = " ".join(OFFERS) + " I'll send you the Q3 pricing comparison by Friday."
    items = [{"what": f"Do thing {i}", "quote": q, "kind": "other", "certainty": "definite"}
             for i, q in enumerate(OFFERS)]
    items += [
        {"what": "Send the comparison", "quote": "I'll send you the Q3 pricing comparison by Friday.",
         "kind": "deliverable"},                                   # certainty missing
        {"what": "Send the comparison", "quote": "I'll send you the Q3 pricing comparison by Friday.",
         "kind": "deliverable", "certainty": "maybe"},
    ]
    assert SentCommitmentReader.valid_promises(items, text, date(2026, 9, 24)) == []
    real = [{"what": "Send Rohan the comparison", "kind": "deliverable", "certainty": "definite",
             "quote": "I'll send you the Q3 pricing comparison by Friday."}]
    assert len(SentCommitmentReader.valid_promises(real, text, date(2026, 9, 24))) == 1


def test_a_promise_followed_by_let_me_know_is_still_a_promise():
    quote = "I'll send the deck on Friday, let me know if you need anything else."
    items = [{"what": "Send the deck", "quote": quote, "kind": "deliverable", "certainty": "definite"}]
    assert len(SentCommitmentReader.valid_promises(items, quote, date(2026, 9, 24))) == 1


@pytest.mark.parametrize("change,reason", [
    ({"raw": {"signals": {"bulk": ["list-unsubscribe"]}}}, "mailing tool"),
    ({"subject": "Accepted: Weekly sync @ Tue"}, "calendar"),
    ({"subject": "Automatic reply: Re: pricing"}, "automatic reply"),
])
def test_broadcasts_and_automatic_mail_are_never_read_for_promises(env, monkeypatch, change, reason):
    reader, db = env
    row = db.tables["inbound_emails"][0]
    if "raw" in change:
        row["raw"] = {**row["raw"], **change["raw"]}
    else:
        row.update(change)
    assert reason in promises.not_a_conversation(row)
    answer(monkeypatch, None)                  # a model call would count as a failure
    assert reader.run("co-a")["read"] == 1
    assert db.tables["commitments"] == []
    assert promises.not_a_conversation(SENT) is None


def test_a_group_email_is_read_and_the_model_is_told_how_many_it_went_to(env, monkeypatch):
    reader, db = env
    row = db.tables["inbound_emails"][0]
    row["raw"] = {**row["raw"], "signals": {"to_count": 12}}
    assert promises.not_a_conversation(row) is None      # a promise to a group is still one
    prompts = []
    answer(monkeypatch, {"promises": [], "settled": []}, prompts)
    reader.run("co-a")
    assert "sent to how many people: 12" in prompts[0]
