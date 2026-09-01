"""Read models: the board, the headline numbers, and the explanation behind a score.

Nothing in this module writes. That is the useful property - a reporting change can never
move a candidate, and a reader can trust that opening a report has no consequences.

The recurring discipline here is the same one the analytics service follows: a figure is
returned with the sample it came from, and something that was never measured is reported
as unmeasured rather than as zero. A stage that predates its own timestamp column moves no
delta; a group of one produces no rate. The counts stay exact either way.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.hiring.common import HiringModule, parse_dt

log = get_logger(__name__)

#: Stages a candidate can sit in on the board, in pipeline order.
_STAGES = ("sourced", "screened", "interviewed", "offer", "hired", "deployed",
           "onboarded", "rejected")


class ReportingService(HiringModule):
    """Everything the dashboard and the HR director read, and nothing they write."""

    def company_report(self, company_id: str) -> dict:
        """ATS reporting/hygiene: every open requisition with candidate counts by stage."""
        reqs = self._reqs.list_for_company(company_id)
        out = []
        for r in reqs:
            if r.get("status") in ("closed", "cancelled"):
                continue
            cands = self._cands.list_for_requisition(r["id"])
            counts: dict[str, int] = {}
            for c in cands:
                counts[c.get("stage") or "sourced"] = counts.get(c.get("stage") or "sourced", 0) + 1
            out.append({"id": r["id"], "title": r.get("title"), "status": r.get("status"),
                        "hire_type": r.get("hire_type"), "headcount": r.get("headcount"),
                        "total_candidates": len(cands), "by_stage": counts})
        return {"open_requisitions": len(out), "requisitions": out}

    def pipeline(self, requisition_id: str) -> dict:
        req = self._reqs.get_by_id(requisition_id) or {}
        cands = self._cands.list_for_requisition(requisition_id)

        # How many OTHER roles each person has been through. Someone the team already
        # interviewed for a different req should not be screened from scratch as if they
        # had never been seen.
        history = self._cands.list_for_listings([c.get("listing_id") for c in cands])
        prior: dict[str, int] = {}
        for row in history:
            if row.get("requisition_id") != requisition_id:
                prior[row["listing_id"]] = prior.get(row["listing_id"], 0) + 1

        from app.services.hiring.process import HiringProcessService
        from app.services.hiring.score_explainer import compact_score_reason

        by_stage: dict[str, list] = {}
        for c in cands:
            profile = c.get("profile") if isinstance(c.get("profile"), dict) else {}
            scorecard = c.get("scorecard") if isinstance(c.get("scorecard"), dict) else {}
            screen_meta = scorecard.get("screen") or {}
            interview_meta = scorecard.get("interview") or {}
            ats_meta = scorecard.get("ats")
            parsed = profile.get("parsed") if isinstance(profile.get("parsed"), dict) else {}
            by_stage.setdefault(c.get("stage") or "sourced", []).append(
                {"id": c["id"], "name": c.get("name"), "kind": c.get("kind"),
                 "screen": c.get("screen_score"), "interview": c.get("interview_score"),
                 # Auto-screen can leave a human at sourced with a score while a person
                 # decides - surface that so the board does not look idle.
                 "awaiting_decision": bool(screen_meta.get("awaiting_human")),
                 "screen_notes": (screen_meta.get("notes") or "")[:400] or None,
                 "reject_reason": (c.get("reject_reason") or "")[:400] or None,
                 "ats": ats_meta if isinstance(ats_meta, dict) else None,
                 # One line naming what produced the number on the card. The full
                 # breakdown is its own endpoint - a board of forty cards should not
                 # carry forty explanations nobody has opened.
                 "score_reason": compact_score_reason(c),
                 # Where they came from, and how to reach them: an application off the
                 # careers page is useless if the recruiter has to open a row to find
                 # the email the person just typed in.
                 "source": c.get("source"), "email": profile.get("email"),
                 "phone": profile.get("phone"), "location": profile.get("location"),
                 # None means they were not asked or did not answer - not zero years.
                 "experience_years": (profile.get("experience_years")
                                      if profile.get("experience_years") is not None
                                      else parsed.get("total_experience_years")),
                 # Structured résumé fields: what a recruiter filters and sorts on.
                 "skills": (parsed.get("skills") or [])[:12],
                 "current_title": parsed.get("current_title"),
                 "education": (parsed.get("education") or [])[:2],
                 "links": [str(u) for u in (profile.get("links") or [])][:5],
                 # When things happened. "Applied 2 hours ago" is the difference between
                 # a queue a recruiter is working and a list they are staring at.
                 "applied_at": profile.get("applied_at") or c.get("created_at"),
                 "last_activity_at": c.get("updated_at") or c.get("created_at"),
                 "screened_at": screen_meta.get("at"),
                 "screened_by": screen_meta.get("by"),
                 "interviewed_at": interview_meta.get("at"),
                 "has_resume": bool(isinstance(profile.get("resume_file"), dict)
                                    and profile["resume_file"].get("name")),
                 # Whether the attached document looks like it belongs to this applicant.
                 "identity": (profile.get("identity_check")
                              if isinstance(profile.get("identity_check"), dict) else None),
                 # Steps of the submission that never finished. A recruiter should see
                 # "no résumé attached because the upload failed" rather than assume the
                 # applicant sent nothing.
                 "intake_pending": _pending_steps(c),
                 # Which of THIS company's steps they are standing in. The stage says how
                 # far along our spine they are; this says what the recruiter is waiting
                 # for, which is the question they actually came to the board with.
                 "step": HiringProcessService.progress(c, req),
                 "listing_id": c.get("listing_id"),
                 "prior_applications": prior.get(c.get("listing_id"), 0)})
        return {"requisition": {"id": req.get("id"), "title": req.get("title"),
                                "status": req.get("status"), "hire_type": req.get("hire_type"),
                                "headcount": req.get("headcount")},
                "process": HiringProcessService.process_for(req) or None,
                "candidates_by_stage": by_stage, "total": len(cands)}

    def candidate_score(self, candidate_id: str) -> dict | None:
        """How this candidate's numbers were arrived at, in full.

        Read from what was recorded at the time, so an old screen keeps explaining itself
        with the checklist it actually ran against.
        """
        from app.services.hiring.score_explainer import explain_score

        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        req = self._reqs.get_by_id(cand.get("requisition_id")) if cand.get("requisition_id") else None
        return explain_score(cand, req or {})

    def board_stats(self, company_id: str, *, days: int = 7) -> dict:
        """The five headline numbers, each with the change over the last `days`.

        A delta is only reported where the pipeline timestamped both periods. Where a
        stage was never timestamped - older rows predate some of these fields - the count
        is still exact and the delta is None, because "no change" and "never measured"
        must not look the same on a card.
        """
        now = datetime.now(timezone.utc)
        window_start = now - timedelta(days=days)
        prev_start = now - timedelta(days=days * 2)

        reqs = self._reqs.list_for_company(company_id, limit=200)
        cands = self._cands.list_for_company(company_id)

        def in_window(value, start, end) -> bool:
            at = parse_dt(value)
            return bool(at and start <= at < end)

        def stamp(c: dict, key: str):
            sc = c.get("scorecard") if isinstance(c.get("scorecard"), dict) else {}
            block = sc.get(key) if isinstance(sc.get(key), dict) else {}
            return block.get("at")

        open_reqs = [r for r in reqs
                     if r.get("status") not in ("filled", "closed", "cancelled", "draft")]
        awaiting = [c for c in cands
                    if ((c.get("scorecard") or {}).get("screen") or {}).get("awaiting_human")]
        interviewed = [c for c in cands if stamp(c, "interview")]
        offered = [c for c in cands if stamp(c, "offer")]

        return {
            "period_days": days,
            "open_requisitions": stat(
                len(open_reqs),
                sum(1 for r in reqs if in_window(r.get("created_at"), window_start, now)),
                sum(1 for r in reqs if in_window(r.get("created_at"), prev_start, window_start)),
                unit="opened"),
            "applications": stat(
                len(cands),
                sum(1 for c in cands if in_window(c.get("created_at"), window_start, now)),
                sum(1 for c in cands if in_window(c.get("created_at"), prev_start, window_start)),
                unit="applied"),
            # A hold has no timestamp of its own - the screen that created it does.
            "waiting_review": stat(
                len(awaiting),
                sum(1 for c in awaiting if in_window(stamp(c, "screen"), window_start, now)),
                sum(1 for c in awaiting if in_window(stamp(c, "screen"), prev_start, window_start)),
                unit="held"),
            "interviews": stat(
                sum(1 for c in cands if c.get("stage") == "interviewed"),
                sum(1 for c in interviewed if in_window(stamp(c, "interview"), window_start, now)),
                sum(1 for c in interviewed if in_window(stamp(c, "interview"), prev_start, window_start)),
                unit="interviewed"),
            "offers": stat(
                sum(1 for c in cands if c.get("stage") == "offer"),
                sum(1 for c in offered if in_window(stamp(c, "offer"), window_start, now)),
                sum(1 for c in offered if in_window(stamp(c, "offer"), prev_start, window_start)),
                unit="offered"),
        }


def _pending_steps(cand: dict) -> list[str]:
    """Intake steps still owed, or [] - including for rows written before intake tracking,
    which have no state and are not retroactively declared broken."""
    profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
    if not isinstance(profile.get("intake"), dict):
        return []
    from app.services.hiring.intake import pending_steps

    return pending_steps(cand)


def stat(value: int, this_period: int, previous_period: int, *, unit: str) -> dict:
    """One headline number with its movement.

    `change_pct` is None when the previous period was empty. A jump from nothing to
    three is not "+300%", it is the first three - and a card that prints a percentage
    off a base of zero is the fastest way to lose a reader's trust in the other four.
    """
    change_pct = (round((this_period - previous_period) * 100 / previous_period, 1)
                  if previous_period else None)
    return {
        "value": value,
        "this_period": this_period,
        "previous_period": previous_period,
        "change": this_period - previous_period,
        "change_pct": change_pct,
        "label": f"{this_period} {unit} this week",
    }
