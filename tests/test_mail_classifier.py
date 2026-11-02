"""One verdict per message, read by everything that acts on mail.

The cases are the founder's own "Waiting on a reply" list: a crowdfunding appeal, F6S and
LinkedIn post notices, a hackathon mailer, a hirist job alert - and a GitHub notification
Alex asked "which address should I reply from?" about.
"""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.inbox import mail_work_gate as gate
from tests.fake_supabase import DB

RECENT = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()


def _row(i, sender, subject, body, **extra):
    return {"id": f"m{i}", "company_id": "co-a", "source": "inbox", "attention": "surface",
            "is_correspondence": True, "received_at": RECENT, "thread_id": f"t{i}",
            "original_from": sender, "original_to": "rahul@agentra.live", "subject": subject,
            "raw": {"TextBody": body}, "mail_classified_at": None, "mail_category": None,
            "identity_status": None, **extra}


MAILBOX = [
    _row(1, "shashi@ketto.org", "Sanjay's Mother", "My son's heart is severely weakened. Donate."),
    _row(2, "notify@f6s.com", "New post on the SkyDeck Batch 23 page", "Koushik Bhargav posted"),
    _row(3, "info@hirist.tech", "QA Engineer at Uengage - Apply Now", "Hi Rahul, strong fit."),
    _row(4, "notifications@github.com", "agentra-0g PR #12", "merged",
         original_to="agentra-0g@noreply.github.com", identity_status="ask"),
    _row(5, "rohan@client.com", "Pricing for 8 seats?", "Hi Rahul, can you send pricing?"),
]
VERDICTS = {"shashi@ketto.org": "marketing", "notify@f6s.com": "social",
            "info@hirist.tech": "marketing", "notifications@github.com": "account_notice",
            "rohan@client.com": "person_waiting"}


@pytest.fixture
def mailbox(monkeypatch):
    db = DB()
    db.tables["inbound_emails"] = [dict(r) for r in MAILBOX]
    db.tables["open_questions"] = [{"id": "q1", "company_id": "co-a",
                                    "subject_kind": "inbound_reply_address",
                                    "subject_id": None, "answered_at": None}]
    from app.services.inbox.reply_identity_service import question_subject_id
    db.tables["open_questions"][0]["subject_id"] = question_subject_id(
        "agentra-0g@noreply.github.com")
    monkeypatch.setattr("app.db.client.supabase", db)
    from app.repositories.open_question_repository import OpenQuestionRepository
    monkeypatch.setattr(OpenQuestionRepository, "__init__",
                        lambda self: (setattr(self, "_db", db), setattr(self, "_table", "open_questions"))[0])

    def model(**kwargs):
        evidence = json.loads(kwargs["messages"][-1]["content"])
        answer = {"category": VERDICTS[evidence["from"]], "why": "because"}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=json.dumps(answer)))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", model)
    return db


def test_each_message_is_classified_once_and_the_verdict_stored(mailbox):
    counts = gate.MailClassifier().sweep()
    assert counts == {"classified": 5, "failed": 0, "not_people": 4}
    rows = {r["original_from"]: r for r in mailbox.tables["inbound_emails"]}
    assert rows["rohan@client.com"]["mail_category"] == "person_waiting"
    assert rows["rohan@client.com"]["identity_status"] is None     # still settled normally
    for sender in ("shashi@ketto.org", "notify@f6s.com", "info@hirist.tech"):
        assert rows[sender]["identity_status"] == "n/a"
        assert rows[sender]["draft_status"] == "skipped"
    assert gate.MailClassifier().sweep()["classified"] == 0        # never asked twice


def test_the_github_address_question_is_closed(mailbox):
    gate.MailClassifier().sweep()
    [q] = mailbox.tables["open_questions"]
    assert q["answered_at"] and "no one at agentra-0g@noreply.github.com" in q["answer"]


def test_the_question_stays_open_while_a_person_may_still_need_it(mailbox):
    # Maya wrote to the same address and has not been classified yet: she may need a reply
    # from it, so the question about that address is not closed on the GitHub notice's account.
    mailbox.tables["inbound_emails"].append(
        _row(6, "maya@client.com", "Re: contract", "Can you sign by Friday?",
             original_to="agentra-0g@noreply.github.com", identity_status="ask"))
    github = next(r for r in mailbox.tables["inbound_emails"] if r["id"] == "m4")
    gate.MailClassifier().classify_row(github)
    assert mailbox.tables["open_questions"][0]["answered_at"] is None


def test_the_waiting_list_shows_only_people(mailbox):
    from app.services.inbox.awaiting_reply_service import AwaitingReplyService
    gate.MailClassifier().sweep()
    mailbox.tables["graph_entities"] = [
        {"company_id": "co-a", "type": "person", "name": n, "attributes": {"emails": [a]}}
        for n, a in (("Shashi", "shashi@ketto.org"), ("Koushik via F6S", "notify@f6s.com"),
                     ("hirist.tech", "info@hirist.tech"), ("Rohan", "rohan@client.com"))]
    svc = AwaitingReplyService.__new__(AwaitingReplyService)
    svc._db = mailbox
    assert [w["who"] for w in svc.waiting("co-a")] == ["Rohan"]


def test_unclassified_mail_waits_and_forwards_are_unaffected(mailbox):
    from app.services.inbox.awaiting_reply_service import AwaitingReplyService
    mailbox.tables["inbound_emails"].append(
        _row(7, "priya@partner.com", "Fwd: intro", "Please reply to Priya", source="forward"))
    mailbox.tables["graph_entities"] = [
        {"company_id": "co-a", "type": "person", "name": n, "attributes": {"emails": [a]}}
        for n, a in (("Rohan", "rohan@client.com"), ("Priya", "priya@partner.com"))]
    svc = AwaitingReplyService.__new__(AwaitingReplyService)
    svc._db = mailbox
    assert [w["who"] for w in svc.waiting("co-a")] == ["Priya"]   # Rohan: not classified yet


def test_reply_identity_waits_for_the_verdict_and_skips_non_people(mailbox, monkeypatch):
    from app.services.inbox import reply_identity_service as ident
    monkeypatch.setattr(ident, "supabase", mailbox)
    svc = ident.ReplyIdentityService.__new__(ident.ReplyIdentityService)
    row = {**MAILBOX[4], "kind": "request"}
    assert svc.resolve(row)["identity_status"] is None                  # not classified yet
    out = svc.resolve({**MAILBOX[3], "kind": "request", "mail_category": "account_notice"})
    assert out == {"identity_status": "n/a"}


def test_the_drafter_and_proactive_work_reuse_the_stored_verdict(monkeypatch):
    from app.services.inbox.inbound_reply_service import InboundReplyService
    from app.services.company.proactive_work_service import ProactiveWorkService
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient",
                        lambda **_: pytest.fail("decided already"))
    job_alert = {**MAILBOX[2], "mail_category": "marketing", "mail_category_why": "job alert"}
    assert InboundReplyService._not_a_direct_email(job_alert).startswith("nobody is waiting")
    assert InboundReplyService._not_a_direct_email(
        {**MAILBOX[4], "mail_category": "person_waiting"}) is None
    assert ProactiveWorkService._worth_preparing(
        {"mail_category": "marketing", "mail_category_why": "job alert"}) == (
        False, "marketing: job alert", "marketing")
