"""Requisitions: the job itself, its terms, and not opening the same one twice.

The centre of gravity here is duplicate prevention. A company that opens "SEO Analyst –
Marketing" twice in a month does not get two pipelines and two careers URLs; it gets one
opening with two seats. Everything downstream - the board, the careers page, the reports -
assumes one requisition means one job, and the merge is what keeps that true.

The other half is owner terms. Location and compensation are facts about a market that
only the owner knows, and agents were caught drafting plausible ones. They are recorded
from the owner's own words or not at all, and the tools that post and source refuse to
run until they exist.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.hiring.common import (
    HiringModule, norm_place, norm_seniority, now_iso, role_match_key,
)

log = get_logger(__name__)


class RequisitionService(HiringModule):
    """Open, describe, deduplicate and retire the jobs a company is hiring for."""

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def open_requisition(self, company_id: str, title: str, *, hr_department_id: str | None = None,
                         target_department_id: str | None = None, role_spec: dict | None = None,
                         hire_type: str = "either", role_slug: str | None = None,
                         headcount: int = 1, created_by: str | None = None) -> dict | None:
        return self._reqs.create_req({
            "company_id": company_id,
            "hr_department_id": hr_department_id,
            "target_department_id": target_department_id,
            "title": title,
            "role_slug": role_slug,
            "role_spec": role_spec or {},
            "hire_type": hire_type if hire_type in ("human", "agent", "paid_external_agent", "either") else "either",
            "headcount": max(1, int(headcount or 1)),
            "status": "open",
            "created_by": created_by,
        })

    def confirm_track(self, req_id: str, hire_type: str, *, owner_said: str = "",
                      by: str | None = None) -> dict | None:
        """Set the track, and keep what the owner said when they set it.

        The quote is stored rather than checked - nothing here can verify a sentence really
        came from the owner. What it can do is make the claim visible: a requisition whose
        track has no words behind it is one somebody filled in, and that is worth being able
        to see later, when comp and sourcing already hang off the answer.
        """
        if hire_type not in ("human", "agent", "paid_external_agent"):
            return None
        req = self._reqs.get_by_id(req_id)
        if not req:
            return None
        spec = dict(req.get("role_spec") or {})
        spec["track_confirmed"] = {"hire_type": hire_type, "owner_said": owner_said[:600],
                                   "by": by, "at": now_iso()}
        return self._reqs.set_hire_track(req_id, hire_type, spec)

    def get_requisition(self, req_id: str) -> dict | None:
        return self._reqs.get_by_id(req_id)

    def list_requisitions(self, company_id: str, status: str | None = None) -> list:
        """Requisitions, each carrying how many candidates are actually on it.

        The board puts that number on every card. Without it the UI has to reach for the
        analytics report - which is a different question, computed over a different window -
        and a card ends up quoting a figure that does not match its own pipeline.
        """
        rows = self._reqs.list_for_company(company_id, status)
        counts = self._cands.stage_counts_for_requisitions([r.get("id") for r in rows])
        for r in rows:
            bucket = counts.get(r.get("id")) or {"total": 0, "by_stage": {}}
            r["candidate_count"] = bucket["total"]
            r["candidates_by_stage"] = bucket["by_stage"]
        return rows

    # ── Duplicate openings ────────────────────────────────────────────────────

    @staticmethod
    def role_match_key(title: str) -> str:
        """Normalize titles so 'SEO Analyst – Marketing' and 'Seo Analyst' collide."""
        return role_match_key(title)

    @staticmethod
    def _norm_place(value: str | None) -> str:
        return norm_place(value)

    @staticmethod
    def _norm_seniority(value: str | None) -> str:
        return norm_seniority(value)

    def find_duplicate_human_hire(
        self,
        company_id: str,
        title: str,
        *,
        location: str | None = None,
        seniority: str | None = None,
        exclude_id: str | None = None,
    ) -> dict | None:
        """Open human req with same role + location + seniority (if known), else None."""
        key = self.role_match_key(title)
        if not key:
            return None
        want_loc = self._norm_place(location)
        want_sen = self._norm_seniority(seniority)
        closed = {"closed", "cancelled", "filled"}
        for r in self.list_requisitions(company_id) or []:
            if exclude_id and r.get("id") == exclude_id:
                continue
            if (r.get("hire_type") or "") != "human":
                continue
            if (r.get("status") or "") in closed:
                continue
            if self.role_match_key(r.get("title") or "") != key:
                continue
            terms = self.owner_terms(r)
            have_loc = self._norm_place(terms.get("location") or r.get("location"))
            have_sen = self._norm_seniority(terms.get("seniority"))
            # Need location on both sides to call it the same opening.
            if not want_loc or not have_loc or want_loc != have_loc:
                continue
            # Seniority: if both set, must match; if either blank, still same seat.
            if want_sen and have_sen and want_sen != have_sen:
                continue
            return r
        return None

    def bump_headcount(self, req_id: str, *, by: int = 1, add: int | None = None) -> dict | None:
        """Increase seats on an existing opening — do not mint a second careers slug."""
        req = self._reqs.get_by_id(req_id)
        if not req:
            return None
        extra = add if add is not None else by
        try:
            extra = max(1, int(extra))
        except (TypeError, ValueError):
            extra = 1
        current = req.get("headcount") or 1
        try:
            current = max(1, int(current))
        except (TypeError, ValueError):
            current = 1
        new_hc = current + extra
        spec = dict(req.get("role_spec") or {})
        terms = dict(spec.get("owner_terms") or {})
        terms["headcount"] = new_hc
        spec["owner_terms"] = terms
        return self._reqs.set_public(req_id, {"headcount": new_hc, "role_spec": spec})

    def merge_duplicate_human_hire(self, company_id: str, req: dict) -> tuple[dict, bool]:
        """If another open req is the same role/location/seniority, bump it and retire this one.

        Returns (keeper_req, did_merge).
        """
        if not req or (req.get("hire_type") or "") != "human":
            return req, False
        terms = self.owner_terms(req)
        loc = terms.get("location") or req.get("location")
        sen = terms.get("seniority")
        if not loc:
            return req, False
        other = self.find_duplicate_human_hire(
            company_id,
            req.get("title") or "",
            location=loc,
            seniority=sen,
            exclude_id=req.get("id"),
        )
        if not other or other.get("id") == req.get("id"):
            return req, False

        add = req.get("headcount") or terms.get("headcount") or 1
        try:
            add = max(1, int(add))
        except (TypeError, ValueError):
            add = 1
        keeper = self.bump_headcount(other["id"], add=add) or other

        # Retire the duplicate so careers does not grow seo-analyst-marketing-2.
        try:
            if req.get("published_at"):
                # Imported here rather than at module scope: careers depends on
                # candidates, and this is the only edge that points back the other way.
                from app.services.hiring.careers import CareersService

                CareersService(**self._repos()).unpublish_requisition(company_id, req["id"])
            self._reqs.set_status(req["id"], "cancelled")
            spec = dict(req.get("role_spec") or {})
            spec["merged_into"] = keeper.get("id")
            spec["merged_at"] = now_iso()
            self._reqs.set_public(req["id"], {"role_spec": spec})
        except Exception as e:
            log.warning(f"retire duplicate requisition failed: {e}")

        log.info(
            f"Merged human hire {req.get('id')} → {keeper.get('id')} "
            f"(headcount now {keeper.get('headcount')})"
        )
        return keeper, True

    # ── Owner terms (human hire) ──────────────────────────────────────────────
    # Location and comp are facts about a market / country the owner must state.
    # Soft brief text was not enough: agents drafted "$65-85k / Remote US" for
    # companies that never said either. Tools refuse sourcing/posting until these
    # are recorded from the owner's words (or an explicit "TBD / research first").

    @staticmethod
    def owner_terms(req: dict | None) -> dict:
        return dict(((req or {}).get("role_spec") or {}).get("owner_terms") or {})

    @classmethod
    def missing_human_terms(cls, req: dict | None) -> list[str]:
        """What a human requisition still needs before any job post or sourcing."""
        if not req or (req.get("hire_type") or "") != "human":
            return []
        terms = cls.owner_terms(req)
        missing: list[str] = []
        if not (terms.get("location") or req.get("location") or "").strip():
            missing.append("location")
        if not (terms.get("comp_band") or terms.get("comp") or "").strip():
            missing.append("comp_band")
        return missing

    def record_owner_terms(
        self, req_id: str, *, location: str | None = None, comp_band: str | None = None,
        work_arrangement: str | None = None, headcount: int | None = None,
        start_date: str | None = None, owner_said: str = "", by: str | None = None,
    ) -> dict | None:
        """Persist what the owner confirmed - never invent defaults here."""
        req = self._reqs.get_by_id(req_id)
        if not req:
            return None
        spec = dict(req.get("role_spec") or {})
        terms = dict(spec.get("owner_terms") or {})
        if (location or "").strip():
            terms["location"] = location.strip()[:200]
        if (comp_band or "").strip():
            terms["comp_band"] = comp_band.strip()[:200]
        if (work_arrangement or "").strip():
            terms["work_arrangement"] = work_arrangement.strip()[:120]
        if start_date is not None and str(start_date).strip():
            terms["start_date"] = str(start_date).strip()[:80]
        if headcount is not None:
            try:
                terms["headcount"] = max(1, int(headcount))
            except (TypeError, ValueError):
                pass
        if (owner_said or "").strip():
            terms["owner_said"] = owner_said.strip()[:600]
        terms["by"] = by
        terms["at"] = now_iso()
        spec["owner_terms"] = terms
        patch: dict = {"role_spec": spec}
        if terms.get("location"):
            patch["location"] = terms["location"][:120]
        if terms.get("headcount"):
            patch["headcount"] = terms["headcount"]
        return self._reqs.set_public(req_id, patch)
