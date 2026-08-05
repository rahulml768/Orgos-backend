"""Distribution: putting a published role in front of people who are not on our site.

The hiring workflow calls two methods here - `distribute` when a role goes live and
`withdraw` when it comes down - and knows nothing else. That is the whole point of the
seam: adding LinkedIn is a new adapter and a registry line, not a change to publishing.

Distribution is best-effort by design. A board being down must never stop a role being
published on the company's own careers page, because the careers page is the thing that
actually belongs to them. Every attempt is recorded with its state, so a channel that
failed is visible rather than assumed.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.db.client import supabase
from app.repositories.requisition_repository import RequisitionRepository
from app.services.distribution.base import DistributionResult, JobPost
from app.services.distribution.feed import build_json, build_xml, careers_url, feed_url
from app.services.distribution.registry import all_adapters, enabled_for, get_adapter
from app.services.hiring.careers import public_job_view
from app.services.hiring.common import dept_names

log = get_logger(__name__)

#: Statuses that mean a role should not be in front of anyone.
_NOT_HIRING = ("draft", "filled", "closed", "cancelled")


class DistributionService:

    def __init__(self):
        self._reqs = RequisitionRepository()

    # ── What the workflow calls ──────────────────────────────────────────────

    def distribute(self, company: dict, req: dict) -> list[dict]:
        """Push/list one newly published role on every configured channel."""
        post = self.build_post(company, req)
        if not post:
            return []
        results = []
        for adapter in enabled_for(company["id"]):
            results.append(self._run(adapter.publish, adapter.key, company["id"], req, post))
        return results

    def withdraw(self, company: dict, req: dict) -> list[dict]:
        post = self.build_post(company, req, require_published=False)
        if not post:
            return []
        results = []
        for adapter in all_adapters():
            results.append(self._run(adapter.withdraw, adapter.key, company["id"], req, post))
        return results

    def _run(self, action, channel: str, company_id: str, req: dict,
             post: JobPost) -> dict:
        try:
            result = action(company_id, post)
        except Exception as e:
            log.warning(f"distribution to '{channel}' failed for {req.get('id')}: {e}")
            result = DistributionResult(channel=channel, state="failed",
                                        detail=str(e)[:600])
        self._record(result, company_id=company_id, requisition_id=req["id"])
        return {"channel": result.channel, "state": result.state,
                "detail": result.detail, "url": result.url}

    # ── Status ───────────────────────────────────────────────────────────────

    def channels(self, company_id: str, company_slug: str | None = None) -> dict:
        """What is available, and the addresses to hand to a board."""
        return {
            "channels": [a.describe(company_id) for a in all_adapters()],
            "feed_urls": {
                "xml": feed_url(company_slug, "xml") if company_slug else None,
                "json": feed_url(company_slug, "json") if company_slug else None,
            } if company_slug else {"xml": None, "json": None},
            "note": ("Submit the feed URL to each board once. Every role you publish "
                     "afterwards is carried automatically - there is nothing to do per "
                     "role."),
        }

    def status_for(self, requisition_id: str) -> list[dict]:
        try:
            return (supabase.table("job_distributions").select("*")
                    .eq("requisition_id", requisition_id)
                    .order("last_synced_at", desc=True).execute().data) or []
        except Exception as e:
            log.warning(f"distribution status lookup failed: {e}")
            return []

    # ── Feed documents ───────────────────────────────────────────────────────

    def feed(self, company: dict, fmt: str = "xml"):
        """Every role this workspace currently wants strangers to see."""
        posts = self.posts_for(company)
        name = company.get("name") or "Careers"
        slug = company.get("public_slug") or company.get("id")
        if fmt == "json":
            return build_json(posts, company_name=name, company_slug=slug)
        return build_xml(posts, company_name=name, company_slug=slug)

    def posts_for(self, company: dict) -> list[JobPost]:
        rows = [r for r in self._reqs.list_published(company["id"])
                if r.get("status") not in _NOT_HIRING]
        depts = dept_names([r.get("target_department_id") for r in rows])
        out = []
        for req in rows:
            post = self.build_post(company, req, _dept_lookup=depts)
            if post:
                out.append(post)
        return out

    def build_post(self, company: dict, req: dict, *, require_published: bool = True,
                   _dept_lookup: dict | None = None) -> JobPost | None:
        """A requisition as a job board sees it.

        Built from `public_job_view` - the same serializer the careers page uses - so a
        field that is private on the website cannot become public by taking a different
        route out of the building.
        """
        slug = req.get("public_slug")
        company_slug = company.get("public_slug")
        if not slug or not company_slug:
            return None
        if require_published and not req.get("published_at"):
            return None

        lookup = _dept_lookup if _dept_lookup is not None else dept_names(
            [req.get("target_department_id")])
        view = public_job_view(req, lookup, detail=True)
        description = (view.get("description") or view.get("mission") or "").strip()
        if not description:
            # A board post with no description is rejected by most aggregators and
            # ignored by every candidate. Better absent than empty.
            return None

        location = view.get("location")
        return JobPost(
            slug=slug,
            title=view.get("title") or req.get("title") or "Role",
            description=description,
            url=careers_url(company_slug, slug),
            company_name=company.get("name") or "",
            company_slug=company_slug,
            posted_at=view.get("posted_at"),
            location=location,
            employment_type=view.get("employment_type"),
            team=view.get("team"),
            salary=_stated_salary(req),
            remote=_looks_remote(location),
        )

    # ── Recording ────────────────────────────────────────────────────────────

    def _record(self, result: DistributionResult, *, company_id: str,
                requisition_id: str) -> None:
        row = result.as_row(company_id=company_id, requisition_id=requisition_id)
        try:
            supabase.table("job_distributions").upsert(
                row, on_conflict="requisition_id,channel").execute()
        except Exception as e:
            # The role IS distributed either way; only the record of it was lost. Loud,
            # because a missing row makes the board under-report where a job went.
            log.warning(f"distribution row not written ({result.channel}): {e}")


def _stated_salary(req: dict) -> str | None:
    """The compensation the OWNER recorded, or nothing.

    Boards rank posts with pay higher and some refuse posts without it. That pressure is
    exactly why this reads one field and never composes a range from a budget, a market
    rate or a previous role.
    """
    terms = ((req.get("role_spec") or {}).get("owner_terms") or {})
    band = (terms.get("comp_band") or terms.get("comp") or "").strip()
    return band[:120] or None


def _looks_remote(location: str | None) -> bool:
    """Whether the role's own location says remote. Not inferred from anything else."""
    return "remote" in (location or "").casefold()
