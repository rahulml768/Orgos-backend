"""
Structured interview feedback.

An interview used to be one number and one note, written by whoever moved the stage.
That cannot answer the two questions a hiring decision actually turns on: who assessed
this person, and did the panel agree.

Three behaviours here are deliberate and are the reason this is a service rather than a
CRUD wrapper:

  * **Feedback is hidden until you submit yours.** An interviewer who reads a colleague's
    "strong yes" before writing their own stops assessing and starts agreeing. Anchoring
    is the best-documented failure in interviewing, and the only reliable fix is
    procedural, so it lives in the read path rather than in a guideline nobody follows.
  * **Disagreement is surfaced, not averaged away.** A 9 and a 3 average to a 6, which
    describes nobody's opinion and hides the only interesting fact about that panel.
  * **A recommendation is never inferred from a score.** If an interviewer did not say
    hire or no-hire, this does not decide it for them.
"""

from __future__ import annotations

from app.repositories.interview_feedback_repository import InterviewFeedbackRepository
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.requisition_repository import RequisitionRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_RECOMMENDATIONS = ("strong_yes", "yes", "no", "strong_no")
_POSITIVE = ("strong_yes", "yes")


class InterviewService:

    def __init__(self):
        self._feedback = InterviewFeedbackRepository()
        self._cands = CandidateRepository()
        self._reqs = RequisitionRepository()

    # ── The kit: what this role is assessed on ───────────────────────────────

    def set_interview_kit(self, company_id: str, requisition_id: str, *,
                          competencies: list | None = None, questions: list | None = None) -> dict:
        req = self._reqs.get_by_id(requisition_id)
        if not req or req.get("company_id") != company_id:
            return {"error": "requisition not found"}
        kit = {
            "competencies": _kit_competencies(competencies),
            "questions": [str(q).strip()[:400] for q in (questions or []) if str(q or "").strip()][:20],
        }
        row = self._reqs.set_public(requisition_id, {"interview_kit": kit})
        return {"kit": kit} if row else {"error": "could not save the interview kit"}

    def get_interview_kit(self, requisition_id: str) -> dict:
        req = self._reqs.get_by_id(requisition_id) or {}
        kit = req.get("interview_kit")
        return kit if isinstance(kit, dict) else {}

    # ── Submitting ───────────────────────────────────────────────────────────

    def submit_feedback(self, company_id: str, candidate_id: str, *, interviewer: str,
                        interviewer_type: str = "human", round_name: str | None = None,
                        overall_score: float | None = None, recommendation: str | None = None,
                        competencies: list | None = None, notes: str = "") -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return {"error": "candidate not found"}
        interviewer = (interviewer or "").strip()[:120]
        if not interviewer:
            return {"error": "interviewer is required - feedback nobody signed is not feedback"}
        if recommendation and recommendation not in _RECOMMENDATIONS:
            return {"error": f"recommendation must be one of {', '.join(_RECOMMENDATIONS)}"}
        if overall_score is None and not recommendation:
            return {"error": "give a score, a recommendation, or both"}

        row = self._feedback.upsert({
            "company_id": company_id,
            "candidate_id": candidate_id,
            "requisition_id": cand.get("requisition_id"),
            "interviewer": interviewer,
            "interviewer_type": interviewer_type if interviewer_type in ("human", "agent") else "human",
            "round": (round_name or "").strip()[:60] or None,
            "overall_score": _clamp(overall_score),
            "recommendation": recommendation,
            "competencies": _clean_competencies(competencies),
            "notes": (notes or "").strip()[:5000] or None,
        })
        if not row:
            return {"error": "could not save the feedback"}
        return {"submitted": True, "feedback": row}

    # ── Reading ──────────────────────────────────────────────────────────────

    def list_feedback(self, company_id: str, candidate_id: str, *,
                      as_interviewer: str | None = None) -> dict:
        """Everything the panel wrote - unless the caller is an interviewer who has not
        written theirs yet, in which case they see that feedback exists and nothing of
        what it says."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return {"error": "candidate not found"}

        rows = self._feedback.list_for_candidate(candidate_id)
        viewer = (as_interviewer or "").strip().lower()
        has_submitted = any((r.get("interviewer") or "").lower() == viewer for r in rows) if viewer else True

        visible = []
        for r in rows:
            mine = viewer and (r.get("interviewer") or "").lower() == viewer
            if has_submitted or mine:
                visible.append(_view(r))
            else:
                # Their existence is not the secret - their content is.
                visible.append({"interviewer": r.get("interviewer"),
                                "interviewer_type": r.get("interviewer_type"),
                                "round": r.get("round"),
                                "submitted_at": r.get("submitted_at"),
                                "hidden": True})

        return {
            "candidate_id": candidate_id,
            "feedback": visible,
            "locked": not has_submitted,
            "lock_reason": ("Submit your own feedback to read the panel's - reading first is "
                            "how a panel turns into one opinion." if not has_submitted else None),
            "summary": self._summary(rows) if has_submitted else None,
        }

    def _summary(self, rows: list) -> dict:
        scores = [float(r["overall_score"]) for r in rows if r.get("overall_score") is not None]
        recs = [r.get("recommendation") for r in rows if r.get("recommendation")]
        positive = sum(1 for r in recs if r in _POSITIVE)
        negative = len(recs) - positive

        return {
            "submissions": len(rows),
            "median_score": _median(scores),
            "score_spread": round(max(scores) - min(scores), 1) if len(scores) > 1 else None,
            "recommendations": {r: recs.count(r) for r in _RECOMMENDATIONS if recs.count(r)},
            # The one fact worth putting in front of a decision-maker. Averaging it away
            # would leave a number that describes nobody on the panel.
            "split_decision": bool(positive and negative),
            "verdict": (None if not recs else
                        "unanimous yes" if not negative else
                        "unanimous no" if not positive else
                        f"split - {positive} for, {negative} against"),
        }

    def count_feedback(self, company_id: str, candidate_id: str, *,
                       round_name: str | None = None) -> int:
        """How many write-ups this candidate has, optionally for one round only.

        A count rather than a read, because the caller asking is a gate ("is this round
        finished?") and it must not need permission to see what the panel wrote to answer
        it. Rounds are matched loosely: a step can be filed against by its key or by its
        display name, and feedback saved before the process existed carries no round at
        all - counting that as zero for every round would hold a candidate forever.
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return 0
        rows = self._feedback.list_for_candidate(candidate_id) or []
        if not round_name:
            return len(rows)
        wanted = str(round_name).strip().lower()
        return sum(1 for r in rows
                   if (r.get("round") or "").strip().lower() in (wanted, "")
                   or _slug(r.get("round")) == _slug(round_name))

    def panel_summary(self, company_id: str, candidate_id: str) -> dict:
        """The aggregate alone, for a board that shows many candidates at once."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return {}
        return self._summary(self._feedback.list_for_candidate(candidate_id))


# ── helpers ──────────────────────────────────────────────────────────────────

def _slug(value) -> str:
    """'Technical Round 1' and 'technical_round_1' are the same round under two names."""
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _view(row: dict) -> dict:
    return {
        "id": row.get("id"),
        "interviewer": row.get("interviewer"),
        "interviewer_type": row.get("interviewer_type"),
        "round": row.get("round"),
        "overall_score": row.get("overall_score"),
        "recommendation": row.get("recommendation"),
        "competencies": row.get("competencies") or [],
        "notes": row.get("notes"),
        "submitted_at": row.get("submitted_at"),
        "hidden": False,
    }


def _kit_competencies(items: list | None) -> list:
    """Accepts either a bare name or {name, description}. Anything without a real name is
    dropped rather than stored as a blank row an interviewer would then be asked to score."""
    out = []
    for item in (items or []):
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            description = str(item.get("description") or "").strip()[:300]
        elif isinstance(item, str):
            name, description = item.strip(), ""
        else:
            continue
        if not name:
            continue
        out.append({"name": name[:80], "description": description})
        if len(out) == 12:
            break
    return out


def _clamp(score) -> float | None:
    if score is None:
        return None
    try:
        return max(0.0, min(10.0, round(float(score), 1)))
    except (TypeError, ValueError):
        return None


def _clean_competencies(items: list | None) -> list:
    out = []
    for c in (items or [])[:12]:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()[:80]
        if not name:
            continue
        out.append({"name": name, "score": _clamp(c.get("score")),
                    "notes": str(c.get("notes") or "").strip()[:1000] or None})
    return out


def _median(values: list) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    value = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return round(value, 1)
