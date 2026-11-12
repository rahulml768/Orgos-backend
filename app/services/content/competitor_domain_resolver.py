"""
Resolve competitor-specific trusted domains dynamically - no hardcoded vendor maps.

Sources (merged):
  1. Company search profile trusted_sources that fuzzy-match the competitor name
  2. Domains discovered from a live web search for the competitor's official presence
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from app.core.tavily_client import web_search as tavily_search
from app.services.memory.contextual_search import ContextualSearch
from app.core.logger import get_logger

log = get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_BLOG_PATH_HINTS = ("blog", "news", "press", "pricing", "product", "resources", "learn")


@dataclass
class ResolvedDomains:
    competitor: str
    domains: list[str] = field(default_factory=list)
    primary: str | None = None
    sources: list[str] = field(default_factory=list)  # how each domain was resolved

    def as_dict(self) -> dict:
        return {
            "competitor": self.competitor,
            "primary": self.primary,
            "domains": self.domains,
            "sources": self.sources,
        }


def _tokens(name: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall((name or "").lower()) if len(t) > 2]


#: Where a product usually lives when its name is the domain. Tried only when search is refused.
_LIKELY_TLDS = ("ai", "com", "io", "co", "app")
#: What a page says about itself: its title and the descriptions it gives search and social.
_SELF_DESCRIBED = re.compile(
    r"<title[^>]*>(.*?)</title>"
    r"|<meta[^>]+(?:name|property)=[\"'](?:description|og:description|og:title)[\"'][^>]*content=[\"']([^\"']*)",
    re.I | re.S)
#: A domain nobody uses: parked, for sale or expired.
_PARKED = re.compile(r"(?i)for sale|buy this domain|domain (?:is|may be) for|expired|parked|"
                     r"coming soon|under construction")


def _stems(text: str) -> set[str]:
    return {t[:-1] if t.endswith("s") and len(t) > 3 else t for t in _tokens(text)}


def probe_own_site(name: str, about: str = "") -> str | None:
    """The competitor's own host, found by visiting <name>.<tld> - for when search is refused.

    With search down, "how are we different from Marblism and Sintra?" came back as "I cannot
    verify these companies exist", though both sites are one request away. A host counts when
    the visit lands on a domain carrying the name and the page is a live one, not parked or
    for sale. When several do, the one that describes itself in words closest to `about`
    (what WE do) wins - measured, lindy.com is an electronics maker and lindy.ai the AI
    employee product - and the earlier extension breaks a tie.
    """
    slug = "".join(_tokens(name))
    if len(slug) < 3:
        return None
    from app.core.http_client import get_client
    about_words = _stems(about)
    best, best_score = None, -1
    for tld in _LIKELY_TLDS:
        try:
            r = get_client().get(f"https://{slug}.{tld}", timeout=8, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; AgentraBot/1.0)"})
        except Exception:
            continue
        host = _normalize_host(str(r.url)) or ""
        if r.status_code != 200 or slug not in host.replace(".", "").replace("-", ""):
            continue
        described = " ".join(a or b for a, b in _SELF_DESCRIBED.findall(r.text[:300000]))
        if not described.strip() or _PARKED.search(described):
            continue
        score = len(about_words & _stems(described))
        if score > best_score:
            best, best_score = host, score
    return best


def _normalize_host(url: str) -> str | None:
    if not url or not url.startswith("http"):
        return None
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return host or None
    except Exception:
        return None


def _root_domain(host: str) -> str:
    """Best-effort registrable domain (handles blog.vendor.com → vendor.com)."""
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if parts[0] in ("blog", "www", "news", "learn", "developers", "help", "support"):
        return ".".join(parts[-2:])
    if len(parts) == 3:
        return ".".join(parts[-2:])
    return ".".join(parts[-2:])


def _domain_scores(competitor: str, results: list[dict]) -> dict[str, float]:
    tokens = _tokens(competitor)
    scores: dict[str, float] = {}
    for r in results:
        url = r.get("url") or ""
        host = _normalize_host(url)
        if not host:
            continue
        root = _root_domain(host)
        path = (urlparse(url).path or "").lower()
        score = scores.get(host, 0.0)
        score += float(r.get("score") or 0.5)
        if any(t in host for t in tokens):
            score += 4.0
        if any(t in root for t in tokens):
            score += 2.0
        if any(h in path for h in _BLOG_PATH_HINTS):
            score += 1.0
        scores[host] = score
        if host != root:
            scores[root] = scores.get(root, 0.0) + score * 0.5
    return scores


def _match_profile_domains(competitor: str, trusted: list[str]) -> list[str]:
    tokens = _tokens(competitor)
    if not tokens:
        return []
    matched = []
    for raw in trusted:
        d = raw.lower().strip().removeprefix("https://").removeprefix("http://").removeprefix("www.").split("/")[0]
        if any(t in d for t in tokens):
            matched.append(d)
    return matched


class CompetitorDomainResolver:
    def __init__(self, company_id: str, search: ContextualSearch | None = None):
        self.company_id = company_id
        self._search = search or ContextualSearch()

    def resolve(self, competitor: str) -> ResolvedDomains:
        name = (competitor or "").strip()
        if not name:
            return ResolvedDomains(competitor="")

        prof = self._search.profile(self.company_id)
        trusted = prof.get("trusted_sources") or []
        profile_hits = _match_profile_domains(name, trusted)

        discovered: list[str] = []
        discovery_note = "web_discovery"
        try:
            query = f'"{name}" official website pricing blog product'
            raw = tavily_search(
                query,
                max_results=8,
                depth="basic",
                min_score=0.35,
            )
            ranked = _domain_scores(name, [r for r in raw if r.get("url")])
            # A domain is the competitor's OWN only if their name is IN it. _domain_scores
            # gives that a bonus but never required it, so the winners were simply whichever
            # hosts the search returned most of: a run for Ahrefs resolved to
            # ['saleshive.com', 'capterra.com'] with ahrefs.com absent altogether, every
            # query got scoped site:saleshive.com, and a B2B sales blog was then handed to
            # the founder labelled an OFFICIAL Ahrefs source. Third-party pages are still
            # gathered - the unwhitelisted fallback pass does that - just never called
            # official. No match means no whitelist, which is the honest outcome.
            tokens = _tokens(name)
            discovered = [
                host for host, _ in sorted(ranked.items(), key=lambda x: x[1], reverse=True)
                if any(t in host for t in tokens)
            ][:8]
        except Exception as e:
            log.warning(f"competitor domain discovery failed for '{name}': {e}")
            discovery_note = "web_discovery_failed"
        if not discovered and not profile_hits:
            from app.core.tavily_client import unavailable_reason
            if unavailable_reason(within_s=3600):
                try:
                    from app.repositories.company_repository import CompanyRepository
                    ours = CompanyRepository().find_one(id=self.company_id) or {}
                    about = " ".join(str(ours.get(k) or "") for k in ("description", "knowledge"))[:3000]
                except Exception:
                    about = ""
                found = probe_own_site(name, about)
                if found:
                    discovered, discovery_note = [found], "own site visited, search refused"

        # Merge: profile matches first (user-curated), then discovered hosts
        seen: set[str] = set()
        merged: list[str] = []
        sources: list[str] = []

        for d in profile_hits:
            key = d.lower()
            if key not in seen:
                seen.add(key)
                merged.append(d)
                sources.append(f"{d} (company trusted_sources)")

        for d in discovered:
            key = d.lower()
            if key not in seen:
                seen.add(key)
                merged.append(d)
                sources.append(f"{d} ({discovery_note})")

        primary = merged[0] if merged else None
        log.info(f"Resolved domains for '{name}': {merged[:6]}")
        return ResolvedDomains(
            competitor=name,
            domains=merged[:10],
            primary=primary,
            sources=sources[:12],
        )
