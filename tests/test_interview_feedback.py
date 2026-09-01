"""Structured interview feedback.

The behaviours worth testing are the ones a plain CRUD layer would not have: that reading
the panel is locked until you have written yours (anchoring is the best-documented failure
in interviewing, and the fix has to be procedural), that disagreement survives instead of
being averaged into a number describing nobody, and that a second submission from the same
person is an edit rather than an extra vote.
"""

import types

import pytest

from app.services.hiring.interview_service import InterviewService

CAND = {"id": "cand1", "company_id": "c1", "requisition_id": "r1"}


def _svc(rows=None, candidate=CAND, requisition=None):
    rows = list(rows or [])

    def find_for_interviewer(candidate_id, interviewer, round_name=None):
        return next((r for r in rows
                     if r["candidate_id"] == candidate_id
                     and r["interviewer"].lower() == (interviewer or "").lower()
                     and (r.get("round") or None) == (round_name or None)), None)

    def upsert(data):
        existing = find_for_interviewer(data["candidate_id"], data["interviewer"], data.get("round"))
        if existing:
            existing.update(data)
            return existing
        row = {"id": f"fb{len(rows) + 1}", "submitted_at": "2026-08-01T00:00:00Z", **data}
        rows.append(row)
        return row

    svc = InterviewService.__new__(InterviewService)
    svc._feedback = types.SimpleNamespace(
        upsert=upsert,
        find_for_interviewer=find_for_interviewer,
        list_for_candidate=lambda cid: [r for r in rows if r["candidate_id"] == cid],
    )
    svc._cands = types.SimpleNamespace(get_by_id=lambda cid: candidate)
    svc._reqs = types.SimpleNamespace(
        get_by_id=lambda rid: requisition,
        set_public=lambda rid, data: {"id": rid, **data},
    )
    return svc, rows


def _fb(interviewer, score=None, rec=None, round_name=None, **over):
    return {"id": f"fb-{interviewer}", "candidate_id": "cand1", "company_id": "c1",
            "interviewer": interviewer, "interviewer_type": "human", "round": round_name,
            "overall_score": score, "recommendation": rec, "competencies": [],
            "notes": f"{interviewer} thoughts", "submitted_at": "2026-08-01T00:00:00Z", **over}


# ── Submitting ───────────────────────────────────────────────────────────────

def test_feedback_records_who_assessed_them():
    svc, rows = _svc()
    out = svc.submit_feedback("c1", "cand1", interviewer="Priya", overall_score=8,
                              recommendation="yes", notes="strong on system design")

    assert out["submitted"] is True
    assert rows[0]["interviewer"] == "Priya" and rows[0]["overall_score"] == 8.0


def test_unsigned_feedback_is_refused():
    svc, rows = _svc()
    out = svc.submit_feedback("c1", "cand1", interviewer="  ", overall_score=8)
    assert "interviewer is required" in out["error"]
    assert rows == []


def test_empty_feedback_is_refused():
    """A row with neither a score nor a recommendation says nothing."""
    svc, rows = _svc()
    out = svc.submit_feedback("c1", "cand1", interviewer="Priya", notes="nice person")
    assert "score, a recommendation, or both" in out["error"]
    assert rows == []


def test_an_invented_recommendation_value_is_refused():
    svc, _ = _svc()
    out = svc.submit_feedback("c1", "cand1", interviewer="Priya", recommendation="maybe")
    assert "recommendation must be one of" in out["error"]


def test_a_second_submission_is_an_edit_not_a_second_vote():
    svc, rows = _svc()
    svc.submit_feedback("c1", "cand1", interviewer="Priya", overall_score=8, recommendation="yes")
    svc.submit_feedback("c1", "cand1", interviewer="priya", overall_score=5, recommendation="no")

    assert len(rows) == 1
    assert rows[0]["overall_score"] == 5.0 and rows[0]["recommendation"] == "no"


def test_scores_are_clamped_to_the_scale():
    svc, rows = _svc()
    svc.submit_feedback("c1", "cand1", interviewer="A", overall_score=99)
    svc.submit_feedback("c1", "cand1", interviewer="B", overall_score=-4)
    assert [r["overall_score"] for r in rows] == [10.0, 0.0]


def test_another_companys_candidate_is_refused():
    svc, rows = _svc(candidate={"id": "cand1", "company_id": "c2"})
    out = svc.submit_feedback("c1", "cand1", interviewer="Priya", overall_score=8)
    assert out["error"] == "candidate not found"
    assert rows == []


