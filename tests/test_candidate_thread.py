"""The thread with a candidate.

Everything we send a candidate leaves from the PLATFORM's mailbox, so when they hit reply
it arrives with us and not with the hiring company - into an inbox nobody read. The people
most likely to reply are the ones who care most, and they were the ones being dropped.
"""

import pytest

from app.core.email import candidate_reply_to
from app.repositories.candidate_message_repository import (
    INBOUND, OUTBOUND, CandidateMessageRepository)


@pytest.fixture(autouse=True)
def _platform_mailbox(monkeypatch):
    # The address comes from SMTP_FROM, which CI does not set: these passed only on a machine
    # whose .env had one, and failed the first push that touched app/core/email.py.
    monkeypatch.setattr("app.core.email.SMTP_FROM", "team@example.com")


def _repo(rows=None):
    repo = CandidateMessageRepository.__new__(CandidateMessageRepository)
    repo._table = "candidate_messages"
    store = list(rows or [])
    repo.thread = lambda cid, limit=100: [r for r in store if r["candidate_id"] == cid][:limit]
    return repo, store


def _msg(direction, subject, body, when, cid="c1"):
    key = "sent_at" if direction == OUTBOUND else "received_at"
    return {"candidate_id": cid, "direction": direction, "subject": subject,
            "body": body, key: when, "created_at": when}


# ── Who a reply belongs to ───────────────────────────────────────────────────

def test_a_reply_address_carries_the_candidate_it_belongs_to():
    """One mailbox receives replies from every candidate of every company. Matching them by
    sender would guess: the same person can apply to two companies, and people reply from
    whatever address they are in."""
    addr = candidate_reply_to("abc-123")

    assert addr and "+cand-abc-123@" in addr
    assert addr.count("@") == 1


def test_two_candidates_never_share_a_reply_address():
    assert candidate_reply_to("one") != candidate_reply_to("two")


def test_no_candidate_means_no_special_address():
    assert candidate_reply_to(None) is None
    assert candidate_reply_to("") is None


# ── Reading it back ──────────────────────────────────────────────────────────

def test_the_transcript_reads_in_the_order_it_was_lived():
    repo, _ = _repo([
        _msg(OUTBOUND, "We received your application", "thanks", "2026-08-01T10:00:00Z"),
        _msg(INBOUND, "Re: application", "when will I hear back?", "2026-08-02T09:00:00Z"),
        _msg(OUTBOUND, "Moving forward", "someone will write", "2026-08-03T11:00:00Z"),
    ])
    text = repo.as_transcript("c1")

    assert text.index("thanks") < text.index("when will I hear back") < text.index("someone will")


def test_the_transcript_says_which_side_spoke():
    """Whoever answers has to see what we already told them - a reply to a message nobody
    can find reads as a stranger writing in, and gets treated like one."""
    repo, _ = _repo([_msg(INBOUND, "Re:", "I have a question", "2026-08-02T09:00:00Z")])
    text = repo.as_transcript("c1")

    assert text.startswith("[2026-08-02") and "Them:" in text
    assert "I have a question" in text


def test_one_candidates_thread_never_shows_anothers():
    repo, _ = _repo([
        _msg(OUTBOUND, "yours", "for c1", "2026-08-01T10:00:00Z", cid="c1"),
        _msg(OUTBOUND, "theirs", "for c2", "2026-08-01T10:00:00Z", cid="c2"),
    ])
    assert "for c2" not in repo.as_transcript("c1")


def test_last_inbound_is_the_most_recent_one_they_sent():
    repo, _ = _repo([
        _msg(INBOUND, "Re:", "first", "2026-08-01T10:00:00Z"),
        _msg(OUTBOUND, "reply", "answered", "2026-08-02T10:00:00Z"),
        _msg(INBOUND, "Re:", "second", "2026-08-03T10:00:00Z"),
    ])
    assert repo.last_inbound_at("c1") == "2026-08-03T10:00:00Z"


def test_a_thread_with_nothing_in_it_is_empty_not_an_error():
    repo, _ = _repo([])
    assert repo.as_transcript("c1") == ""
    assert repo.last_inbound_at("c1") is None


# ── The notice service puts what it sends on the thread ──────────────────────

def test_every_notice_is_threaded(monkeypatch):
    from app.services.hiring.candidate_notice_service import CandidateNoticeService

    threaded = []

    class FakeRepo:
        def record(self, company_id, candidate_id, **kw):
            threaded.append({"candidate_id": candidate_id, **kw})
            return {"id": "m1"}

    monkeypatch.setattr(
        "app.repositories.candidate_message_repository.CandidateMessageRepository", FakeRepo)

    svc = CandidateNoticeService.__new__(CandidateNoticeService)
    svc._cands = type("C", (), {"patch": lambda s, cid, data: None})()
    svc._reqs = type("R", (), {"get_by_id": lambda s, rid: {"title": "QA Engineer"}})()
    svc._send = lambda notice, **kw: True

    cand = {"id": "c1", "company_id": "co1", "requisition_id": "r1", "kind": "human",
            "name": "Priya", "scorecard": {}, "profile": {"email": "p@example.com"}}
    svc.notify(cand, "rejected", company_name="Acme")

    assert threaded and threaded[0]["direction"] == OUTBOUND
    assert threaded[0]["kind"] == "rejected"
    assert threaded[0]["address"] == "p@example.com"
    assert "QA Engineer" in threaded[0]["subject"]
