"""Getting a published role in front of people who are not already on our careers page.

    base.py       the contract every board speaks, pull or push
    feed.py       the always-on channel: a public feed aggregators crawl
    registry.py   which channels exist, and which this workspace can use
    service.py    what the hiring workflow calls: distribute / withdraw / status

The hiring workflow knows only `DistributionService`. A new board - LinkedIn, Indeed's
API, a niche job site - is one adapter and one registry line; publishing a role does not
change, and neither does the board UI.
"""

from app.services.distribution.base import DistributionResult, JobBoardAdapter, JobPost
from app.services.distribution.service import DistributionService

__all__ = ["DistributionService", "JobBoardAdapter", "JobPost", "DistributionResult"]
