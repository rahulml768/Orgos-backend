"""Candidates and the talent pool: people entering the pipeline, and being remembered.

Two records, and the difference between them is the whole point. A *listing* is a person -
one row per human, however many jobs they apply to. A *candidate* is that person being run
through one requisition. Keeping them apart is what makes "have we seen them before?"
answerable, and it is why a second application does not arrive as a stranger.

Screening lives here too, because a screen is a fact recorded about a candidate. What does
NOT live here is the judgement that produces the score - that is `ats_skills_screen` and
`hiring_tick_service`. This module records decisions; it does not make them.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.db.client import supabase
from app.repositories.candidate_repository import stage_refusal
from app.services.hiring.common import HiringModule, merge_scorecard, now_iso

log = get_logger(__name__)


class CandidateService(HiringModule):
    """The pool, the people in it, and what the pipeline has recorded about them."""

    # ── Listings (the pool / inbound) ─────────────────────────────────────────

    def post_listing(self, company_id: str, title: str, kind: str, *, source: str = "manual",
                     profile: dict | None = None, vendor: str | None = None,
                     price_amount=None, price_currency: str = "USD",
                     price_period: str = "month", endpoint: dict | None = None) -> dict | None:
        if kind not in ("human", "native_agent", "external_agent"):
            kind = "human"
        row = {
            "company_id": company_id, "title": title, "kind": kind,
            "source": source, "profile": profile or {}, "status": "open",
        }
        if kind == "external_agent":
            # Pricing is passed straight through from the user - never invented.
            row.update({"vendor": vendor, "price_amount": price_amount,
                        "price_currency": price_currency, "price_period": price_period,
                        "endpoint": endpoint or {}})
        return self._listings.create_listing(row)

    def list_pool(self, company_id: str, kind: str | None = None) -> list:
        return self._listings.list_open(company_id, kind)

    # ── Talent pool: one record per person, across every role ─────────────────

    def find_or_create_talent(self, company_id: str, *, name: str, email: str,
                              profile: dict | None = None) -> dict | None:
        """The pool record for a person, created on first contact and reused after.

        A returning applicant's newer details are merged over the older ones, never
        replacing the record wholesale: the CV they sent last year is still the only copy
        of it we have, and a shorter second application should not erase it."""
        email = (email or "").strip().lower()
        if not email:
            return None
        existing = self._listings.find_by_email(company_id, email)
        if existing:
            merged = {**(existing.get("profile") or {}),
                      **{k: v for k, v in (profile or {}).items() if v}}
            return self._listings.patch(existing["id"], {"profile": merged}) or existing
        return self._listings.create_listing({
            "company_id": company_id, "title": name, "kind": "human",
            "source": "careers", "contact_email": email,
            "profile": profile or {}, "status": "open",
        })

    def talent_history(self, company_id: str, listing_id: str) -> dict:
        """Everywhere this person has been in the pipeline - which roles, how far they
        got, and why they stopped. This is what turns a pool into an ATS: a recruiter
        should never re-screen someone the team already interviewed."""
        listing = self._listings.get_by_id(listing_id)
        if not listing or listing.get("company_id") != company_id:
            return {"error": "not in this company's pool"}

        applications = []
        for c in self._cands.list_for_listing(listing_id):
            req = self._reqs.get_by_id(c.get("requisition_id")) or {}
            applications.append({
                "candidate_id": c["id"],
                "requisition_id": c.get("requisition_id"),
                "role": req.get("title"),
                "stage": c.get("stage"),
                "screen_score": c.get("screen_score"),
                "interview_score": c.get("interview_score"),
                "reject_reason": c.get("reject_reason"),
                "applied_at": c.get("created_at"),
            })
        profile = listing.get("profile") if isinstance(listing.get("profile"), dict) else {}
        parsed = profile.get("parsed") if isinstance(profile.get("parsed"), dict) else {}
        return {
            "id": listing["id"],
            "name": listing.get("title"),
            "email": listing.get("contact_email") or profile.get("email"),
            "phone": profile.get("phone"),
            "location": profile.get("location"),
            "experience_years": profile.get("experience_years"),
            "links": profile.get("links") or [],
            "has_resume": bool(isinstance(profile.get("resume_file"), dict)),
            "parsed": parsed or None,
            "first_seen": listing.get("created_at"),
            "applications": applications,
            "total_applications": len(applications),
        }

    def search_talent(self, company_id: str, query: str = "", limit: int = 50,
                      *, skill: str | None = None,
                      min_experience_years: float | None = None) -> list:
        """Search the pool. Filtering happens in the database, not in this process.

        This used to pull two hundred listings and scan their profile text in Python,
        which is fine at two hundred people and useless at a hundred thousand: the row a
        recruiter is looking for is simply outside the page that was fetched, so the
        search returns nothing and looks broken rather than slow.

        The text half now runs as a single SQL query across the columns and the parsed
        résumé fields (see migration 075's index). The structured filters - a skill, a
        minimum number of years - run against `profile.parsed`, which the résumé parser
        writes, and are applied here only over the far smaller matched set.
        """
        rows = self._listings.search(company_id, (query or "").strip(),
                                     limit=max(limit * 4, 100))
        out = []
        for listing in rows:
            profile = listing.get("profile") if isinstance(listing.get("profile"), dict) else {}
            parsed = profile.get("parsed") if isinstance(profile.get("parsed"), dict) else {}
            if skill and not _has_skill(parsed, profile, skill):
                continue
            if min_experience_years is not None:
                years = profile.get("experience_years")
                if years is None:
                    years = parsed.get("total_experience_years")
                if years is None or float(years) < float(min_experience_years):
                    continue
            applications = self._cands.list_for_listing(listing["id"])
            out.append({
                "id": listing["id"],
                "name": listing.get("title"),
                "kind": listing.get("kind"),
                "email": listing.get("contact_email") or profile.get("email"),
                "source": listing.get("source"),
                "status": listing.get("status"),
                "first_seen": listing.get("created_at"),
                "total_applications": len(applications),
                "last_stage": (applications[0].get("stage") if applications else None),
                "has_resume": bool(isinstance(profile.get("resume_file"), dict)),
                "skills": (parsed.get("skills") or [])[:12],
                "experience_years": profile.get("experience_years")
                or parsed.get("total_experience_years"),
            })
            if len(out) >= limit:
                break
        return out

    # ── Candidates ────────────────────────────────────────────────────────────

    def add_candidate(self, company_id: str, requisition_id: str, *, name: str, kind: str,
                      source: str = "inbound", profile: dict | None = None,
                      listing_id: str | None = None) -> dict | None:
        if kind not in ("human", "native_agent", "external_agent"):
            kind = "human"
        cand = self._cands.create_candidate({
            "company_id": company_id, "requisition_id": requisition_id,
            "listing_id": listing_id, "kind": kind, "name": name,
            "source": source, "profile": profile or {}, "stage": "sourced",
        })
        if cand:
            self._reqs.set_status(requisition_id, "sourcing")
        return cand

    def add_candidate_from_listing(self, requisition_id: str, listing_id: str) -> dict | None:
        listing = self._listings.get_by_id(listing_id)
        if not listing:
            return None
        return self.add_candidate(
            listing["company_id"], requisition_id,
            name=listing.get("title") or "Candidate", kind=listing.get("kind") or "human",
            source=listing.get("source") or "listing", profile=listing.get("profile") or {},
            listing_id=listing_id,
        )

    def list_candidates(self, requisition_id: str, stage: str | None = None) -> list:
        return self._cands.list_for_requisition(requisition_id, stage)

    def import_candidates(self, company_id: str, requisition_id: str, rows: list) -> dict:
        """Bulk-add candidates into a requisition (e.g. an ATS export the agent pulled
        via use_external_tool). Each row: {name, kind, source?, profile?}."""
        added = 0
        for row in rows or []:
            if not isinstance(row, dict) or not (row.get("name") or "").strip():
                continue
            c = self.add_candidate(company_id, requisition_id, name=row["name"],
                                   kind=row.get("kind") or "human",
                                   source=row.get("source") or "ats_import",
                                   profile=row.get("profile") or {})
            if c:
                added += 1
        return {"requisition_id": requisition_id, "imported": added, "received": len(rows or [])}

    # ── Marketplace (verified third-party agents - Model A) ───────────────────

    def list_marketplace_agents(self) -> list:
        """The verified global registry of external agents any company can hire.
        (Lazy import - marketplace_service imports the hiring facade.)"""
        from app.services.integrations.marketplace_service import MarketplaceService
        return MarketplaceService().catalog()

    def add_marketplace_candidate(self, company_id: str, requisition_id: str,
                                  marketplace_agent_id: str) -> dict:
        """Import a verified marketplace agent into this company's pool and drop it into
        a requisition as a sourced candidate. The vendor endpoint + publisher pricing
        ride along, so offer→deploy→entitlement→adapter runs it with no extra setup."""
        from app.services.integrations.marketplace_service import MarketplaceService
        res = MarketplaceService().import_to_company(company_id, marketplace_agent_id)
        if res.get("error"):
            return res
        listing = res.get("listing") or {}
        cand = self.add_candidate_from_listing(requisition_id, listing.get("id"))
        if not cand:
            return {"error": "imported the listing but failed to add it as a candidate",
                    "listing_id": listing.get("id")}
        return {"candidate": cand, "listing_id": listing.get("id"), "vendor": listing.get("vendor")}

    # ── Stage transitions this module owns ───────────────────────────────────

    def _refuse(self, cand: dict, target: str) -> dict | None:
        """The refusal as something a caller can show, rather than a silent None.

        The repository stops the write either way. This exists so the person on the other
        end learns WHICH step is missing instead of watching a button do nothing.
        """
        why = stage_refusal(cand.get("stage"), target, kind=cand.get("kind"),
                            stages=self._process_stages(cand))
        return {"error": why, "stage": cand.get("stage"),
                "candidate_id": cand.get("id")} if why else None

    def _process_stages(self, cand: dict) -> list[str] | None:
        """The spine stages this candidate's requisition actually runs, if it has a process.

        A company whose process goes application → offer has no interview stage, and
        telling them an interview "never happened" would be refusing the process they
        configured. None - no process - keeps the original behaviour of assuming all
        stages apply.
        """
        from app.repositories.candidate_repository import process_stages

        try:
            req = self._reqs.get_by_id(cand.get("requisition_id")) or {}
        except Exception:
            return None
        proc = (req.get("role_spec") or {}).get("hiring_process")
        return process_stages((proc or {}).get("steps") if isinstance(proc, dict) else None)

    def _tell_candidate(self, row: dict | None) -> None:
        """Whatever the new stage owes the person, sent from where the stage changed.

        Deliberately here rather than at the call sites. A rejection is decided in one place
        and told in another, and the telling is what gets dropped - not out of malice, but
        because by then the candidate is off the screen and the next one is on it. Hanging
        it off the transition means every path that rejects somebody also answers them,
        including the ones written later.

        It never raises: a mail server having a bad afternoon must not roll back a decision
        the team already made.
        """
        if not row:
            return
        try:
            from app.services.hiring.candidate_notice_service import CandidateNoticeService

            company = supabase.table("companies").select("name").eq(
                "id", row.get("company_id")).limit(1).execute().data or []
            CandidateNoticeService().notify(
                row, row.get("stage"),
                company_name=(company[0].get("name") if company else "") or "")
        except Exception as e:
            log.warning(f"candidate not told about stage '{row.get('stage')}': {e}")

    def screen_candidate(self, candidate_id: str, *, score: float, passed: bool,
                         notes: str = "", by: str = "human",
                         ats: dict | None = None) -> dict | None:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        refused = self._refuse(cand, "screened" if passed else "rejected")
        if refused:
            return refused
        scorecard = dict(cand.get("scorecard") or {})
        # Who judged, as a field rather than a prefix in the prose. Whether a score came
        # from the scheduled pass or a person is the question every later comparison turns
        # on, and reading it back out of a sentence breaks the day the sentence is reworded.
        scorecard["screen"] = {"score": score, "notes": notes, "at": now_iso(), "by": by}
        if ats:
            scorecard["ats"] = ats
        patch = {"screen_score": score, "scorecard": scorecard,
                 "stage": "screened" if passed else "rejected"}
        if not passed:
            patch["reject_reason"] = notes or "did not meet the role spec at screening"
        row = self._cands.patch(candidate_id, patch)
        if passed:
            self._reqs.set_status(cand["requisition_id"], "screening")
        self._tell_candidate(row)
        return row

    def record_outreach(self, candidate_id: str, *, channel: str, subject: str,
                        body: str, sent: bool) -> dict | None:
        """Log an outreach message against the candidate so the pipeline shows who was
        actually contacted, and when - whether it went out or is waiting on a connection."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        entry = {"at": now_iso(), "channel": channel, "subject": subject,
                 "body": body[:2000], "sent": sent}
        history = list((cand.get("scorecard") or {}).get("outreach") or [])
        history.append(entry)
        return self._cands.patch(candidate_id, {"scorecard": merge_scorecard(cand, "outreach", history)})

    # ── Résumé attachment ────────────────────────────────────────────────────

    def attach_resume(self, company_id: str, cand: dict, resume: tuple[str, bytes],
                      application: dict | None = None) -> None:
        """Persist the file, extract text, verify whose it is, and point the row at it.

        Parsing is deliberately NOT here. It is a multi-second model call, and running it
        inside the write that saves the file means a rate limit loses the résumé too.
        `ApplicationIntake` runs it as its own recorded, retryable step.
        """
        filename, data = resume
        from app.services.hiring.candidate_document_service import (
            CandidateDocumentService, extract_resume_text,
        )
        profile = dict(cand.get("profile") or {})
        try:
            stored = CandidateDocumentService().save(company_id, cand["id"], filename, data)
            profile["resume_file"] = stored
        except Exception as e:
            log.warning(f"résumé not stored for candidate {cand['id']}: {e}")
            return

        typed = ((application or {}).get("resume_text") or "").strip()[:20000]
        extracted = extract_resume_text(filename, data)
        profile["resume_text"] = (typed or extracted or profile.get("resume_text") or "")[:20000] or None
        if application:
            cover = (application.get("cover_note") or "").strip()[:5000]
            if cover:
                profile["cover_note"] = cover

        # Checked the moment the bytes land, and re-checked on every re-upload: a second
        # file is exactly when the wrong one gets attached, and a stale "verified" from
        # the first attempt would be worse than never having checked at all.
        from app.services.hiring.resume_identity import verify_identity

        profile["identity_check"] = verify_identity(
            claimed_name=cand.get("name") or "",
            claimed_email=profile.get("email") or "",
            resume_text=profile.get("resume_text"),
            has_resume_file=True,
        )
        if profile["identity_check"].get("needs_human"):
            log.warning(f"résumé identity mismatch on candidate {cand['id']} "
                        f"({profile.get('email')}): {profile['identity_check']['headline']}")

        patch: dict = {"profile": profile}
        # If the tick already held them for "no resume content", let the next tick
        # re-judge with the real text instead of leaving awaiting_human forever.
        scorecard = dict(cand.get("scorecard") or {})
        screen = dict(scorecard.get("screen") or {})
        if screen.get("awaiting_human"):
            scorecard.pop("screen", None)
            auto = dict(scorecard.get("auto") or {})
            auto["attempts"] = 0
            auto.pop("needs_human", None)
            scorecard["auto"] = auto
            patch["scorecard"] = scorecard
            patch["screen_score"] = None

        if not self._cands.patch(cand["id"], patch):
            # Compensating action. The bytes are in Storage and the row that was supposed
            # to point at them is not - so nothing can reach that file, including the
            # retention sweep, which walks candidates. An unreachable résumé is personal
            # data with no owner and no expiry, which is strictly worse than losing the
            # upload and asking them to send it again.
            from app.services.hiring.candidate_document_service import CandidateDocumentService

            log.error(f"résumé pointer not written for candidate {cand['id']}; "
                      f"deleting the stored file to avoid an orphan")
            CandidateDocumentService.delete(company_id, cand["id"], profile["resume_file"])

    # Kept under the old private name: HR specialists and the careers flow call it.
    _attach_resume = attach_resume


def _has_skill(parsed: dict, profile: dict, skill: str) -> bool:
    """Does this person list the skill? Matched against the parsed list first, then the
    raw text - a pool record written before the parser existed still answers."""
    want = (skill or "").strip().lower()
    if not want:
        return True
    for value in (parsed.get("skills") or []):
        if want in str(value).lower():
            return True
    return want in (profile.get("resume_text") or "").lower()