# ── Anchoring: you read the panel only after you have written yours ──────────

def test_an_interviewer_who_has_not_submitted_cannot_read_the_panel():
    svc, _ = _svc([_fb("Priya", 9, "strong_yes")])
    out = svc.list_feedback("c1", "cand1", as_interviewer="Sam")

    assert out["locked"] is True
    entry = out["feedback"][0]
    assert entry["hidden"] is True
    # Its existence is not the secret - its content is.
    assert entry["interviewer"] == "Priya"
    assert "overall_score" not in entry and "notes" not in entry
    assert out["summary"] is None


def test_submitting_unlocks_the_panel():
    svc, _ = _svc([_fb("Priya", 9, "strong_yes"), _fb("Sam", 6, "yes")])
    out = svc.list_feedback("c1", "cand1", as_interviewer="Sam")

    assert out["locked"] is False
    assert all(not f["hidden"] for f in out["feedback"])
    assert out["summary"]["submissions"] == 2


def test_you_can_always_read_your_own_feedback_back():
    svc, _ = _svc([_fb("Priya", 9, "strong_yes"), _fb("Sam", 6, "yes")])
    out = svc.list_feedback("c1", "cand1", as_interviewer="Sam")
    mine = next(f for f in out["feedback"] if f["interviewer"] == "Sam")
    assert mine["overall_score"] == 6


def test_a_recruiter_reading_the_board_sees_everything():
    """No interviewer named means this is not an interviewer - the lock exists to stop
    anchoring, not to hide the panel from whoever is running the process."""
    svc, _ = _svc([_fb("Priya", 9, "strong_yes")])
    out = svc.list_feedback("c1", "cand1")
    assert out["locked"] is False and out["feedback"][0]["hidden"] is False


# ── Disagreement survives ────────────────────────────────────────────────────

def test_a_split_panel_is_surfaced_not_averaged():
    svc, _ = _svc([_fb("Priya", 9, "strong_yes"), _fb("Sam", 3, "no")])
    summary = svc.list_feedback("c1", "cand1")["summary"]

    assert summary["split_decision"] is True
    assert summary["verdict"] == "split - 1 for, 1 against"
    # The spread is kept precisely because the median alone would hide it.
    assert summary["score_spread"] == 6.0
    assert summary["median_score"] == 6.0


def test_a_unanimous_panel_says_so():
    svc, _ = _svc([_fb("Priya", 9, "strong_yes"), _fb("Sam", 8, "yes")])
    summary = svc.list_feedback("c1", "cand1")["summary"]
    assert summary["split_decision"] is False and summary["verdict"] == "unanimous yes"


def test_a_score_is_never_turned_into_a_recommendation():
    """A high score is not a hire vote unless the interviewer said so."""
    svc, _ = _svc([_fb("Priya", 9, None)])
    summary = svc.list_feedback("c1", "cand1")["summary"]

    assert summary["recommendations"] == {}
    assert summary["verdict"] is None
    assert summary["split_decision"] is False


def test_one_submission_has_no_spread():
    svc, _ = _svc([_fb("Priya", 9, "yes")])
    assert svc.list_feedback("c1", "cand1")["summary"]["score_spread"] is None


# ── The kit ──────────────────────────────────────────────────────────────────

def test_the_kit_is_saved_against_the_role():
    svc, _ = _svc(requisition={"id": "r1", "company_id": "c1"})
    out = svc.set_interview_kit("c1", "r1", competencies=[
        {"name": "System design", "description": "can they shape an unclear problem"},
        {"name": "Ownership"},
    ], questions=["Walk me through a system you designed."])

    assert [c["name"] for c in out["kit"]["competencies"]] == ["System design", "Ownership"]
    assert len(out["kit"]["questions"]) == 1


def test_the_kit_of_another_companys_role_is_refused():
    svc, _ = _svc(requisition={"id": "r1", "company_id": "c2"})
    assert "error" in svc.set_interview_kit("c1", "r1", competencies=[{"name": "X"}])


@pytest.mark.parametrize("junk", [[{"name": "   "}], ["", None], [{}]])
def test_empty_competencies_are_dropped_rather_than_stored_blank(junk):
    svc, _ = _svc(requisition={"id": "r1", "company_id": "c1"})
    out = svc.set_interview_kit("c1", "r1", competencies=junk)
    assert out["kit"]["competencies"] == []
