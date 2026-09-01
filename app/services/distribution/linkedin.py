"""The company's own LinkedIn page - the post, not the job board.

Worth being exact about which of the two this is, because they share a name and nothing
else. LinkedIn's JOB POSTING API is Talent Solutions: a partner agreement, a contract and
an approval process, and no integration platform can hand it over. What this does is
publish a post from the company page that links to the role on the careers site - which is
what most companies actually do, reaches the followers they already have, and needs only
the page connection they already have.

So the honest framing everywhere in the product is "share it from your page", never
"posted to LinkedIn Jobs". A recruiter who believes the second one has stopped looking for
candidates on the strength of something that never happened.

Withdrawal is the other thing this is careful about. There is no unpost: a share that has
been live has been seen, and taking the role down here does not reach into anyone's feed.
Rather than reporting a clean withdrawal it did not perform, it hands back the post URL and
says plainly that the post is still up.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository
from app.services.distribution.base import DistributionResult, JobBoardAdapter, JobPost

log = get_logger(__name__)

PROVIDER = "linkedin"
#: The catalog action that posts AS THE COMPANY. The personal-profile one is a different
#: action and a different audience; picking it by accident posts a job ad to the founder's
#: own timeline, which is a thing they would have wanted to decide.
ACTION = "linkedin-create-organization-share"


class LinkedInPageAdapter(JobBoardAdapter):
    """Publishes a role to the company's LinkedIn page as a post."""

    key = "linkedin_page"
    label = "LinkedIn company page"
    delivery = "push"

    def __init__(self, integrations: IntegrationRepository | None = None):
        self._integrations = integrations or IntegrationRepository()

    # ── Configuration ────────────────────────────────────────────────────────

    def organization_urn(self, company_id: str) -> str | None:
        """Which page to post from. Recorded on the integration, never guessed.

        An account can administer several pages, and posting a job to the wrong one is not
        recoverable by editing - it has already appeared in the wrong followers' feeds.
        """
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        config = row.get("config") or {}
        urn = (config.get("organization_urn") or config.get("organization_id") or "").strip()
        if not urn:
            return None
        return urn if urn.startswith("urn:") else f"urn:li:organization:{urn}"

    def is_configured(self, company_id: str) -> bool:
        """Connected AND told which page. Either one alone fails at publish time, and a
        role that silently went nowhere is the failure that costs a hire."""
        from app.utils.provider_utils import is_provider_connected

        try:
            if not is_provider_connected(self._integrations, company_id, PROVIDER):
                return False
        except Exception as e:
            log.info(f"linkedin connection check failed: {e}")
            return False
        return bool(self.organization_urn(company_id))

    # ── Publishing ───────────────────────────────────────────────────────────

    @staticmethod
    def compose(post: JobPost) -> str:
        """The post text. Every line comes from the role as published - nothing added.

        No invented salary, no "competitive package", no urgency the company never
        expressed. The careers URL does the rest of the work.
        """
        lines = [f"We're hiring: {post.title}"]
        where = post.location or ("Remote" if post.remote else "")
        detail = " · ".join(p for p in (post.team, where, post.employment_type) if p)
        if detail:
            lines.append(detail)
        if post.salary:
            lines.append(post.salary)
        summary = (post.description or "").strip().split("\n\n")[0].strip()
        if summary:
            lines.append("")
            lines.append(summary[:600])
        lines.append("")
        lines.append(f"Apply here: {post.url}")
        return "\n".join(lines)

    def publish(self, company_id: str, post: JobPost) -> DistributionResult:
        urn = self.organization_urn(company_id)
        if not urn:
            return DistributionResult(
                channel=self.key, state="skipped",
                detail="No LinkedIn page is selected for this workspace")

        result = self._run(company_id, {
            "organizationUrn": urn,
            "text": self.compose(post),
            "visibility": "PUBLIC",
        })
        if not result.get("success"):
            return DistributionResult(
                channel=self.key, state="failed",
                detail=str(result.get("error") or "LinkedIn rejected the post")[:600])

        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        post_id = str(data.get("id") or data.get("activity") or "") or None
        return DistributionResult(
            channel=self.key, state="live",
            detail="Posted from your LinkedIn page",
            external_id=post_id,
            url=f"https://www.linkedin.com/feed/update/{post_id}" if post_id else None)

    def withdraw(self, company_id: str, post: JobPost) -> DistributionResult:
        """There is no unpost. Said plainly rather than reported as done."""
        return DistributionResult(
            channel=self.key, state="manual",
            detail="The role is down on your careers page. The LinkedIn post is still up - "
                   "delete it from your page if you want it removed.")

    # ── Plumbing ─────────────────────────────────────────────────────────────

    def _run(self, company_id: str, props: dict) -> dict:
        """Call the action from sync code, whether or not a loop is already running."""
        from app.services.integrations.integration_action_service import IntegrationActionService

        coro = IntegrationActionService().execute(company_id, PROVIDER, ACTION, props)
        try:
            return asyncio.run(coro)
        except RuntimeError:
            # Already inside a loop (a request handler): run it on its own thread rather
            # than failing, since distribution is called from both worlds.
            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result()
        except Exception as e:
            log.warning(f"linkedin publish failed: {e}")
            return {"success": False, "error": str(e)[:300]}
