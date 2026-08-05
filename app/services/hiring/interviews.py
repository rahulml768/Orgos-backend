"""Assessment and the offer: everything between "worth talking to" and "we want them".

The offer lives here rather than with deployment on purpose. Making an offer is the last
act of assessment - it is the decision that came out of the interview - while deploying is
what happens after a human has approved that decision. Putting them in one module would
put the approval gate in the middle of a single class's flow, which is exactly where it
gets forgotten.

A live test is an interview too. An external agent's claims are worth nothing next to a
task it actually ran, so `live_test_external_candidate` is the same stage by a different
means, and its output is recorded as interview evidence.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.approval_service import ApprovalService
from app.services.hiring.common import HiringModule, merge_scorecard, now_iso

log = get_logger(__name__)


class InterviewService(HiringModule):
    """Interviews, live tests, scheduling, and the offer that follows them."""

    def _refuse(self, cand: dict, target: str) -> dict | None:
        from app.services.hiring.candidates import CandidateService
        return CandidateService(**self._repos())._refuse(cand, target)

    def _tell_candidate(self, row: dict | None) -> None:
        from app.services.hiring.candidates import CandidateService
        CandidateService(**self._repos())._tell_candidate(row)

    # ── Interview ─────────────────────────────────────────────────────────────

    def interview_candidate(self, candidate_id: str, *, score: float, passed: bool,
                            notes: str = "", evidence: dict | None = None) -> dict | None:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        refused = self._refuse(cand, "interviewed" if passed else "rejected")
        if refused:
            return refused
        scorecard = dict(cand.get("scorecard") or {})
        scorecard["interview"] = {"score": score, "notes": notes,
                                  "evidence": evidence or {}, "at": now_iso()}
        patch = {"interview_score": score, "scorecard": scorecard,
                 "stage": "interviewed" if passed else "rejected"}
        if not passed:
            patch["reject_reason"] = notes or "did not clear the interview bar"
        row = self._cands.patch(candidate_id, patch)
        if passed:
            self._reqs.set_status(cand["requisition_id"], "interviewing")
        self._tell_candidate(row)
        return row

    def schedule_interview(self, candidate_id: str, company_id: str, *, starts_at: str,
                           title: str, duration_minutes: int = 45, notes: str = "",
                           join_url: str = "") -> dict | None:
        """Put a real interview on the company calendar and record it on the candidate.

        The pipeline could score and advance an interview but never arrange one, so the only
        stage that needs a time and a room was the one step nobody could take without leaving
        the product. The calendar item is written here so the slot exists even when no email
        provider is connected; sending the invitation is a separate, connected-app action."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        from app.services.calendar_service import CalendarService

        item = None
        try:
            item = CalendarService().create_item(company_id, {
                "title": title,
                "content_type": "event",
                "scheduled_for": starts_at,
                "status": "scheduled",
                "notes": notes,
                "metadata": {"kind": "interview", "candidate_id": candidate_id,
                             "requisition_id": cand.get("requisition_id"),
                             "duration_minutes": duration_minutes, "join_url": join_url},
            })
        except Exception as e:
            log.warning(f"interview calendar item failed for {candidate_id}: {e}")

        booking = {"at": now_iso(), "starts_at": starts_at, "title": title,
                   "duration_minutes": duration_minutes, "join_url": join_url,
                   "calendar_item_id": (item or {}).get("id"), "notes": notes}
        row = self._cands.patch(candidate_id,
                                {"scorecard": merge_scorecard(cand, "interview_booking", booking)})
        return {"candidate": row, "booking": booking, "on_calendar": bool(item)}

    def live_test_external_candidate(self, candidate_id: str, task: str) -> dict:
        """Run a test task against an external candidate's LIVE endpoint (the one on its
        marketplace listing) so the interview judges ACTUAL output, not just claims.
        Returns {ran, ok, output|error, vendor}. ran=False when the candidate isn't an
        external agent with an endpoint - the caller then falls back to a profile review."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("kind") != "external_agent":
            return {"ran": False}
        listing = self._listings.get_by_id(cand["listing_id"]) if cand.get("listing_id") else None
        endpoint = (listing or {}).get("endpoint") or {}
        if not ((endpoint.get("url") or "").strip()):
            return {"ran": False}
        from app.services.marketplace_service import probe_agent_endpoint
        ok, result = probe_agent_endpoint(endpoint, name=cand.get("name") or "candidate",
                                          role="external_agent", task=task)
        return {"ran": True, "ok": ok, ("output" if ok else "error"): result,
                "vendor": (listing or {}).get("vendor")}

    # ── Offer ─────────────────────────────────────────────────────────────────

    def make_offer(self, candidate_id: str, *, terms: dict | None = None,
                   created_by: str | None = None) -> dict | None:
        """Record an offer and raise the human hire-approval gate. terms may be
        empty - comp is never fabricated; a blank number is flagged, not guessed."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        # The one that actually cost something: an offer to somebody nobody interviewed.
        refused = self._refuse(cand, "offer")
        if refused:
            return refused
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}
        # Timestamped like every other stage, so time-to-offer is a measurement rather
        # than something analytics has to infer from the row's last-modified date.
        row = self._cands.patch(candidate_id, {
            "stage": "offer", "offer_terms": terms or {},
            "scorecard": merge_scorecard(cand, "offer", {"at": now_iso(), "terms": terms or {}}),
        })
        self._reqs.set_status(cand["requisition_id"], "offer")
        # Human gate: the owner signs off before anyone is actually hired/deployed.
        try:
            approval = ApprovalService().request_approval(
                company_id=cand["company_id"],
                title=f"Approve hire: {cand.get('name')} for '{req.get('title')}'",
                type="workflow_gate",
                payload={"candidate_id": candidate_id, "requisition_id": cand["requisition_id"],
                         "kind": cand.get("kind"), "terms": terms or {},
                         "note": "Comp/price shown as provided; blank means it still needs your input."},
                department_id=req.get("hr_department_id"),
                risk_level="high",
                created_by=created_by or "Devin",
            )
            if approval:
                self._reqs.attach_approval(cand["requisition_id"], approval.get("id"))
        except Exception as e:
            log.warning(f"hire approval gate failed: {e}")
        return row

    def mark_hired(self, candidate_id: str) -> dict | None:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        refused = self._refuse(cand, "hired")
        if refused:
            return refused
        row = self._cands.patch(candidate_id, {"stage": "hired"})
        if cand.get("listing_id"):
            self._listings.set_status(cand["listing_id"], "hired")
        return row
