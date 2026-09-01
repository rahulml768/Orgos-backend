"""
Website Crawler - on-demand deep read of a single site (the company's own or a
competitor's). Fetches the homepage, discovers same-domain links, prioritises the
high-signal pages (about / pricing / product / features), and extracts clean text
with trafilatura.

Lean by design: httpx + trafilatura, no headless browser. Most marketing sites are
server-rendered (they want to be crawlable), and for the rest the copy is usually still
in the response - shipped as hydration data inside script tags rather than as markup, so
`hydration.py` reads it out without executing anything.

What is left after that is genuinely client-FETCHED content: a page that asks an API for
its text after loading. Nothing short of a real browser can see that, so it is reported
rather than guessed at - see `render_blocked` below.
"""

import re
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from app.core.http_client import get_client
from app.services.seo.hydration import _hydration_text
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




def _looks_client_fetched(page: dict) -> bool:
    """Did this page ship a JavaScript app but no words for it to render?

    A page that is empty because nobody wrote anything and one that is empty because its
    text arrives over an API look identical in the response. The tell is the app itself:
    script bundles present, prose absent.
    """
    return len((page.get("text") or "").strip()) < 200 and bool(page.get("has_scripts"))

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
            pages.append({"url": url, "text": home_text[:PAGE_CHARS],
                          "has_scripts": "<script" in (home or "").lower()})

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
                pages.append({"url": link, "text": text[:PAGE_CHARS],
                              "has_scripts": "<script" in (html or "").lower()})

        combined = "\n\n".join(f"## {p['url']}\n{p['text']}" for p in pages)[:COMBINED_CHARS]
        thin = len(combined) < 400
        # THIN AND EMPTY ARE NOT THE SAME THING, and the caller has to be able to tell.
        #
        # `thin` used to mean both "this site says very little" and "this site says
        # plenty, but only after JavaScript runs" - two findings with opposite responses.
        # A caller reading the first writes off a real company as having no content.
        #
        # Now that hydration payloads are read, anything STILL empty had its copy fetched
        # by the page itself after loading - which no amount of parsing recovers and only
        # a real browser would see. That deserves its own name rather than being rounded
        # down to "thin", because the honest report is "we could not read it", not "there
        # is nothing there".
        # THREE DIFFERENT ANSWERS, and they were all being called "thin".
        #
        #   read           we got the copy.
        #   client_fetched a JavaScript app came back with no words in it. The text is
        #                  fetched over an API after loading, so only a real browser
        #                  sees it - parsing cannot.
        #   unreadable     essentially nothing came back at all. Measured on vercel.com:
        #                  3,012 characters for our crawler UA against 605,635 for a
        #                  browser - the site blocks us. Reporting that as "thin content"
        #                  told the founder a company with an enormous site had none.
        #
        # The distinction matters because the RESPONSES are opposite: thin is a finding
        # about their site, the other two are findings about our fetch. Saying "we could
        # not read it" is worth more than a confident wrong answer.
        client_fetched = bool(pages) and all(_looks_client_fetched(pg) for pg in pages)
        unreadable = not pages
        if client_fetched:
            note = ("A JavaScript app came back with no readable copy in it, so the text is"
                    " most likely fetched over an API after the page loads. Only a"
                    " JavaScript-rendering crawler would see it - do NOT report this as a"
                    " site with no content.")
        elif unreadable:
            note = ("Nothing readable came back at all. That is usually the site refusing"
                    " our crawler rather than an empty site - some hosts block unknown"
                    " user agents. Say we could not read it; never that it has no content.")
        else:
            note = None
        log.info(f"Crawled {url}: {len(pages)} pages, {len(combined)} chars, thin={thin} "
                 f"client_fetched={client_fetched} unreadable={unreadable}")
        return {"url": url, "pages": [pg["url"] for pg in pages],
                "combined_text": combined, "thin": thin,
                # Kept: two callers already read it, and it still means what it said.
                "render_blocked": client_fetched or unreadable,
                "client_fetched": client_fetched, "unreadable": unreadable,
                "note": note}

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
        """Everything a JS-rendering crawler would read: the markup, plus the copy that
        only exists inside the hydration payload.

        The second half is why a Next.js competitor used to come back with nothing to say.
        trafilatura reads MARKUP, and a streaming framework puts most of its prose in
        script tags - so the page was not empty, we were only looking at half of it.
        """
        try:
            painted = (trafilatura.extract(html, include_comments=False,
                                           include_tables=False,
                                           favor_precision=True) or "").strip()
        except Exception:
            painted = ""
        hydrated = _hydration_text(html, painted)
        if not hydrated:
            return painted
        return f"{painted}\n\n{hydrated}".strip() if painted else hydrated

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
