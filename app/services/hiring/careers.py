"""The public careers page: what strangers can see, and what they can send.

Everything in this module is reachable without authentication, which changes how it is
written. Two rules run through all of it:

  * **Nothing is exposed by omission.** `_public_job_view` names every field it publishes
    rather than stripping a few off the row, so a column added next year - an internal
    note, a budget, a screening bar - stays private by default instead of appearing on the
    company's website the day it is created.
  * **Nothing an applicant sends is trusted.** Every field is capped, and the job is named
    by slug only: an applicant never chooses a requisition id, so a guessed id cannot put
    them into a pipeline they were not applying to.

Publishing is also deliberately separate from a status change. A requisition turns 'open'
the moment HR starts work on it, and that is a long way from "this text is ready for the
internet to read".
"""

from __future__ import annotations

import re

from app.core.logger import get_logger
from app.services.hiring.common import HiringModule, dept_name, dept_names, now_iso

log = get_logger(__name__)

#: Nobody has worked for longer than this, so a bigger number is a typo or a joke and
#: is dropped rather than stored as a fact about a person.
_MAX_CAREER_YEARS = 60.0


class CareersService(HiringModule):
    """Publishing roles, serving them publicly, and taking applications."""

    # ── Publishing ────────────────────────────────────────────────────────────

    def publish_requisition(self, company_id: str, req_id: str, *, description: str | None = None,
                            location: str | None = None, employment_type: str | None = None,
                            slug: str | None = None) -> dict:
        req = self._reqs.get_by_id(req_id)
        if not req or req.get("company_id") != company_id:
            return {"error": "requisition not found"}
        if req.get("hire_type") in ("agent", "paid_external_agent"):
            return {"error": "this requisition is for an agent hire - a careers page can only "
                             "take applications from people. Set hire type to human or either."}
        if req.get("status") in ("closed", "cancelled", "filled"):
            return {"error": f"requisition is {req.get('status')} - reopen it before publishing"}
        # A role goes live and applications start arriving the same hour. Whatever process
        # is not agreed by then gets designed around whoever has already applied.
        from app.services.hiring.process import HiringProcessService

        if HiringProcessService.missing_process(req):
            return {"error": "set the hiring steps for this role before it goes live - "
                             "once it is published, applications arrive into a pipeline "
                             "that has no stages agreed",
                    "code": "PROCESS_REQUIRED",
                    "requisition_id": req_id}

        patch: dict = {"published_at": now_iso()}
        # The slug is minted once and then kept, so re-publishing a role returns it to the
        # same address rather than orphaning every link that was already shared.
        if not req.get("public_slug"):
            patch["public_slug"] = self._unique_slug(company_id, slug or req.get("title") or "role")
        if description is not None:
            patch["public_description"] = description.strip()[:20000] or None
        if location is not None:
            patch["location"] = location.strip()[:120] or None
        if employment_type is not None:
            patch["employment_type"] = employment_type.strip()[:60] or None

        row = self._reqs.set_public(req_id, patch)
        if not row:
            return {"error": "could not publish the requisition"}
        return {"published": True, "slug": row.get("public_slug"), "requisition": row}

    def unpublish_requisition(self, company_id: str, req_id: str) -> dict:
        req = self._reqs.get_by_id(req_id)
        if not req or req.get("company_id") != company_id:
            return {"error": "requisition not found"}
        # public_slug is left in place - the role keeps its address for when it goes back up.
        row = self._reqs.set_public(req_id, {"published_at": None})
        if not row:
            return {"error": "could not unpublish the requisition"}
        return {"published": False, "requisition": row}

    def _unique_slug(self, company_id: str, base: str) -> str:
        from app.repositories.blog_repository import slugify
        root = slugify(base)
        slug, n = root, 2
        while self._reqs.get_by_slug(company_id, slug, published_only=False):
            slug = f"{root}-{n}"
            n += 1
            if n > 50:
                break
        return slug

    # ── Public reads ──────────────────────────────────────────────────────────

    def public_jobs(self, company_id: str) -> list:
        """Every role a stranger may see. Published AND still hiring - a filled role that
        nobody remembered to take down keeps collecting applications otherwise."""
        rows = [r for r in self._reqs.list_published(company_id)
                if r.get("status") not in ("draft", "filled", "closed", "cancelled")]
        depts = dept_names([r.get("target_department_id") for r in rows])
        return [public_job_view(r, depts) for r in rows]

    def public_job(self, company_id: str, slug: str) -> dict | None:
        req = self._reqs.get_by_slug(company_id, slug)
        if not req or req.get("status") in ("draft", "filled", "closed", "cancelled"):
            return None
        return public_job_view(req, dept_names([req.get("target_department_id")]), detail=True)

    # ── Applications ──────────────────────────────────────────────────────────

    def apply_to_job(self, company_id: str, slug: str, application: dict,
                     resume: tuple[str, bytes] | None = None) -> dict:
        """An application from the careers page becomes an ordinary candidate in the same
        pipeline HR already works. Nothing here is trusted: every field is capped, and the
        applicant only ever names the job by slug - they never choose a requisition id.

        `resume` is an optional (filename, bytes) pair. It is stored only after the
        candidate row exists, so a refused application never leaves a file behind."""
        from app.services.hiring.candidates import CandidateService

        candidates = CandidateService(**self._repos())

        req = self._reqs.get_by_slug(company_id, slug)
        if not req or req.get("status") in ("draft", "filled", "closed", "cancelled"):
            return {"error": "this role is not accepting applications"}

        name = (application.get("name") or "").strip()[:120]
        email = (application.get("email") or "").strip().lower()[:200]
        if not name:
            return {"error": "name is required"}
        if "@" not in email or "." not in email.split("@")[-1]:
            return {"error": "a valid email is required"}

        # Applying twice is a normal human thing to do (a browser refresh, a second thought
        # about the cover note). It should not produce two cards in the recruiter's board.
        # A new résumé on a re-apply DOES replace the file and clears a stuck auto-screen
        # hold - otherwise a missing/ephemeral upload can never be fixed.
        for existing in self._cands.list_for_requisition(req["id"]):
            if ((existing.get("profile") or {}).get("email") or "").lower() == email:
                if resume:
                    # Through intake, not straight to attach: a new file makes the stored
                    # parse describe a document that is no longer there, so the parse step
                    # has to run again against the replacement.
                    from app.services.hiring.intake import ApplicationIntake

                    existing_profile = dict(existing.get("profile") or {})
                    existing_profile.pop("parsed", None)
                    self._cands.patch(existing["id"], {"profile": existing_profile})
                    existing["profile"] = existing_profile
                    ApplicationIntake(**self._repos()).run(
                        company_id, existing, resume=resume, application=application)
                    return {
                        "applied": True, "duplicate": True, "resume_updated": True,
                        "candidate_id": existing["id"],
                        "applicant_name": name, "applicant_email": email,
                        "role_title": req.get("title"),
                    }
                return {"applied": True, "duplicate": True}

        from app.services.hiring.candidate_privacy_service import consent_record

        links = [str(u).strip()[:300] for u in (application.get("links") or [])
                 if str(u or "").strip()][:5]
        profile = {
            "email": email,
            "phone": (application.get("phone") or "").strip()[:40] or None,
            "location": (application.get("location") or "").strip()[:120] or None,
            "experience_years": parse_years(application.get("experience_years")),
            "links": links,
            "cover_note": (application.get("cover_note") or "").strip()[:5000] or None,
            "resume_text": (application.get("resume_text") or "").strip()[:20000] or None,
            "applied_at": now_iso(),
            # Written in the same statement that creates the row, so a candidate can
            # never exist without a record of the basis they were collected on.
            "consent": consent_record(source="careers_form"),
        }
        # Every application goes through the pool, so the same person applying to a second
        # role is recognised as the same person rather than arriving as a stranger.
        talent = candidates.find_or_create_talent(company_id, name=name, email=email,
                                                  profile=profile)
        cand = candidates.add_candidate(company_id, req["id"], name=name, kind="human",
                                        source="careers", profile=profile,
                                        listing_id=(talent or {}).get("id"))
        if not cand:
            return {"error": "could not record the application"}

        # The candidate row is the atomic core and it now exists, so the application is
        # real whatever happens next. The remaining work - the file, the parse, the
        # demographics - spans three systems that share no transaction, so each step
        # records its own outcome and a partial result is repairable rather than silent.
        from app.services.hiring.intake import ApplicationIntake

        intake = ApplicationIntake(**self._repos()).run(
            company_id, cand, resume=resume, application=application)

        log.info(f"Careers application for {req.get('title')} ({company_id}): {email}"
                 f"{'' if intake.get('complete') else ' (intake incomplete)'}")
        # The caller responds with {"applied": True} and nothing else - the stored row
        # would tell any applicant what the company already knows about them, and hand out
        # internal ids on a public endpoint. These extra fields exist so the controller can
        # send the receipt email; they are not part of the HTTP response.
        return {"applied": True, "candidate_id": cand["id"], "applicant_name": name,
                "applicant_email": email, "role_title": req.get("title")}


