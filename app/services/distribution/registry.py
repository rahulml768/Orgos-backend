"""Which channels exist, and which ones a workspace can actually use.

Adding LinkedIn later is: write the adapter, add one line here. Nothing in the hiring
workflow changes, because nothing in the hiring workflow knows what a channel is - it
asks this registry and loops.

Order matters only for display. `feed` is first because it is the one that works with no
setup at all, and a settings screen that leads with an unconfigured integration teaches
people the feature is not ready.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.distribution.base import JobBoardAdapter
from app.services.distribution.feed import JobFeedAdapter
from app.services.distribution.linkedin import LinkedInPageAdapter

log = get_logger(__name__)

_ADAPTERS: list[JobBoardAdapter] = [
    JobFeedAdapter(),
    # The company's own page, as a post linking to the careers site. NOT LinkedIn Jobs -
    # that is Talent Solutions, a partner agreement no integration platform can hand over.
    LinkedInPageAdapter(),
    # Direct job-board APIs land here. Each needs credentials on the workspace and an
    # `is_configured` that answers honestly before publish time:
    #   IndeedApiAdapter(),  - sponsored posting API, publisher account
]


def all_adapters() -> list[JobBoardAdapter]:
    return list(_ADAPTERS)


def get_adapter(key: str) -> JobBoardAdapter | None:
    return next((a for a in _ADAPTERS if a.key == key), None)


def enabled_for(company_id: str) -> list[JobBoardAdapter]:
    """Channels this workspace can publish to right now.

    An adapter that is not configured is skipped rather than attempted. A push channel
    that fails at publish time leaves a role looking distributed when it went nowhere,
    and nobody re-reads a success message.
    """
    out = []
    for adapter in _ADAPTERS:
        try:
            if adapter.is_configured(company_id):
                out.append(adapter)
        except Exception as e:
            log.warning(f"channel '{adapter.key}' could not report its configuration: {e}")
    return out
