"""
News Service - reliable daily news from trusted RSS feeds.

For each company: pull articles from its configured RSS feeds, score relevance
against its profile (reuses the same rule-based alignment as contextual search -
no LLM-per-article), and store the relevant, dated ones in news_feed. Agents then
read curated, trusted news from the DB instead of doing flaky live searches.

RSS/Atom is parsed with feedparser, which robustly handles every feed flavour,
namespace quirk and date format.
"""

import re
import html
import httpx
import feedparser
from datetime import datetime, timezone
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from app.repositories.news_repository import NewsRepository
from app.repositories.search_config_repository import SearchConfigRepository
from app.repositories.company_repository import CompanyRepository
from app.services.memory.contextual_search import ContextualSearch
from app.core.logger import get_logger

log = get_logger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
RELEVANCE_FLOOR = 30      # keep only articles that clear this alignment score
MAX_ENTRIES_PER_FEED = 40  # cap so a huge feed can't flood the table
TITLE_DEDUPE_THRESHOLD = 88  # rapidfuzz score above which two titles are "the same story"
ENRICH_TOP_N = 8           # full-text extract only the top-relevant articles (bounded cost)
FULLTEXT_CHARS = 1500      # store this much clean article body


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.6, min=0.6, max=4),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    reraise=True,
)
def _http_get(url: str) -> httpx.Response:
    from app.core.http_client import get_client
    r = get_client().get(url, timeout=15, headers={"User-Agent": "Zavorik-NewsBot/1.0"})
    if r.status_code >= 500:
        raise httpx.HTTPStatusError("feed 5xx", request=r.request, response=r)
    return r


def _clean(text: str) -> str:
    return html.unescape(_TAG_RE.sub("", text or "")).strip()


def _entry_date(entry) -> datetime | None:
    for attr in ("published_parsed", "updated_parsed"):
        t = getattr(entry, attr, None)
        if t:
            try:
                return datetime(*t[:6], tzinfo=timezone.utc)
            except Exception:
                continue
    return None


class NewsService:

    def __init__(self):
        self._news = NewsRepository()
        self._cfg = SearchConfigRepository()
        self._companies = CompanyRepository()
        self._search = ContextualSearch()

    # ── RSS parsing ───────────────────────────────────────────────────────────

    def _fetch_feed(self, url: str) -> list[dict]:
        # Fetch with retry, then let feedparser handle parsing across RSS/Atom.
        try:
            res = _http_get(url)
            if res.status_code >= 400:
                log.warning(f"RSS {url} -> {res.status_code}")
                return []
            parsed = feedparser.parse(res.content)
        except Exception as e:
            log.warning(f"RSS fetch/parse failed (after retries) {url}: {str(e)[:80]}")
            return []

        items: list[dict] = []
        for e in parsed.entries[:MAX_ENTRIES_PER_FEED]:
            items.append({
                "title": _clean(e.get("title", "")),
                "summary": _clean(e.get("summary", "") or e.get("description", ""))[:600],
                "url": (e.get("link", "") or "").strip(),
                "published_at": _entry_date(e),
            })
        return [i for i in items if i.get("url")]

    # ── Per-company fetch ─────────────────────────────────────────────────────

    def fetch_for_company(self, company_id: str) -> dict:
        cfg = self._cfg.get(company_id) or {}
        feeds = cfg.get("rss_feeds") or []
        if not feeds:
            return {"feeds": 0, "fetched": 0, "saved": 0}

        prof = self._search.profile(company_id)
        collected: list[dict] = []
        for feed in feeds:
            for art in self._fetch_feed(feed):
                blob = f"{art['title']} {art['summary']}"
                if self._search._excluded(blob, prof):
                    continue
                score = self._search.alignment_score(blob, prof)
                # industry always counts as a base relevance signal for trusted feeds
                if prof["industry"] and score < RELEVANCE_FLOOR:
                    score = max(score, RELEVANCE_FLOOR)
                pub = art.get("published_at")
                score += self._recency_boost(pub)   # fresher = more relevant
                if score < RELEVANCE_FLOOR:
                    continue
                art["published_at"] = pub.isoformat() if isinstance(pub, datetime) else None
                art["relevance_score"] = min(score, 100)
                art["source_name"] = self._domain(feed)
                art["source_url"] = feed
                art["source_type"] = "rss"
                collected.append(art)

        collected = self._dedupe(collected)
        # Enrich the top-relevant articles with clean full-text so agents analyse
        # real content, not a 1-line RSS blurb. Bounded to ENRICH_TOP_N (cost control).
        for art in collected[:ENRICH_TOP_N]:
            full = self._extract_fulltext(art["url"])
            if full:
                art["summary"] = full[:FULLTEXT_CHARS]
        saved = self._news.upsert_many(company_id, collected)
        log.info(f"News fetch company={company_id}: feeds={len(feeds)} kept={len(collected)} saved={saved}")
        return {"feeds": len(feeds), "fetched": len(collected), "saved": saved}

    @staticmethod
    def _dedupe(items: list[dict]) -> list[dict]:
        """Drop near-duplicate stories (same headline from different sources/URLs),
        keeping the higher-scored one. Uses rapidfuzz token-sort ratio."""
        from rapidfuzz import fuzz, utils
        items = sorted(items, key=lambda x: x.get("relevance_score", 0), reverse=True)
        kept: list[dict] = []
        for it in items:
            title = it.get("title", "")
            # default_process lowercases + strips punctuation/whitespace before comparing
            if any(fuzz.token_sort_ratio(title, k.get("title", ""),
                                         processor=utils.default_process) >= TITLE_DEDUPE_THRESHOLD
                   for k in kept):
                continue
            kept.append(it)
        return kept

    def fetch_all_companies(self) -> int:
        total = 0
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"news scheduler: list companies failed: {e}")
            return 0
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                total += self.fetch_for_company(cid).get("saved", 0)
            except Exception as e:
                log.warning(f"news fetch failed for {cid}: {str(e)[:80]}")
        return total

    @staticmethod
    def _recency_boost(pub) -> int:
        """Fresher news is more actionable: +15 < 2d, +8 < 7d, else 0."""
        if not isinstance(pub, datetime):
            return 0
        try:
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - pub).days
        except Exception:
            return 0
        if age <= 2:
            return 15
        if age <= 7:
            return 8
        return 0

    @staticmethod
    def _extract_fulltext(url: str) -> str | None:
        """Pull clean main article text from a URL (no nav/ads/comments)."""
        try:
            import trafilatura
            res = _http_get(url)
            if res.status_code >= 400:
                return None
            text = trafilatura.extract(res.text, include_comments=False,
                                       include_tables=False, favor_precision=True)
            return (text or "").strip() or None
        except Exception as e:
            log.warning(f"fulltext extract failed {url}: {str(e)[:60]}")
            return None

    @staticmethod
    def _domain(url: str) -> str:
        m = re.search(r"https?://([^/]+)", url or "")
        return (m.group(1) if m else url or "").replace("www.", "")