# ── Public shapes and parsing ────────────────────────────────────────────────

def public_job_view(req: dict, dept_lookup: dict, *, detail: bool = False) -> dict:
    """The public shape of a job. Built by naming each field rather than stripping a few
    off the row - a column added later (an internal note, a budget) then stays private by
    default instead of appearing on the website the day it is created."""
    view = {
        "slug": req.get("public_slug"),
        "title": req.get("title"),
        "team": dept_lookup.get(req.get("target_department_id")),
        "location": req.get("location"),
        "employment_type": req.get("employment_type"),
        "posted_at": req.get("published_at"),
    }
    if detail:
        # role_spec is the internal screening bar and is deliberately not exposed; the
        # mission is the one line of it written to be read by the candidate.
        view["description"] = req.get("public_description")
        view["mission"] = (req.get("role_spec") or {}).get("mission")
    else:
        view["summary"] = ((req.get("role_spec") or {}).get("mission")
                           or (req.get("public_description") or "").split("\n")[0][:180] or None)
    return view


def parse_years(value) -> float | None:
    """Years of experience as the applicant typed it, or None.

    The form sends a number, but this endpoint is also posted to directly, so "5",
    "5 years", "5+" and "about 5" all arrive. The first number in the string is taken
    and anything outside a human career length is discarded - an unanswered question is
    recorded as unanswered, never as zero, because "fresh out of school" and "did not
    say" must not look the same to whoever reads the card.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        years = float(value)
    else:
        # The sign is captured with the number: reading "-3" as 3 would turn a rejected
        # value into an accepted one.
        match = re.search(r"-?\d+(?:\.\d+)?", str(value))
        if not match:
            return None
        years = float(match.group())
    if years < 0 or years > _MAX_CAREER_YEARS:
        return None
    return round(years, 1)


__all__ = ["CareersService", "public_job_view", "parse_years", "dept_name", "dept_names"]
