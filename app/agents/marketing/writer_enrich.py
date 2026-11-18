"""Part of ContentWriter: what an article gets beyond its words (services/content/enrich) - links to
the pages of the site it is published on, citations of the research it read, the check against the
pages that rank for its topic, and a whole table."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor

from app.core.logger import get_logger

log = get_logger(__name__)

#: Seconds the finished article waits for the site's pages, read while it was being written.
_PAGES_WAIT = 30


class WriterEnrichMixin:
    """Part of ContentWriter: links, citations, ranking-page gaps and tables for an article."""

    def _article_site(self) -> str:
        """The site the article is published on: the client's for a client's article, else ours."""
        foreign = self._foreign_site_url() if hasattr(self, "_foreign_site_url") else ""
        return foreign or self._company_website()

    def _read_site_pages(self, topic: str) -> Future | None:
        """The site's pages, read in the background while the article is written."""
        from app.services.content.enrich import linkable_pages
        site = self._article_site()
        if not site:
            return None
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            return pool.submit(linkable_pages, site, topic)
        finally:
            pool.shutdown(wait=False)

    def _article_sources(self, results) -> list:
        """The research results an article may cite: not the site it is on, not ours, not a rival's."""
        from app.services.content.enrich import rival_hosts, sources_from
        exclude = [self._article_site(), self._company_website()]
        if not self._task_targets_foreign_site():
            exclude += rival_hosts(self.company_id)
        return sources_from(results, exclude_hosts=exclude)

    def _article_checks(self, serp: dict) -> tuple:
        """Checks the quality gate runs on each draft besides its own: whole tables, and what the
        ranking pages share that the draft leaves out (when they were read)."""
        from app.services.content.enrich import GapCheck, tables
        checks = [tables.faults]
        headings = (serp or {}).get("page_headings")
        if headings:
            checks.append(GapCheck(headings, ask=self._editorial_json))
        return tuple(checks)

    def _link_article(self, md: str, pages: Future | None, sources: list):
        """The finished article with its links (enrich.Linked)."""
        from app.services.content.enrich import link_article
        found = []
        if pages is not None:
            try:
                found = pages.result(timeout=_PAGES_WAIT)
            except Exception as e:
                log.info(f"site pages not ready for links: {type(e).__name__}")
        own_name = "" if self._task_targets_foreign_site() else self._company_name()
        return link_article(md, ask=self._editorial_json, pages=found, sources=sources,
                            own_host=self._article_site(), own_name=own_name)
