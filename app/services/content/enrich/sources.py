"""The pages the research read, as sources an article may cite: never the site the article is on,
the company's own, or a competitor's - a citation sends the reader there."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.logger import get_logger
from app.services.content.enrich.markdown_links import host, key

log = get_logger(__name__)


@dataclass(frozen=True)
class Source:
    url: str
    title: str
    snippet: str      # what the research read on it: a citation's paragraph must say some of it


def sources_from(results, *, exclude_hosts=()) -> list[Source]:
    """Search results ({title, url, content} each) as sources, one per address, without the
    excluded sites or their subdomains."""
    if not isinstance(results, list):
        return []
    skip = {h for h in (host(x) for x in exclude_hosts if x) if h}
    out: list[Source] = []
    seen: set[str] = set()
    for r in results:
        if not isinstance(r, dict):
            continue
        url = str(r.get("url") or r.get("link") or "").strip()
        site = host(url)
        if (not url.startswith(("http://", "https://")) or not site or key(url) in seen
                or any(site == s or site.endswith("." + s) for s in skip)):
            continue
        seen.add(key(url))
        title = " ".join(str(r.get("title") or site).split())[:140]
        # "Creative Production Workflow: Brief to Delivery | Storyflow": the site's name is in the address.
        bare = re.sub(r"\s+[|–—-]\s+[^|–—]{1,40}$", "", title)
        title = bare if len(bare) >= 12 else title
        out.append(Source(url, title.replace("[", "(").replace("]", ")"),
                          " ".join(str(r.get("content") or r.get("snippet") or "").split())[:900]))
    return out


def rival_hosts(company_id: str) -> list[str]:
    """The sites of the competitors the playbook found. An article of ours never cites one."""
    try:
        from app.repositories.marketing_foundation_repository import (
            MarketingFoundationRepository,
        )
        rows = MarketingFoundationRepository().list(company_id) or []
    except Exception as e:
        log.debug(f"competitor sites not read: {type(e).__name__}")
        return []
    found = {host(s.get("url") or "") for r in rows for s in (r.get("sources") or [])
             if isinstance(s, dict) and s.get("kind") == "competitor_discovery" and s.get("url")}
    return sorted(found - {""})
