"""Interview scheduling and candidate outreach.

The pipeline could score and advance an interview but never arrange one, and could add a
candidate but never contact them - so the two steps that touch a real person were the only
ones a founder had to leave the product to do. Both now write real records; delivery over a
connected app stays a separate, explicit step so nothing ever reads as "sent" when it wasn't.
"""

import types

from app.agents.hr.specialists import InterviewSpecialist, TalentSourcer


def _stub(cls, *, connected=False, candidate=None, requisition=None, hiring_extra=None):
    calls = {}

    def schedule_interview(cid, company_id, **kw):
        calls["schedule"] = {"candidate_id": cid, "company_id": company_id, **kw}
        return {"candidate": {"id": cid}, "booking": kw, "on_calendar": True}

    def record_outreach(cid, **kw):
        calls["outreach"] = {"candidate_id": cid, **kw}
        return {"id": cid}

    hiring = types.SimpleNamespace(
        schedule_interview=schedule_interview,
        record_outreach=record_outreach,
        get_requisition=lambda rid: requisition,
        _cands=types.SimpleNamespace(get_by_id=lambda cid: candidate),
        **(hiring_extra or {}),
    )
    agent = cls.__new__(cls)
    agent.company_id = "c1"
    agent.node = {"name": "Robin", "department_id": "d1"}
    object.__setattr__(agent, "_hiring_stub", hiring)
    type(agent)._hiring = property(lambda self: self._hiring_stub)
    agent.provider_connected = lambda p: connected
    agent._synth = lambda instruction, system="": "Subject: A role you may like\n\nHi there, quick note."
    return agent, calls


def test_schedule_interview_books_a_real_slot():
    agent, calls = _stub(InterviewSpecialist, candidate={"id": "cand1"})
    out, action = agent._execute_extra("schedule_interview", {
        "candidate_id": "cand1", "starts_at": "2026-08-04T14:30:00Z",
        "title": "Interview - Backend Engineer", "duration_minutes": 60,
    })

    assert action["type"] == "interview_scheduled"
    assert calls["schedule"]["starts_at"] == "2026-08-04T14:30:00Z"
    assert calls["schedule"]["company_id"] == "c1"
    assert out["on_calendar"] is True


def test_schedule_interview_says_the_invite_was_not_sent_when_email_is_off():
    agent, _ = _stub(InterviewSpecialist, connected=False, candidate={"id": "cand1"})
    out, _ = agent._execute_extra("schedule_interview", {
        "candidate_id": "cand1", "starts_at": "2026-08-04T14:30:00Z", "title": "Interview",
    })
    assert "has NOT been sent" in out["instruction"]


def test_schedule_interview_requires_a_real_time():
    agent, _ = _stub(InterviewSpecialist, candidate={"id": "cand1"})
    out, action = agent._execute_extra("schedule_interview",
                                       {"candidate_id": "cand1", "title": "Interview"})
    assert action["type"] == "error"
    assert "starts_at" in out["error"]


def test_message_candidate_drafts_and_logs_but_does_not_claim_delivery():
    agent, calls = _stub(
        TalentSourcer, connected=False,
        candidate={"id": "c9", "name": "Alex Doe", "requisition_id": "r1", "profile": "8y backend"},
        requisition={"title": "Backend Engineer", "role_spec": {"mission": "own the API"}},
    )
    out, action = agent._execute_extra("message_candidate",
                                       {"candidate_id": "c9", "purpose": "first outreach"})

    assert action["type"] == "candidate_message_drafted"
    assert out["subject"] == "A role you may like"
    # Logged as not sent - a drafted message must never appear in history as delivered.
    assert calls["outreach"]["sent"] is False
    assert "has NOT been sent" in out["instruction"]


def test_message_candidate_offers_to_send_when_gmail_is_connected():
    agent, _ = _stub(
        TalentSourcer, connected=True,
        candidate={"id": "c9", "name": "Alex Doe", "requisition_id": "r1"},
        requisition={"title": "Backend Engineer"},
    )
    out, _ = agent._execute_extra("message_candidate",
                                  {"candidate_id": "c9", "purpose": "follow-up"})
    assert out["email_connected"] is True
    assert "use_external_tool" in out["instruction"]


def test_message_candidate_needs_a_real_candidate():
    agent, _ = _stub(TalentSourcer, candidate=None)
    out, action = agent._execute_extra("message_candidate",
                                       {"candidate_id": "nope", "purpose": "first outreach"})
    assert action["type"] == "error"
    assert "candidate not found" in out["error"]
