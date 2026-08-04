"""
HiringService - the engine behind the HR department's end-to-end pipeline.

Requisition (job) → Listings/Candidates (pool) → screen → interview → offer
(human approval gate) → deploy → onboard.

Deploy forks by hire kind:
  - native_agent   → creates a real department_employees row in the target team
                     (born with base tools: memory/recall, web_search, approvals)
  - human          → prepared, but the actual invite is a gated owner action
                     (we never auto-email from an agent flow)
  - external_agent → adapter + paid entitlement are Phase 3; pricing is whatever
                     the user set on the listing - never invented here

Comp / budget / price are NEVER fabricated. If an offer needs a number and none
was provided, it is left blank and flagged for the human.
"""

from datetime import datetime, timezone

from app.repositories.requisition_repository import RequisitionRepository
from app.repositories.candidate_repository import CandidateRepository, stage_refusal
from app.repositories.listing_repository import ListingRepository
from app.repositories.agent_repository import AgentRepository
from app.repositories.memory_repository import MemoryRepository
from app.repositories.entitlement_repository import EntitlementRepository
from app.services.approval_service import ApprovalService
from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)

_SHELL_HINTS = ("engineer", "developer", "coding", "code", "data", "security",
                "devops", "backend", "ml", "analyst", "software")


class HiringService:

    def __init__(self):
        self._reqs = RequisitionRepository()
        self._cands = CandidateRepository()
        self._listings = ListingRepository()
        self._agents = AgentRepository()
        self._memory = MemoryRepository()

    # ── Requisition ───────────────────────────────────────────────────────────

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
                                   "by": by, "at": _now()}
        return self._reqs.set_hire_track(req_id, hire_type, spec)

    def get_requisition(self, req_id: str) -> dict | None:
        return self._reqs.get_by_id(req_id)

    def list_requisitions(self, company_id: str, status: str | None = None) -> list:
        return self._reqs.list_for_company(company_id, status)

    @staticmethod
    def role_match_key(title: str) -> str:
        """Normalize titles so 'SEO Analyst – Marketing' and 'Seo Analyst' collide."""
        import re
        t = (title or "").lower().replace("–", "-").replace("—", "-")
        t = re.sub(r"\s*-\s*marketing\s*$", "", t)
        t = re.sub(r"[^a-z0-9]+", " ", t)
        return " ".join(t.split())

    @staticmethod
    def _norm_place(value: str | None) -> str:
        import re
        return re.sub(r"[^a-z0-9]+", "", (value or "").lower())

    @staticmethod
    def _norm_seniority(value: str | None) -> str:
        return " ".join((value or "").lower().split())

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
                self.unpublish_requisition(company_id, req["id"])
            self._reqs.set_status(req["id"], "cancelled")
            spec = dict(req.get("role_spec") or {})
            spec["merged_into"] = keeper.get("id")
            spec["merged_at"] = _now()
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
        terms["at"] = _now()
        spec["owner_terms"] = terms
        patch: dict = {"role_spec": spec}
        if terms.get("location"):
            patch["location"] = terms["location"][:120]
        if terms.get("headcount"):
            patch["headcount"] = terms["headcount"]
        return self._reqs.set_public(req_id, patch)

    # ── Listings (the pool / inbound) ───────────────────────────────────────────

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

    # ── Talent pool: one record per person, across every role ────────────────────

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
        return {
            "id": listing["id"],
            "name": listing.get("title"),
            "email": listing.get("contact_email") or profile.get("email"),
            "phone": profile.get("phone"),
            "location": profile.get("location"),
            "links": profile.get("links") or [],
            "has_resume": bool(isinstance(profile.get("resume_file"), dict)),
            "first_seen": listing.get("created_at"),
            "applications": applications,
            "total_applications": len(applications),
        }

    def search_talent(self, company_id: str, query: str = "", limit: int = 50) -> list:
        """Search the pool by name, email or anything written in their profile. Matching
        happens here rather than in the database because a profile is free-form jsonb -
        skills, links, résumé text - and there is no column to index against."""
        q = (query or "").strip().lower()
        out = []
        for listing in self._listings.list_all(company_id, limit=200):
            profile = listing.get("profile") if isinstance(listing.get("profile"), dict) else {}
            if q:
                haystack = " ".join(str(v) for v in [
                    listing.get("title"), listing.get("contact_email"), listing.get("source"),
                    profile.get("location"), profile.get("resume_text"),
                    " ".join(profile.get("links") or []),
                ] if v).lower()
                if q not in haystack:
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
            })
            if len(out) >= limit:
                break
        return out

    # ── Careers page (public) ───────────────────────────────────────────────────
    # Publishing is a deliberate act, never a side effect of a status change: a
    # requisition moves to 'open' the moment HR starts work on it, and that is a long
    # way from "this text is ready for the internet to read".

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

        patch: dict = {"published_at": _now()}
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

    def public_jobs(self, company_id: str) -> list:
        """Every role a stranger may see. Published AND still hiring - a filled role that
        nobody remembered to take down keeps collecting applications otherwise."""
        rows = [r for r in self._reqs.list_published(company_id)
                if r.get("status") not in ("draft", "filled", "closed", "cancelled")]
        depts = _dept_names([r.get("target_department_id") for r in rows])
        return [_public_job_view(r, depts) for r in rows]

    def public_job(self, company_id: str, slug: str) -> dict | None:
        req = self._reqs.get_by_slug(company_id, slug)
        if not req or req.get("status") in ("draft", "filled", "closed", "cancelled"):
            return None
        return _public_job_view(req, _dept_names([req.get("target_department_id")]), detail=True)

    def apply_to_job(self, company_id: str, slug: str, application: dict,
                     resume: tuple[str, bytes] | None = None) -> dict:
        """An application from the careers page becomes an ordinary candidate in the same
        pipeline HR already works. Nothing here is trusted: every field is capped, and the
        applicant only ever names the job by slug - they never choose a requisition id.

        `resume` is an optional (filename, bytes) pair. It is stored only after the
        candidate row exists, so a refused application never leaves a file behind."""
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
                    self._attach_resume(company_id, existing, resume, application)
                    return {
                        "applied": True, "duplicate": True, "resume_updated": True,
                        "candidate_id": existing["id"],
                        "applicant_name": name, "applicant_email": email,
                        "role_title": req.get("title"),
                    }
                return {"applied": True, "duplicate": True}

        links = [str(u).strip()[:300] for u in (application.get("links") or [])
                 if str(u or "").strip()][:5]
        profile = {
            "email": email,
            "phone": (application.get("phone") or "").strip()[:40] or None,
            "location": (application.get("location") or "").strip()[:120] or None,
            "links": links,
            "cover_note": (application.get("cover_note") or "").strip()[:5000] or None,
            "resume_text": (application.get("resume_text") or "").strip()[:20000] or None,
            "applied_at": _now(),
        }
        # Every application goes through the pool, so the same person applying to a second
        # role is recognised as the same person rather than arriving as a stranger.
        talent = self.find_or_create_talent(company_id, name=name, email=email, profile=profile)
        cand = self.add_candidate(company_id, req["id"], name=name, kind="human",
                                  source="careers", profile=profile,
                                  listing_id=(talent or {}).get("id"))
        if not cand:
            return {"error": "could not record the application"}

        if resume:
            self._attach_resume(company_id, cand, resume, application)

        log.info(f"Careers application for {req.get('title')} ({company_id}): {email}")
        # The caller responds with {"applied": True} and nothing else - the stored row
        # would tell any applicant what the company already knows about them, and hand out
        # internal ids on a public endpoint. These extra fields exist so the controller can
        # send the receipt email; they are not part of the HTTP response.
        return {"applied": True, "candidate_id": cand["id"], "applicant_name": name,
                "applicant_email": email, "role_title": req.get("title")}

    def _attach_resume(self, company_id: str, cand: dict, resume: tuple[str, bytes],
                       application: dict | None = None) -> None:
        """Persist the file, extract text for screening, clear a prior empty auto-hold."""
        filename, data = resume
        from app.services.candidate_document_service import (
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

        self._cands.patch(cand["id"], patch)

    # ── Marketplace (verified third-party agents - Model A) ──────────────────────

    def list_marketplace_agents(self) -> list:
        """The verified global registry of external agents any company can hire.
        (Lazy import - marketplace_service imports HiringService.)"""
        from app.services.marketplace_service import MarketplaceService
        return MarketplaceService().catalog()

    def add_marketplace_candidate(self, company_id: str, requisition_id: str,
                                  marketplace_agent_id: str) -> dict:
        """Import a verified marketplace agent into this company's pool and drop it into
        a requisition as a sourced candidate. The vendor endpoint + publisher pricing
        ride along, so offer→deploy→entitlement→adapter runs it with no extra setup."""
        from app.services.marketplace_service import MarketplaceService
        res = MarketplaceService().import_to_company(company_id, marketplace_agent_id)
        if res.get("error"):
            return res
        listing = res.get("listing") or {}
        cand = self.add_candidate_from_listing(requisition_id, listing.get("id"))
        if not cand:
            return {"error": "imported the listing but failed to add it as a candidate",
                    "listing_id": listing.get("id")}
        return {"candidate": cand, "listing_id": listing.get("id"), "vendor": listing.get("vendor")}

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

    # ── Candidates ──────────────────────────────────────────────────────────────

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

    def _refuse(self, cand: dict, target: str) -> dict | None:
        """The refusal as something a caller can show, rather than a silent None.

        The repository stops the write either way. This exists so the person on the other
        end learns WHICH step is missing instead of watching a button do nothing.
        """
        why = stage_refusal(cand.get("stage"), target, kind=cand.get("kind"))
        return {"error": why, "stage": cand.get("stage"),
                "candidate_id": cand.get("id")} if why else None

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
            from app.services.candidate_notice_service import CandidateNoticeService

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
        scorecard["screen"] = {"score": score, "notes": notes, "at": _now(), "by": by}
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

    def interview_candidate(self, candidate_id: str, *, score: float, passed: bool,
                            notes: str = "", evidence: dict | None = None) -> dict | None:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        refused = self._refuse(cand, "interviewed" if passed else "rejected")
        if refused:
            return refused
        scorecard = dict(cand.get("scorecard") or {})
        scorecard["interview"] = {"score": score, "notes": notes, "evidence": evidence or {}, "at": _now()}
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

        booking = {"at": _now(), "starts_at": starts_at, "title": title,
                   "duration_minutes": duration_minutes, "join_url": join_url,
                   "calendar_item_id": (item or {}).get("id"), "notes": notes}
        row = self._cands.patch(candidate_id, {"scorecard": _merge(cand, "interview_booking", booking)})
        return {"candidate": row, "booking": booking, "on_calendar": bool(item)}

    def record_outreach(self, candidate_id: str, *, channel: str, subject: str,
                        body: str, sent: bool) -> dict | None:
        """Log an outreach message against the candidate so the pipeline shows who was
        actually contacted, and when - whether it went out or is waiting on a connection."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        entry = {"at": _now(), "channel": channel, "subject": subject,
                 "body": body[:2000], "sent": sent}
        history = list((cand.get("scorecard") or {}).get("outreach") or [])
        history.append(entry)
        return self._cands.patch(candidate_id, {"scorecard": _merge(cand, "outreach", history)})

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
            "scorecard": _merge(cand, "offer", {"at": _now(), "terms": terms or {}}),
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

    # ── Deploy (the fork) ───────────────────────────────────────────────────────

    def deploy_hire(self, candidate_id: str) -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return {"error": "candidate not found"}
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}

        # Hard human gate: nobody is deployed until the owner approves the hire.
        # "We do the hiring for now" - the agents can recommend, only a human commits.
        approval_id = req.get("approval_id")
        if approval_id:
            try:
                appr = supabase.table("approvals").select("status").eq("id", approval_id).maybe_single().execute()
                status = ((appr.data or {}).get("status") if appr else None) or "pending"
            except Exception:
                status = "pending"
            if status not in ("approved", "completed"):
                return {"blocked": True, "reason": f"hire not approved yet (approval is '{status}')",
                        "approval_id": approval_id,
                        "next": "Wait for the owner to approve the hire in the Approvals queue, then deploy."}
        else:
            return {"blocked": True, "reason": "no offer/approval on record - make_offer first",
                    "next": "Run make_offer to raise the hire-approval gate before deploying."}

        # Gate cleared - NOW commit the hire. (mark_hired must NOT run before this check,
        # or a blocked deploy strands the candidate in 'hired' with no way forward.)
        self.mark_hired(candidate_id)
        kind = cand.get("kind")

        if kind == "native_agent":
            return self._deploy_native_agent(cand, req)
        if kind == "human":
            self._cands.patch(candidate_id, {"stage": "deployed",
                                             "scorecard": _merge(cand, "deploy", {"status": "invite_pending", "at": _now()})})
            return {"deployed": True, "kind": "human", "deploy_status": "invite_pending",
                    "next": "Human hire approved - send the invitation from the Team page (email is an owner action, not auto-sent)."}
        return self._deploy_external_agent(cand, req)

    def _deploy_native_agent(self, cand: dict, req: dict) -> dict:
        target_dept = req.get("target_department_id")
        if not target_dept:
            return {"error": "requisition has no target department to deploy into"}
        name = cand.get("name") or "New Agent"
        role = req.get("role_slug") or _slugify(req.get("title") or "specialist")
        spec = req.get("role_spec") or {}
        dept_name = _dept_name(target_dept)
        mission = (spec.get("mission") or req.get("title") or "").strip()
        role_title = role.replace("_", " ").title()
        persona = (f"You are {name}, the {role_title} on the {dept_name} team. "
                   f"{mission + '.' if mission and not mission.endswith('.') else mission} "
                   f'You never say "I am an AI." You are {name}.').replace("  ", " ").strip()

        blob = f"{role} {req.get('title','')} {mission}".lower()
        caps = ["integrations"] + (["shell"] if any(h in blob for h in _SHELL_HINTS) else [])

        agent = self._agents.create_agent(
            target_dept, name, role, persona,
            node_type="specialist", field=spec.get("mission") or role_title, tools=None,
        )
        if not agent:
            return {"error": "failed to create the agent in the target department"}
        try:
            self._agents._db.table("department_employees").update(
                {"capabilities": caps}).eq("id", agent["id"]).execute()
        except Exception as e:
            log.info(f"deployed agent caps not persisted: {e}")

        self._cands.patch(cand["id"], {"stage": "deployed", "hired_employee_id": agent["id"],
                                       "scorecard": _merge(cand, "deploy", {"status": "live", "employee_id": agent["id"], "at": _now()})})
        return {"deployed": True, "kind": "native_agent", "deploy_status": "live",
                "employee_id": agent["id"], "department": dept_name, "capabilities": caps,
                "next": f"{name} is live on {dept_name} with base tools (memory, web, approvals). Hand to onboarding."}

    def _deploy_external_agent(self, cand: dict, req: dict) -> dict:
        """Deploy a PAID third-party agent: employee row flagged 'external' (routed
        to ExternalAgentAdapter - scoped memory, no side-effect tools) + an
        entitlement carrying the user-set pricing and the vendor endpoint."""
        target_dept = req.get("target_department_id")
        if not target_dept:
            return {"error": "requisition has no target department to deploy into"}
        listing = (self._listings.get_by_id(cand["listing_id"]) if cand.get("listing_id") else None) or {}
        name = cand.get("name") or listing.get("title") or "External Agent"
        role = req.get("role_slug") or _slugify(req.get("title") or "external_specialist")
        vendor = listing.get("vendor")

        agent = self._agents.create_agent(
            target_dept, name, role,
            f"External vendor agent ({vendor or 'third-party'}) hired for: "
            f"{(req.get('role_spec') or {}).get('mission') or req.get('title') or role}. "
            "Runs via the containment adapter with department-scoped memory.",
            node_type="specialist", field=(req.get("role_spec") or {}).get("mission"), tools=None,
        )
        if not agent:
            return {"error": "failed to create the external agent's employee row"}
        try:
            self._agents._db.table("department_employees").update(
                {"capabilities": ["external"]}).eq("id", agent["id"]).execute()
        except Exception as e:
            log.info(f"external caps not persisted: {e}")

        # Entitlement: pricing copied from the listing the user created - never invented.
        ent = EntitlementRepository().create_entitlement({
            "company_id": cand["company_id"], "employee_id": agent["id"],
            "listing_id": cand.get("listing_id"), "candidate_id": cand["id"],
            "vendor": vendor,
            "price_amount": listing.get("price_amount"),
            "price_currency": listing.get("price_currency") or "USD",
            "price_period": listing.get("price_period") or "month",
            "endpoint": listing.get("endpoint") or {},
            "status": "active",
        })
        has_endpoint = bool(((listing.get("endpoint") or {}).get("url") or "").strip())
        status = "live" if has_endpoint else "endpoint_pending"
        self._cands.patch(cand["id"], {"stage": "deployed", "hired_employee_id": agent["id"],
                                       "scorecard": _merge(cand, "deploy",
                                                           {"status": status, "employee_id": agent["id"],
                                                            "entitlement_id": (ent or {}).get("id"),
                                                            "at": _now()})})
        price_note = (f"{listing.get('price_amount')} {listing.get('price_currency') or 'USD'}/"
                      f"{listing.get('price_period') or 'month'}" if listing.get("price_amount") is not None
                      else "no price on the listing - needs your input")
        return {"deployed": True, "kind": "external_agent", "deploy_status": status,
                "employee_id": agent["id"], "entitlement_id": (ent or {}).get("id"),
                "pricing": price_note,
                "next": ("Live with scoped (department-only) memory." if has_endpoint else
                         "Deployed but idle: add the vendor endpoint URL on its entitlement to activate. "
                         "Nothing is charged by this system - the price is what you agreed with the vendor.")}

    # ── External-agent lifecycle: pause / resume / remove-and-forget ───────────

    def set_external_agent_status(self, employee_id: str, status: str) -> dict:
        """Pause or resume a paid external agent (adapter refuses to run unless active)."""
        ents = EntitlementRepository()
        ent = ents.get_for_employee(employee_id)
        if not ent:
            return {"error": "no entitlement found for this agent"}
        row = ents.set_status(ent["id"], status)
        return {"employee_id": employee_id, "status": (row or {}).get("status") or status}

    def remove_external_agent(self, company_id: str, employee_id: str) -> dict:
        """Remove a hired external agent: cancel the subscription, deactivate the
        employee row, and PURGE every memory row it wrote. Next hire starts blank."""
        ents = EntitlementRepository()
        ent = ents.get_for_employee(employee_id)
        if ent:
            ents.set_status(ent["id"], "cancelled")
        try:
            self._agents._db.table("department_employees").update(
                {"is_active": False}).eq("id", employee_id).execute()
        except Exception as e:
            log.warning(f"external deactivate failed: {e}")
        purged = self._memory.purge_agent(company_id, employee_id)
        return {"removed": True, "employee_id": employee_id,
                "entitlement": "cancelled" if ent else "none",
                "memories_purged": purged,
                "note": "Nothing this agent learned is retained."}

    # ── Onboard ─────────────────────────────────────────────────────────────────

    def onboard_hire(self, candidate_id: str, *, ramp_plan: str = "", first_task: str = "") -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return {"error": "candidate not found"}
        refused = self._refuse(cand, "onboarded")
        if refused:
            return refused
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}
        scorecard = _merge(cand, "onboard", {"ramp_plan": ramp_plan, "first_task": first_task, "at": _now()})
        self._cands.patch(candidate_id, {"stage": "onboarded", "scorecard": scorecard})

        # Seed the hire's onboarding memory - SCOPED to the target department, never
        # company-wide (matches the scoped-memory rule for non-native hires too).
        if ramp_plan:
            try:
                self._memory.save(
                    company_id=cand["company_id"], memory_type="onboarding",
                    title=f"Onboarding: {cand.get('name')}",
                    content=(ramp_plan + (f"\nFirst task: {first_task}" if first_task else ""))[:600],
                    source="agent:onboarding_specialist",
                    department_id=req.get("target_department_id"),
                    agent_id=cand.get("hired_employee_id"),
                )
            except Exception as e:
                log.info(f"onboarding memory seed failed: {e}")

        # If the requisition's headcount is met by onboarded hires, mark it filled.
        try:
            onboarded = [c for c in self._cands.list_for_requisition(cand["requisition_id"])
                         if c.get("stage") == "onboarded"]
            if len(onboarded) >= int(req.get("headcount") or 1):
                self._reqs.set_status(cand["requisition_id"], "filled")
        except Exception:
            pass

        return {"onboarded": True, "candidate": cand.get("name"),
                "next": "Hire is onboarded. Requisition updated."}

    # ── Read model for the director / dashboard ─────────────────────────────────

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

        by_stage: dict[str, list] = {}
        for c in cands:
            profile = c.get("profile") if isinstance(c.get("profile"), dict) else {}
            screen_meta = ((c.get("scorecard") or {}).get("screen")
                           if isinstance(c.get("scorecard"), dict) else None) or {}
            ats_meta = ((c.get("scorecard") or {}).get("ats")
                        if isinstance(c.get("scorecard"), dict) else None)
            by_stage.setdefault(c.get("stage") or "sourced", []).append(
                {"id": c["id"], "name": c.get("name"), "kind": c.get("kind"),
                 "screen": c.get("screen_score"), "interview": c.get("interview_score"),
                 # Auto-screen can leave a human at sourced with a score while a person
                 # decides - surface that so the board does not look idle.
                 "awaiting_decision": bool(screen_meta.get("awaiting_human")),
                 "screen_notes": (screen_meta.get("notes") or "")[:400] or None,
                 "reject_reason": (c.get("reject_reason") or "")[:400] or None,
                 "ats": ats_meta if isinstance(ats_meta, dict) else None,
                 # Where they came from, and how to reach them: an application off the
                 # careers page is useless if the recruiter has to open a row to find
                 # the email the person just typed in.
                 "source": c.get("source"), "email": profile.get("email"),
                 "has_resume": bool(isinstance(profile.get("resume_file"), dict)
                                    and profile["resume_file"].get("name")),
                 "listing_id": c.get("listing_id"),
                 "prior_applications": prior.get(c.get("listing_id"), 0)})
        return {"requisition": {"id": req.get("id"), "title": req.get("title"),
                                "status": req.get("status"), "hire_type": req.get("hire_type"),
                                "headcount": req.get("headcount")},
                "candidates_by_stage": by_stage, "total": len(cands)}


# ── helpers ──────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _merge(cand: dict, key: str, value: dict) -> dict:
    sc = dict(cand.get("scorecard") or {})
    sc[key] = value
    return sc


def _slugify(text: str) -> str:
    return "_".join((text or "").lower().split())[:60] or "specialist"


def _public_job_view(req: dict, dept_names: dict, *, detail: bool = False) -> dict:
    """The public shape of a job. Built by naming each field rather than stripping a few
    off the row - a column added later (an internal note, a budget) then stays private by
    default instead of appearing on the website the day it is created."""
    view = {
        "slug": req.get("public_slug"),
        "title": req.get("title"),
        "team": dept_names.get(req.get("target_department_id")),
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


def _dept_names(dept_ids: list) -> dict:
    """Team names for a batch of departments - one query, so a careers page with twenty
    roles doesn't make twenty round trips."""
    ids = [d for d in dict.fromkeys(dept_ids) if d]
    if not ids:
        return {}
    try:
        rows = supabase.table("departments").select("id,name").in_("id", ids).execute().data or []
        return {r["id"]: r.get("name") for r in rows}
    except Exception as e:
        log.info(f"department names lookup failed: {e}")
        return {}


def _dept_name(dept_id: str) -> str:
    try:
        row = supabase.table("departments").select("name").eq("id", dept_id).maybe_single().execute()
        name = (row.data or {}).get("name") if row else None
        return name or "the target"
    except Exception:
        return "the target"
