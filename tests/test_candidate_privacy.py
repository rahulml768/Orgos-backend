"""Consent, retention and erasure.

The interesting part of a deletion feature is what it must NOT delete. An erasure that
also removes the stage a candidate reached would quietly rewrite a bias audit published
last quarter - selection rates would shift every time someone exercised a data right, and
the report nobody could reproduce is the report nobody can defend. So the tombstone is
tested as carefully as the deletion.

The retention sweep is tested for the opposite failure: deleting somebody who is still
being considered. Keeping data a week too long is a compliance finding; erasing a live
candidate mid-process is an incident.
"""

import types
from datetime import datetime, timedelta, timezone

import pytest

from app.services.hiring.candidate_privacy_service import (
    CONSENT_VERSION, DEFAULT_RETENTION_DAYS, CandidatePrivacyService, consent_record,
)


def _iso(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _cand(cid="c1", *, stage="rejected", days_ago=800, **over):
    return {
        "id": cid,
        "company_id": "co",
        "requisition_id": "r1",
        "name": "Ritu Mittal",
        "stage": stage,
        "created_at": _iso(days_ago + 5),
        "updated_at": _iso(days_ago),
        "reject_reason": "Weak on Redis, per her résumé",
        "profile": {
            "email": "ritu.mittal@gmail.com",
            "phone": "+91 98765 43210",
            "location": "Chandigarh",
            "links": ["https://linkedin.com/in/ritu"],
            "resume_text": "Ritu Mittal, marketing analyst…",
            "resume_file": {"name": "ritu.pdf", "key": "co/c1/ritu.pdf"},
            "consent": consent_record(),
        },
        "scorecard": {
            "screen": {"score": 7, "by": "tick", "notes": "Strong on lifecycle campaigns"},
            "ats": {"passed": True, "must_total": 4, "must_matched_count": 3},
        },
        **over,
    }


def _svc(candidates, *, patched=None):
    """Service wired to in-memory rows. Storage side effects are recorded, not performed."""
    rows = {c["id"]: c for c in candidates}
    calls = patched if patched is not None else {}

    def patch(cid, data):
        if cid not in rows:
            return None
        rows[cid].update(data)
        calls.setdefault("patched", []).append((cid, data))
        return rows[cid]

    svc = CandidatePrivacyService.__new__(CandidatePrivacyService)
    svc._cands = types.SimpleNamespace(
        get_by_id=lambda cid: rows.get(cid),
        list_for_company=lambda company_id, limit=2000: list(rows.values()),
        patch=patch,
    )
    svc._delete_resume = lambda company_id, cid, profile: bool(profile.get("resume_file"))
    svc._drop_demographics = lambda cid: calls.setdefault("demographics_dropped", []).append(cid)
    # Records what the real logger would have written, including the candidate it read
    # the surviving facts off - the tombstone's whole point.
    svc._log_erasure = lambda company_id, cand, **k: calls.setdefault("logged", []).append(
        {**k, "final_stage": cand.get("stage"), "requisition_id": cand.get("requisition_id")})
    svc.policy = lambda company_id: {"retention_days": DEFAULT_RETENTION_DAYS,
                                     "consent_version": CONSENT_VERSION,
                                     "consent_text": "", "explanation": ""}
    return svc, rows, calls


# ── Consent ──────────────────────────────────────────────────────────────────

def test_consent_records_which_wording_was_agreed_to():
    """"They consented" is not a defence if nobody can say to what."""
    record = consent_record(source="careers_form")
    assert record["given"] is True
    assert record["policy_version"] == CONSENT_VERSION
    assert "automated screening" in record["text"]
    assert record["source"] == "careers_form"
    assert record["given_at"]


# ── Erasure removes the person ───────────────────────────────────────────────

def test_every_identifying_field_is_destroyed():
    svc, rows, _ = _svc([_cand()])
    out = svc.erase("co", "c1")
    assert out["erased"] is True

    profile = rows["c1"]["profile"]
    for field in ("email", "phone", "location", "links", "resume_text", "resume_file"):
        assert field not in profile, f"{field} survived erasure"
    assert rows["c1"]["name"] == "[erased]"


def test_the_resume_file_is_deleted_and_reported():
    svc, _, _ = _svc([_cand()])
    assert svc.erase("co", "c1")["resume_deleted"] is True


def test_free_text_that_quotes_a_person_is_removed():
    """A rejection reason and a screen note both describe a named person's career."""
    svc, rows, _ = _svc([_cand()])
    svc.erase("co", "c1")
    assert rows["c1"]["reject_reason"] is None
    assert rows["c1"]["scorecard"]["screen"]["notes"] == "[erased]"


def test_self_identification_answers_are_dropped_too():
    svc, _, calls = _svc([_cand()])
    svc.erase("co", "c1")
    assert calls["demographics_dropped"] == ["c1"]


# ── …but not the audit trail ─────────────────────────────────────────────────

def test_the_stage_and_the_scores_survive_so_a_published_audit_stays_true():
    svc, rows, _ = _svc([_cand(stage="rejected")])
    svc.erase("co", "c1")
    assert rows["c1"]["stage"] == "rejected"
    assert rows["c1"]["scorecard"]["screen"]["score"] == 7
    assert rows["c1"]["scorecard"]["ats"]["passed"] is True


def test_a_tombstone_is_written_with_the_non_identifying_facts():
    svc, _, calls = _svc([_cand(stage="rejected")])
    svc.erase("co", "c1", reason="request", requested_by="owner@co.com")
    logged = calls["logged"][0]
    assert logged["reason"] == "request"
    assert logged["final_stage"] == "rejected"
    assert logged["resume_deleted"] is True


def test_the_row_says_it_was_erased_and_why():
    svc, rows, _ = _svc([_cand()])
    svc.erase("co", "c1", reason="retention")
    marker = rows["c1"]["profile"]["erased"]
    assert marker["reason"] == "retention"
    assert "audit" in marker["note"]


def test_erasure_declares_itself_irreversible():
    svc, _, _ = _svc([_cand()])
    assert svc.erase("co", "c1")["irreversible"] is True


def test_a_candidate_in_another_workspace_cannot_be_erased():
    svc, _, _ = _svc([_cand(company_id="someone-else")])
    assert svc.erase("co", "c1")["error"]


# ── Retention clock ──────────────────────────────────────────────────────────

def test_only_candidates_past_the_clock_are_due():
    fresh = _cand("fresh", days_ago=10)
    stale = _cand("stale", days_ago=DEFAULT_RETENTION_DAYS + 30)
    svc, _, _ = _svc([fresh, stale])
    assert [d["candidate_id"] for d in svc.due_for_erasure("co")] == ["stale"]


@pytest.mark.parametrize("stage", ["sourced", "screened", "interviewed", "offer"])
def test_someone_still_being_considered_is_never_swept(stage):
    """Erasing a live candidate mid-process is an incident, not a compliance win."""
    svc, _, _ = _svc([_cand("live", stage=stage, days_ago=DEFAULT_RETENTION_DAYS + 500)])
    assert svc.due_for_erasure("co") == []


def test_the_sweep_erases_everyone_due_and_reports_the_count():
    stale = [_cand(f"s{i}", days_ago=DEFAULT_RETENTION_DAYS + 10) for i in range(3)]
    svc, rows, _ = _svc(stale + [_cand("fresh", days_ago=5)])
    out = svc.sweep("co")
    assert out["due"] == 3
    assert out["erased"] == 3
    assert rows["fresh"]["name"] == "Ritu Mittal"
    assert rows["s0"]["name"] == "[erased]"


def test_a_row_with_no_timestamps_at_all_is_left_alone():
    """Unknown age is not the same as old enough to delete."""
    svc, _, _ = _svc([_cand("odd", created_at=None, updated_at=None)])
    assert svc.due_for_erasure("co") == []
