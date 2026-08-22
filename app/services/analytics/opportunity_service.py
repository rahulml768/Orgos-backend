"""
Opportunity signals - gather the REAL things that have moved lately, so Alex can spot a
genuine opportunity or an emerging risk instead of inventing one.

This service does NOT decide what's an opportunity - that's Alex's judgement, with full
context (goals, decisions, memory). It only collects the raw, real signals from whatever
sources this company actually has:

  - News   : competitor / industry items already gathered by the news heartbeat.
  - Changes: observations Alex has been tracking over time (a price moved, a metric
             shifted) - the temporal memory, which is exactly a record of what changed.
  - Site   : our own site's live PageSpeed (real, free, no auth) - a slow site is a
             concrete, fixable opportunity.

Deliberately no hardcoded checklist of "check competitor blog, check keyword volume": it
returns whatever real signals exist, and Alex reasons over them. When a signal looks
promising, Alex can dig deeper with its own research tools. Nothing here is fabricated;
an empty signal set is an honest, common result.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)


class OpportunityService:

    def __init__(self):
        from app.repositories.news_repository import NewsRepository
        from app.repositories.temporal_repository import TemporalRepository
        from app.repositories.company_repository import CompanyRepository
        self._news = NewsRepository()
        self._temporal = TemporalRepository()
        self._companies = CompanyRepository()

    def gather(self, company_id: str, *, include_site: bool = True,
               mark_watched_surfaced: bool = True) -> dict:
        signals: dict = {}

        # 1. External: fresh, relevant news (competitor moves, market shifts).
        try:
            news = self._news.get_fresh(company_id, days=7, limit=8)
            if news:
                signals["news"] = [
                    {"title": n.get("title"), "summary": (n.get("summary") or "")[:220],
                     "source": n.get("source_name"), "url": n.get("url")}
                    for n in news
                ]
        except Exception as e:
            log.debug(f"opportunity news gather skipped: {e}")

        # 2. Tracked changes: what has actually moved (temporal memory).
        try:
            changes = self._temporal.recent(company_id, limit=12)
            if changes:
                signals["tracked_changes"] = [
                    {"subject": c.get("subject"), "detail": (c.get("detail") or "")[:200],
                     "observed_at": c.get("observed_at")}
                    for c in changes
                ]
        except Exception as e:
            log.debug(f"opportunity changes gather skipped: {e}")

        # 3. Watched entities: run the sweep, then read what is new. This is the only
        #    signal source that is about the outside world on OUR terms - someone on a
        #    team said "tell me when this moves" - so it runs before we report, not on a
        #    separate schedule the founder would have to reason about.
        #
        #    mark_watched_surfaced=False when the caller still needs to PRINT them into a
        #    digest first. Burning them here while the consumer dropped the field was how
        #    fresh watch hits vanished and only the static PageSpeed line survived.
        try:
            from app.services.analytics.signal_watch_service import SignalWatchService
            from app.repositories.watch_repository import SignalRepository
            SignalWatchService().sweep(company_id)
            found = SignalRepository().unsurfaced(company_id, limit=15)
            if found:
                signals["watched_entities"] = [
                    {"id": s.get("id"), "entity": s.get("entity_name"),
                     "headline": s.get("headline"),
                     "detail": (s.get("detail") or "")[:220], "type": s.get("signal_type"),
                     "watch_for": s.get("watch_for"), "url": s.get("source_url")}
                    for s in found
                ]
                if mark_watched_surfaced:
                    SignalRepository().mark_surfaced(
                        [s["id"] for s in found if s.get("id")])
        except Exception as e:
            log.debug(f"opportunity watch sweep skipped: {e}")

        # 4. Our own site's live health - a slow site is a concrete opportunity.
        if include_site:
            site = self._site_health(company_id)
            if site:
                signals["site_health"] = site

        return signals

    def _site_health(self, company_id: str) -> dict | None:
        try:
            company = self._companies.get_by_id(company_id) or {}
            url = (company.get("website") or "").strip()
            if not url:
                return None
            from app.services.seo.pagespeed_service import PageSpeedService
            psi = PageSpeedService().analyze(url, strategy="mobile")
            if "error" in psi:
                return None
            return {
                "url": url,
                "performance_score": psi.get("performance_score"),
                "lcp": psi.get("lcp"), "cls": psi.get("cls"), "tbt": psi.get("tbt"),
                "top_opportunities": [
                    {"issue": o.get("issue"), "savings_ms": o.get("savings_ms")}
                    for o in (psi.get("top_opportunities") or [])[:4]
                ],
            }
        except Exception as e:
            log.debug(f"opportunity site health skipped: {e}")
            return None
