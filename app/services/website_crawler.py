"""
Website Crawler - on-demand deep read of a single site (the company's own or a
competitor's). Fetches the homepage, discovers same-domain links, prioritises the
high-signal pages (about / pricing / product / features), and extracts clean text
with trafilatura.

Lean by design: httpx + trafilatura, no headless browser. Most marketing sites
are server-rendered (they want to be crawlable), so this handles ~80% of cases.
If a page comes back empty (JS-rendered SPA), `thin` is flagged so a Playwright
fallback can be added later - without changing callers.
"""

import re
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

KEY_PATHS = ["about", "pricing", "product", "features", "solutions",
             "services", "platform", "company", "customers", "use-cases"]
MAX_PAGES = 5
PAGE_CHARS = 3000
COMBINED_CHARS = 9000


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.6, min=0.6, max=4),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    reraise=True,
)
def _get(url: str) -> httpx.Response:
    r = get_client().get(url, timeout=15,
                         headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-Crawler/1.0)"})
    if r.status_code >= 500:
        raise httpx.HTTPStatusError("site 5xx", request=r.request, response=r)
    return r


class WebsiteCrawler:

    def crawl(self, url: str) -> dict:
        url = self._normalize(url)
        if not url:
            return {"url": url, "pages": [], "combined_text": "", "thin": True, "error": "invalid url"}

        home = self._fetch(url)
        if not home:
            return {"url": url, "pages": [], "combined_text": "", "thin": True,
                    "error": "could not fetch site"}

        pages: list[dict] = []
        home_text = self._extract(home)
        if home_text:
            pages.append({"url": url, "text": home_text[:PAGE_CHARS]})

        for link in self._prioritized_links(home, url):
            if len(pages) >= MAX_PAGES:
                break
            if link.rstrip("/") == url.rstrip("/"):
                continue
            html = self._fetch(link)
            if not html:
                continue
            text = self._extract(html)
            if text and len(text) > 200:
                pages.append({"url": link, "text": text[:PAGE_CHARS]})

        combined = "\n\n".join(f"## {p['url']}\n{p['text']}" for p in pages)[:COMBINED_CHARS]
        thin = len(combined) < 400  # likely JS-rendered → Playwright fallback territory
        log.info(f"Crawled {url}: {len(pages)} pages, {len(combined)} chars, thin={thin}")
        return {"url": url, "pages": [p["url"] for p in pages],
                "combined_text": combined, "thin": thin}

    # ── internals ─────────────────────────────────────────────────────────────

    @staticmethod
    def _normalize(url: str) -> str:
        url = (url or "").strip()
        if not url:
            return ""
        if not re.match(r"^https?://", url):
            url = "https://" + url
        return url

    def _fetch(self, url: str) -> str | None:
        try:
            res = _get(url)
            if res.status_code >= 400:
                return None
            return res.text
        except Exception as e:
            log.warning(f"crawl fetch failed {url}: {str(e)[:60]}")
            return None

    @staticmethod
    def _extract(html: str) -> str:
        try:
            return (trafilatura.extract(html, include_comments=False,
                                        include_tables=False, favor_precision=True) or "").strip()
        except Exception:
            return ""

    def _prioritized_links(self, html: str, base_url: str) -> list[str]:
        try:
            import lxml.html
            doc = lxml.html.fromstring(html)
            hrefs = doc.xpath("//a/@href")
        except Exception:
            return []
        base_domain = urlparse(base_url).netloc
        seen, links = set(), []
        for h in hrefs:
            full = urljoin(base_url, h).split("#")[0].split("?")[0]
            if urlparse(full).netloc != base_domain:
                continue
            if full in seen:
                continue
            seen.add(full)
            links.append(full)
        # rank by how many key-path keywords appear, then shorter paths first
        def score(u: str) -> tuple:
            path = urlparse(u).path.lower()
            kw = sum(1 for k in KEY_PATHS if k in path)
            return (-kw, len(path))
        return sorted(links, key=score)
