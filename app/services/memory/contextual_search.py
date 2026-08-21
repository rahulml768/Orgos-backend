"""
Contextual web search - keeps agents grounded in THEIR company's reality.

Pipeline (all cheap, no per-result LLM calls):
  1. Build the company profile (industry + audience + markets + competitors + goals).
  2. Enrich the query with that profile so it isn't generic.
  3. Decide recency (query hints + the profile's freshness window).
  4. Search via Tavily (advanced depth, Tavily's own relevance score filters junk).
  5. Hard-drop anything about must_exclude topics.
  6. Rule-based alignment score (keyword match vs profile) → re-rank.

Nothing about any company is hardcoded - the whole profile is loaded from the DB.
"""

from app.core.tavily_client import web_search as tavily_search, format_results as fmt_results
from app.repositories.search_config_repository import SearchConfigRepository
from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_RECENCY_NOW = ("today", "now", "this week", "breaking", "just announced")
_RECENCY_SOON = ("latest", "recent", "current", "news", "this month", "2026", "2025", "trending")

# Profile is read on EVERY search; an agent run can do 10+ searches. The profile
# rarely changes, so cache it briefly to avoid hammering the DB each query.
import time as _time
_PROFILE_TTL = 120  # seconds
_profile_cache: dict[str, tuple[float, dict]] = {}


def invalidate_profile(company_id: str) -> None:
    _profile_cache.pop(company_id, None)


def _age_to_range(days: int) -> str | None:
    if not days:
        return None
    if days <= 7:
        return "week"
    if days <= 31:
        return "month"
    if days <= 366:
        return "year"
    return None


