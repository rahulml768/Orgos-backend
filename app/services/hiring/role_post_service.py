"""Sourcing people from a post the company already made.

LinkedIn's Job Posting API stopped taking new partners, and Indeed's free feed visibility
ended in March 2026 - both now sit behind partner programmes measured in months. That
closes job BOARDS. It does not close posting: a job post on a company page is an ordinary
organic post, which the company can already publish and which this product can already
read, because marketing has been reading comments on company posts for a while.

So the sourcing loop runs on the door that is open. The company posts the role. People
comment. The comments become APPLICANTS - not candidates.

That distinction is the whole design. A comment saying "interested!" gives a name and
nothing else: no résumé, no address, no way to tell whether this is the same person who
applied last month. Writing it into the pipeline as a candidate produces a row that cannot
be screened, cannot be emailed, and will not deduplicate - a pipeline that looks full and
answers nobody. Replying with the careers link costs one message and produces a real
application, with everything the rest of this already knows how to use.

Nobody is replied to without a person approving it first. One agent-shaped reply under a
job post is embarrassing in a way an email never is, because everybody else can see it.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)

#: Pull a LinkedIn URN out of a post URL, or accept one directly.
_URN = re.compile(r"urn:li:(?:activity|share|ugcPost):\d+")
_ACTIVITY = re.compile(r"activity[:-](\d{6,})")

#: Comments read in one pass. A small company's job post does not get hundreds, and a cap
#: keeps one call from turning into a page of noise nobody reads.
MAX_COMMENTS = 60


def extract_urn(text: str) -> str:
    text = (text or "").strip()
    found = _URN.search(text)
    if found:
        return found.group(0)
    found = _ACTIVITY.search(text)
    return f"urn:li:activity:{found.group(1)}" if found else text


class RolePostService:
    """Reads a role's post and turns interest into applications."""

    #: Also reachable on the class, because callers hold the service and not the module.
    extract_urn = staticmethod(extract_urn)

    def __init__(self, company_id: str) -> None:
        self.company_id = company_id

    # ── Remembering where the post is ────────────────────────────────────────

    @staticmethod
    def remember_post(requisition: dict, post_url: str) -> dict:
        """The post reference, kept on the requisition's spec.

        Kept because the interesting comments arrive over days, and a link that only exists
        in one chat message is one nobody can find on Thursday.
        """
        spec = dict(requisition.get("role_spec") or {})
        spec["post"] = {"url": post_url, "urn": extract_urn(post_url)}
        return spec

    @staticmethod
    def post_of(requisition: dict) -> dict:
        return ((requisition.get("role_spec") or {}).get("post") or {})

    # ── Reading who showed interest ──────────────────────────────────────────

    def read_comments(self, urn: str) -> dict:
        """The raw comment payload, or why it could not be read."""
        import asyncio

        from app.services.integrations.integration_action_service import IntegrationActionService

        try:
            res = asyncio.run(IntegrationActionService().execute(
                self.company_id, "linkedin", "linkedin-retrieve-comments-shares",
                {"entityUrn": urn, "max": MAX_COMMENTS}))
        except Exception as e:
            return {"error": f"could not read the post's comments: {str(e)[:140]}"}
        if not res.get("success", True) and res.get("error"):
            return {"error": f"LinkedIn returned: {res.get('error')}. Check the post link "
                             f"and that this account can see the post."}
        return {"raw": json.dumps(res.get("data") or res.get("result") or res,
                                  default=str)[:8000]}

    @staticmethod
    def careers_link(company_slug: str | None, job_slug: str | None,
                     base: str = "") -> str | None:
        """Where a commenter should actually go. None when the role is not published -
        inviting somebody to apply at a page that does not exist is worse than not asking.
        """
        if not company_slug or not job_slug:
            return None
        return f"{base.rstrip('/')}/careers/{company_slug}/{job_slug}"
