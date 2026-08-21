"""Somebody who applied hears what happened to them.

Until now a candidate got one message in their whole life with us - "we received your
application" - and then nothing, unless they got an offer. The screening tick made that
worse rather than better: it reads every applicant within half an hour, so the company
knows quickly and still says nothing. A queue that is read and never answered is worse
than one nobody reached, because now the silence is a choice.
"""

import pytest

from app.services.hiring.candidate_notice_service import (
    ADVANCED, REJECTED, CandidateNoticeService)


def _svc(candidate, sent=None):
    svc = CandidateNoticeService.__new__(CandidateNoticeService)
    store = dict(candidate)
    sent = sent if sent is not None else []

    class Cands:
        def patch(self, cid, data):
            store.update(data)
            return dict(store)

    class Reqs:
        def get_by_id(self, rid):
            return {"id": rid, "title": "QA Engineer"}

    svc._cands = Cands()
    svc._reqs = Reqs()
    svc._send = lambda notice, **kw: sent.append({"notice": notice, **kw}) or True
    return svc, store, sent


def _cand(**over):
    row = {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
           "name": "Priya Raman", "stage": "sourced", "scorecard": {},
           "profile": {"email": "priya@example.com", "resume": "..."}}
    row.update(over)
    return row


# ── What a stage owes ────────────────────────────────────────────────────────

def test_a_rejection_is_always_told():
    svc, _, sent = _svc(_cand())
    out = svc.notify(_cand(), "rejected", company_name="Acme")

    assert out["sent"] is True
    assert sent[0]["notice"] == REJECTED
    assert sent[0]["to"] == "priya@example.com"


def test_passing_the_screen_is_told():
    svc, _, sent = _svc(_cand())
    assert svc.notify(_cand(), "screened", company_name="Acme")["sent"] is True
    assert sent[0]["notice"] == ADVANCED


@pytest.mark.parametrize("stage", ["sourced", "interviewed", "hired", "deployed", "onboarded"])
def test_internal_steps_owe_nothing(stage):
    """Being told "you passed our automated screen" is noise, and a candidate who hears
    from us constantly stops reading."""
    svc, _, sent = _svc(_cand())
    assert svc.notify(_cand(), stage)["sent"] is False
    assert sent == []


# ── Who can be told ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["native_agent", "external_agent"])
def test_an_agent_is_never_emailed(kind):
    """Mailing a vendor's product a rejection is not courtesy, it is a bug."""
    svc, _, sent = _svc(_cand(kind=kind))
    out = svc.notify(_cand(kind=kind), "rejected")

    assert out["sent"] is False and "inbox" in out["reason"]
    assert sent == []


def test_somebody_with_no_address_is_not_quietly_marked_as_told():
    """A gap in the record is not a reason to pretend they were answered."""
    svc, store, sent = _svc(_cand(profile={"resume": "..."}))
    out = svc.notify(_cand(profile={"resume": "..."}), "rejected")

    assert out["sent"] is False and "no email" in out["reason"]
    assert "notified" not in (store.get("scorecard") or {})


# ── Exactly once ─────────────────────────────────────────────────────────────

def test_nobody_is_rejected_twice():
    """Stages get written more than once - a retry, a correction, a second click."""
    svc, store, sent = _svc(_cand())
    first = svc.notify(_cand(), "rejected")
    again = svc.notify(store, "rejected")

    assert first["sent"] is True and again["sent"] is False
    assert again["reason"] == "already told"
    assert len(sent) == 1


def test_the_send_is_recorded_on_the_candidate():
    svc, store, _ = _svc(_cand())
    svc.notify(_cand(), "rejected")

    assert store["scorecard"]["notified"][REJECTED]["to"] == "priya@example.com"


def test_a_mail_server_refusing_is_not_recorded_as_told():
    """Otherwise the retry never happens and the silence becomes permanent."""
    svc, store, _ = _svc(_cand())
    svc._send = lambda notice, **kw: False
    out = svc.notify(_cand(), "rejected")

    assert out["sent"] is False
    assert "notified" not in (store.get("scorecard") or {})


# ── What the message may say ─────────────────────────────────────────────────

def test_the_rejection_email_does_not_carry_the_internal_note():
    """The note was written to help a colleague choose between people. Handing it to the
    person it judges is a different act from recording it."""
    from pathlib import Path

    body = Path("app/templates/emails/candidate_rejected.html").read_text(encoding="utf-8")
    rendered = [ln for ln in body.splitlines() if "{{" in ln]

    assert not any("reject_reason" in ln or "notes" in ln or "score" in ln for ln in rendered)
    assert "{{ role_title }}" in body and "{{ company_name }}" in body


def test_neither_message_promises_a_date_nobody_committed_to():
    from pathlib import Path

    for name in ("candidate_rejected.html", "candidate_advanced.html"):
        text = Path(f"app/templates/emails/{name}").read_text(encoding="utf-8").lower()
        for promise in ("within 24", "within 48", "in 3 days", "next week", "by friday"):
            assert promise not in text
