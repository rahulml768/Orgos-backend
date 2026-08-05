"""The contract every job board speaks, whether it pulls from us or we push to it.

Distribution has two shapes and they are not interchangeable:

  * **Pull.** We publish a feed at a stable URL and an aggregator crawls it on its own
    schedule - Indeed, Google Jobs, most niche boards. Nothing is "sent"; a role becomes
    distributed by appearing in a document somebody else fetches later.
  * **Push.** We call an API, it returns an id, and the posting exists over there -
    LinkedIn, Indeed's partner API. This needs credentials and, usually, an approved
    partner account.

A single `publish()` that pretended both were the same would produce the lie this file
exists to avoid: reporting a role as LIVE on Indeed the moment somebody clicked publish,
when in truth it is sitting in a feed that Indeed may crawl tonight, tomorrow, or never
if the feed URL was never submitted. So `delivery` is part of the adapter's identity, and
the result vocabulary keeps `listed` (in our feed) apart from `live` (confirmed by them).

The hiring workflow talks only to this interface. Adding LinkedIn later means writing one
adapter and registering it - `publish_requisition` does not change, and neither does the
board.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone

#: Where a role has got to on one channel. Deliberately more than ok/failed, because the
#: interesting states are the ones in between.
#:   listed         - in a document a crawler can read. We do not know if it has.
#:   submitted      - handed to their API, awaiting their processing.
#:   live           - they confirmed it is published.
#:   withdrawn      - taken down at our request.
#:   failed         - the attempt was made and refused.
#:   not_configured - the channel exists but this workspace has not set it up.
STATES = ("listed", "submitted", "live", "withdrawn", "failed", "not_configured")


@dataclass(frozen=True)
class JobPost:
    """One role, in the only shape an adapter is allowed to see.

    Built from the same public view the careers page uses, so a field that is private on
    the website cannot become public by being handed to a job board - the two would
    otherwise drift the first time somebody adds a column.
    """

    slug: str
    title: str
    description: str
    url: str
    company_name: str
    company_slug: str
    posted_at: str | None = None
    location: str | None = None
    employment_type: str | None = None
    team: str | None = None
    # Salary is emitted ONLY when the owner stated it. Boards rank posts with pay higher,
    # which is exactly the pressure that gets a plausible band invented - so the field is
    # here, and nothing in this package ever fills it in.
    salary: str | None = None
    remote: bool = False

    @property
    def reference(self) -> str:
        """A stable id for this posting, so a re-crawl updates rather than duplicates."""
        return f"{self.company_slug}-{self.slug}"


@dataclass
class DistributionResult:
    channel: str
    state: str
    detail: str = ""
    external_id: str | None = None
    url: str | None = None
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def ok(self) -> bool:
        return self.state in ("listed", "submitted", "live", "withdrawn")

    def as_row(self, *, company_id: str, requisition_id: str) -> dict:
        return {
            "company_id": company_id,
            "requisition_id": requisition_id,
            "channel": self.channel,
            "state": self.state,
            "detail": self.detail[:600] or None,
            "external_id": self.external_id,
            "url": self.url,
            "last_synced_at": self.at,
        }


class JobBoardAdapter(ABC):
    """One destination. Two responsibilities: describe itself, and act on one role."""

    #: Stable identifier stored on every distribution row. Never rename one in place -
    #: the history would silently re-attribute itself to a channel that never ran.
    key: str = ""
    label: str = ""
    #: 'pull' (they fetch a feed) or 'push' (we call their API).
    delivery: str = "pull"

    @abstractmethod
    def is_configured(self, company_id: str) -> bool:
        """Can this workspace actually use the channel right now?

        A push adapter without credentials must answer False rather than failing at
        publish time - a role that silently went nowhere is the failure mode that costs
        a hire, and it is invisible unless it is checked up front.
        """

    @abstractmethod
    def publish(self, company_id: str, post: JobPost) -> DistributionResult:
        ...

    @abstractmethod
    def withdraw(self, company_id: str, post: JobPost) -> DistributionResult:
        ...

    def describe(self, company_id: str) -> dict:
        """What the settings screen shows about this channel."""
        return {
            "key": self.key,
            "label": self.label,
            "delivery": self.delivery,
            "configured": self.is_configured(company_id),
        }
