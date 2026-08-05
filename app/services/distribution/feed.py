"""The job feed: one public document per workspace that aggregators crawl.

This is how most companies actually reach Indeed, Google Jobs and the niche boards, and
it needs no partner account, no OAuth and no approval - which is why it is the channel
that ships first. You publish a role, it appears in the feed, and whoever you gave the
feed URL to picks it up on their next crawl.

Two things this file is careful about, both of which are ways a feed goes quietly wrong:

  * **It emits only the public view.** Every field comes from the same serializer the
    careers page uses. A feed built from the raw requisition row is how the screening
    bar, the internal budget or a recruiter's note ends up on Indeed.
  * **It never invents a salary.** Boards rank posts with pay higher and some reject
    posts without it, which is precisely the pressure that produces a plausible invented
    band. If the owner did not state one, the element is absent.

The XML is Indeed's long-standing feed shape, which the other aggregators also read. The
JSON is for anything modern that would rather not parse XML, and for our own debugging.
"""

from __future__ import annotations

from datetime import datetime, timezone
from xml.sax.saxutils import escape

from app.core.config import FRONTEND_URL
from app.core.logger import get_logger
from app.services.distribution.base import DistributionResult, JobBoardAdapter, JobPost

log = get_logger(__name__)


def careers_url(company_slug: str, job_slug: str | None = None) -> str:
    base = f"{FRONTEND_URL}/careers/{company_slug}"
    return f"{base}/{job_slug}" if job_slug else base


def feed_url(company_slug: str, fmt: str = "xml") -> str:
    """The address to hand to an aggregator. Stable, public, per workspace."""
    from app.core.config import BACKEND_PUBLIC_URL

    return f"{BACKEND_PUBLIC_URL}/api/v1/hiring/public/{company_slug}/feed.{fmt}"


# ── Building the documents ───────────────────────────────────────────────────

def _cdata(value: str | None) -> str:
    """Wrap free text so markup in a job description cannot break the document.

    `]]>` inside the text would close the section early, so it is split across two
    sections - the standard trick, and the one thing that actually breaks feeds in
    practice when a description contains code samples.
    """
    text = (value or "").replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[{text}]]>"


def build_xml(posts: list[JobPost], *, company_name: str, company_slug: str) -> str:
    """Indeed-compatible XML. Read by Indeed and most aggregators that accept a feed."""
    now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S %Z") or ""
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<source>",
        f"  <publisher>{escape(company_name)}</publisher>",
        f"  <publisherurl>{escape(careers_url(company_slug))}</publisherurl>",
        f"  <lastBuildDate>{escape(now)}</lastBuildDate>",
    ]
    for post in posts:
        lines.append("  <job>")
        lines.append(f"    <referencenumber>{_cdata(post.reference)}</referencenumber>")
        lines.append(f"    <title>{_cdata(post.title)}</title>")
        lines.append(f"    <date>{_cdata(post.posted_at or '')}</date>")
        lines.append(f"    <url>{_cdata(post.url)}</url>")
        lines.append(f"    <company>{_cdata(post.company_name)}</company>")
        if post.location:
            lines.append(f"    <location>{_cdata(post.location)}</location>")
        if post.team:
            lines.append(f"    <category>{_cdata(post.team)}</category>")
        if post.employment_type:
            lines.append(f"    <jobtype>{_cdata(post.employment_type)}</jobtype>")
        # Absent unless the owner stated it. See the module docstring.
        if post.salary:
            lines.append(f"    <salary>{_cdata(post.salary)}</salary>")
        if post.remote:
            lines.append("    <remotetype>Fully remote</remotetype>")
        lines.append(f"    <description>{_cdata(post.description)}</description>")
        lines.append("  </job>")
    lines.append("</source>")
    return "\n".join(lines)


def build_json(posts: list[JobPost], *, company_name: str, company_slug: str) -> dict:
    return {
        "publisher": company_name,
        "publisher_url": careers_url(company_slug),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "job_count": len(posts),
        "jobs": [
            {
                "reference": p.reference,
                "title": p.title,
                "url": p.url,
                "company": p.company_name,
                "posted_at": p.posted_at,
                "location": p.location,
                "remote": p.remote,
                "employment_type": p.employment_type,
                "team": p.team,
                # Present as null rather than omitted, so a consumer can tell "no salary
                # stated" from "this feed does not carry salaries".
                "salary": p.salary,
                "description": p.description,
            }
            for p in posts
        ],
    }


# ── The adapter ──────────────────────────────────────────────────────────────

class JobFeedAdapter(JobBoardAdapter):
    """The always-on channel: a role that is published is in the feed, by definition.

    There is nothing to call and nothing to configure, so `publish` records that the role
    is LISTED - not live. Whether anyone crawled it is a fact about the crawler, and this
    adapter refuses to guess at it.
    """

    key = "feed"
    label = "Job feed (Indeed, Google Jobs, aggregators)"
    delivery = "pull"

    def is_configured(self, company_id: str) -> bool:
        # A feed needs no credentials. It does need the workspace to have a public slug,
        # which the service checks before it builds a JobPost at all.
        return True

    def publish(self, company_id: str, post: JobPost) -> DistributionResult:
        url = feed_url(post.company_slug)
        return DistributionResult(
            channel=self.key,
            state="listed",
            url=url,
            external_id=post.reference,
            detail=("In the public feed. Aggregators pick it up on their own schedule - "
                    "submit the feed URL to each board once, and every future role is "
                    "carried automatically."),
        )

    def withdraw(self, company_id: str, post: JobPost) -> DistributionResult:
        return DistributionResult(
            channel=self.key,
            state="withdrawn",
            url=feed_url(post.company_slug),
            external_id=post.reference,
            detail=("Removed from the feed. Boards drop it on their next crawl, so it can "
                    "stay visible on their site for a while after it disappears here."),
        )