class ContextualSearch:

    def __init__(self):
        self._cfg = SearchConfigRepository()
        self._agents = AgentRepository()

    # ── Profile ───────────────────────────────────────────────────────────────

    def profile(self, company_id: str) -> dict:
        cached = _profile_cache.get(company_id)
        if cached and (_time.time() - cached[0]) < _PROFILE_TTL:
            return cached[1]
        company = self._agents.get_company(company_id) or {}
        cfg = self._cfg.get(company_id) or {}
        # Goals auto-fill from active OKRs if not explicitly configured - so the
        # profile stays current with strategy without manual data entry.
        goals = cfg.get("goals") or self._goals_from_okrs(company_id)
        prof = {
            "name": company.get("name", ""),
            "industry": (company.get("industry") or "").strip(),
            "target_audience": cfg.get("target_audience") or [],
            "target_markets": cfg.get("target_markets") or [],
            "competitors": cfg.get("competitors") or [],
            "goals": goals,
            "must_include": cfg.get("must_include_topics") or [],
            "must_exclude": cfg.get("must_exclude_topics") or [],
            "max_age_days": cfg.get("max_age_days") or 30,
            "trusted_sources": cfg.get("trusted_sources") or [],
            "rss_feeds": cfg.get("rss_feeds") or [],
        }
        _profile_cache[company_id] = (_time.time(), prof)
        return prof

    @staticmethod
    def _goals_from_okrs(company_id: str) -> list:
        try:
            from app.repositories.okr_repository import OkrRepository
            okrs = OkrRepository().get_okrs(company_id, "active")
            return [o.get("title") for o in okrs if o.get("title")][:5]
        except Exception:
            return []

    # ── Query enrichment ──────────────────────────────────────────────────────

    def enrich(self, query: str, prof: dict) -> tuple[str, str | None]:
        q = query
        low = query.lower()
        terms: list[str] = []

        def add(term: str):
            term = (term or "").strip()
            if not term:
                return
            seen = (low + " " + " ".join(terms)).lower()
            if term.lower() not in seen:
                terms.append(term)

        add(prof["industry"])
        # one explicit user-pinned topic for extra scope
        for t in prof["must_include"][:1]:
            add(t)
        if terms:
            q = f"{q} {' '.join(terms)}"

        # Recency applies ONLY when the query itself is time-sensitive.
        #
        # It used to fall back to the profile's freshness window, so EVERY search -
        # including a plain lookup like "what does <competitor> do" - became a NEWS
        # search restricted to the last month. A company's own site isn't news from
        # the last month, so every result was dropped and the agent was handed an
        # unrelated company's data instead. A lookup must search the whole web.
        if any(w in low for w in _RECENCY_NOW):
            recency = "week"
        elif any(w in low for w in _RECENCY_SOON):
            recency = _age_to_range(prof["max_age_days"]) or "month"
        else:
            recency = None
        return q, recency

    # ── Alignment (rule-based, no LLM) ────────────────────────────────────────

    @staticmethod
    def alignment_score(text: str, prof: dict) -> int:
        t = (text or "").lower()
        score = 0
        if prof["industry"] and prof["industry"].lower() in t:
            score += 30
        if any(a.lower() in t for a in prof["target_audience"]):
            score += 20
        if any(m.lower() in t for m in prof["target_markets"]):
            score += 20
        if any(w in t for g in prof["goals"] for w in g.lower().split()):
            score += 15
        if any(c.lower() in t for c in prof["competitors"]):
            score += 15
        return min(score, 100)

    @staticmethod
    def _excluded(text: str, prof: dict) -> bool:
        t = (text or "").lower()
        return any(x.lower() in t for x in prof["must_exclude"])

    # ── Search ────────────────────────────────────────────────────────────────

    def search(
        self,
        company_id: str,
        query: str,
        max_results: int = 4,
        *,
        include_domains: list[str] | None = None,
        factual: bool = False,
        recency: str | None = None,
    ) -> dict:
        """factual=True → a precise lookup of a named thing (a competitor, a price, a
        fact). The query is sent AS WRITTEN: no profile terms appended (they only add
        noise around a proper noun), no time window, no trusted-source whitelist, and
        no company-alignment re-rank - a competitor's own site scores 0 on alignment
        yet is exactly the page we want. Default (False) is the contextual mode used
        for market/trend research.

        `recency` (a Tavily time_range like 'week' or 'month') forces a time window on
        top of either mode. Watching a named company needs both halves at once - the
        clean proper-noun query of factual mode AND a window - because without the
        window the top result for a company name is its encyclopedia entry, and a
        funding round from three years ago is not news that anything moved."""
        prof = self.profile(company_id)
        if factual:
            enriched, auto_recency = query, None
        else:
            enriched, auto_recency = self.enrich(query, prof)
        recency = recency or auto_recency

        trusted = prof.get("trusted_sources") or []
        if include_domains is not None:
            domains = include_domains or None
        elif factual:
            domains = None
        else:
            domains = trusted or None

        raw = tavily_search(
            enriched, max_results=max_results + 4,
            depth="advanced",
            topic="news" if recency else "general",
            time_range=recency,
            min_score=0.2 if factual else 0.4,
            include_domains=domains,
        )

        scored = []
        dropped_excluded = 0
        for r in raw:
            blob = f"{r.get('title','')} {r.get('content','')}"
            if self._excluded(blob, prof):
                dropped_excluded += 1
                continue
            align = self.alignment_score(blob, prof)
            tav = float(r.get("score") or 0)
            r["alignment"] = align
            # combined: Tavily relevance (semantic) + company alignment (rules).
            # A factual lookup ranks on relevance alone - see the docstring.
            r["_rank"] = tav if factual else tav * 0.6 + (align / 100.0) * 0.4
            scored.append(r)

        scored.sort(key=lambda x: x["_rank"], reverse=True)
        top = scored[:max_results]
        log.info(f"ContextualSearch '{enriched[:50]}' → {len(top)} kept, "
                 f"{dropped_excluded} excluded, recency={recency}")
        return {
            "results": fmt_results(top),
            # The same results as structured rows, not just the formatted blob. A caller
            # that needs to attribute a specific claim to a specific page (the research
            # engine building citable evidence) cannot recover title/url reliably by
            # re-parsing prose, and ends up citing an internal evidence id instead.
            "items": top,
            "query_used": enriched,
            "recency": recency or "none",
            "kept": len(top),
            "dropped_excluded": dropped_excluded,
        }
