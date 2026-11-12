"""
Website Crawler - on-demand deep read of a single site (the company's own or a
competitor's). Fetches the homepage, discovers same-domain links, prioritises the
high-signal pages (about / pricing / product / features), and extracts clean text
with trafilatura.

Cheap read first: httpx + trafilatura, no browser. Most marketing sites are
server-rendered (they want to be crawlable), and for the rest the copy is usually still
in the response - shipped as hydration data inside script tags rather than as markup, so
`hydration.py` reads it out without executing anything.

What is left after that is genuinely client-FETCHED content: a page that asks an API for
its text after loading. That used to be reported and abandoned, which was honest and
useless: measured on a live React site, onboarding produced 0 pages and 0 characters, so
the company's own knowledge sheet stayed empty and every team downstream had only what
was typed into the signup form. A browser is already installed here for other work, so
the page is fetched again the way a visitor gets it and the SAME pipeline reads it -
which is what makes this framework-blind: Next, Vite, CRA, or a server that simply
refuses our user agent all end up at one place.

The order is the point. Rendering is seconds and hundreds of MB against milliseconds, so
it is never the first move - only what happens when the cheap read comes back empty.
"""

import re
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from app.core.http_client import get_client
from app.core.page_render import render_page_html
from app.services.seo.hydration import _hydration_text
from app.core.logger import get_logger

log = get_logger(__name__)


def _nosnippet_text(html: str) -> str:
    """The copy a page's owner marked `data-nosnippet`, lowercased and on one line.

    A site marks a block that way when it is not a description of the site: agentra.live's
    homepage shows an EXAMPLE customer ("Invoicing software for tradespeople"), and the
    signup research filed tradespeople as Agentra's audience, so every plan, post and
    article after it was written for plumbers.
    """
    if not html or "data-nosnippet" not in html:
        return ""
    try:
        from lxml import html as lxml_html
        doc = lxml_html.fromstring(html)
        held = [el.text_content() for el in doc.xpath("//*[@data-nosnippet]")]
        return " ".join(" ".join(held).lower().split())
    except Exception as e:  # noqa: BLE001
        log.debug(f"nosnippet blocks kept, page did not parse: {e}")
        return ""


def _drop_held(text: str, held: str) -> str:
    """The lines of `text` that are not marked copy. Only lines of four words or more go: a
    word like "Approve" sits in the marked panels and in the page's own copy alike."""
    if not held:
        return text
    return "\n".join(line for line in text.splitlines()
                     if len(line.split()) < 4 or " ".join(line.lower().split()) not in held)

KEY_PATHS = ["about", "pricing", "product", "features", "solutions",
             "services", "platform", "company", "customers", "use-cases"]
MAX_PAGES = 5
PAGE_CHARS = 3000
COMBINED_CHARS = 9000

#: Rendered pages are seconds each, so a site that needs a browser gets a shorter crawl
#: than one that does not. Three pages of real copy beats five pages of nothing, and this
#: runs inside a signup thread a founder is waiting behind.
MAX_RENDERED_PAGES = 3


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.6, min=0.6, max=4),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    reraise=True,
)
def _get(url: str) -> httpx.Response:
    r = get_client().get(url, timeout=15,
                         headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-Crawler/1.0)"})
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

    #: Why the last HTTP fetch came back empty: "refused" (the site answered and said no),
    #: "unreachable" (nothing answered), or None.
    _last_failure: str | None = None

    def _needs_browser(self, html: str | None, text: str) -> bool:
        """Would a browser see more than we just did?

        Deliberately not a list of frameworks. Next, Vite, CRA, Astro, a hand-rolled
        bundle and a server that refuses our user agent all present the same way from
        here - we asked for a page and did not get its words - and a framework list would
        need extending for every new one while missing the plain 403 entirely. The
        question asked is the only one that matters: is there prose, and if not, is there
        an app that could have drawn some.
        """
        if not html:
            # A refusal is worth a browser; an unreachable host is not.
            return self._last_failure == "refused"
        if len((text or "").strip()) >= 200:
            return False                     # we already have real copy - do not pay
        return "<script" in html.lower()     # a shell with an app in it


    def crawl(self, url: str) -> dict:
        url = self._normalize(url)
        if not url:
            return {"url": url, "pages": [], "combined_text": "", "thin": True, "error": "invalid url"}

        home = self._fetch(url)
        home_text = self._extract(home) if home else ""

        # ONE DECISION, TAKEN ONCE, ON THE HOME PAGE. Either the cheap read works on this
        # site or it does not, and the answer is a property of the site rather than of
        # each page. Deciding here also fixes link discovery: an app's navigation lives in
        # the DOM, so a shell yields no links either and the crawl would stop at one empty
        # page even with the text problem solved.
        rendered = False
        if self._needs_browser(home, home_text):
            shot = render_page_html(url)
            if shot:
                rendered_text = self._extract(shot)
                if len(rendered_text or "") > len(home_text or ""):
                    log.info(f"{url}: HTTP read gave {len(home_text or '')} chars, "
                             f"browser gave {len(rendered_text)} - using the browser")
                    home, home_text, rendered = shot, rendered_text, True

        if not home:
            # CARRY THE SAME FLAGS AS EVERY OTHER RETURN. This one shipped only
            # `thin: True`, so a caller asking "why was there nothing?" was told the site
            # is sparse - and a founder whose domain does not resolve at all was sent a
            # message saying their site had very little text on it. Confidently wrong,
            # about the one thing they would have corrected in a second.
            refused = self._last_failure == "refused"
            return {"url": url, "pages": [], "combined_text": "", "thin": True,
                    "client_fetched": False, "unreadable": True,
                    "render_blocked": True,
                    "note": ("The site answered and refused us - some hosts block "
                             "anything that is not a person's browser."
                             if refused else
                             "Nothing answered at that address at all - the domain may be "
                             "wrong, parked, or down."),
                    "error": "site refused our reader" if refused
                             else "nothing answered at that address"}

        pages: list[dict] = []
        if home_text:
            pages.append({"url": url, "text": home_text[:PAGE_CHARS],
                          "has_scripts": "<script" in (home or "").lower()})

        page_cap = MAX_RENDERED_PAGES if rendered else MAX_PAGES
        for link in self._prioritized_links(home, url):
            if len(pages) >= page_cap:
                break
            if link.rstrip("/") == url.rstrip("/"):
                continue
            html = self._fetch(link)
            text = self._extract(html) if html else ""
            # A site that needed the browser for its home page needs it for the rest -
            # unless the host has stopped answering, in which case neither will work.
            if rendered and len(text or "") < 200 and self._last_failure != "unreachable":
                shot = render_page_html(link)
                if shot and len(self._extract(shot) or "") > len(text or ""):
                    html, text = shot, self._extract(shot)
            if not html:
                continue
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
        """The page over HTTP, or None. Why it was None is left in `_last_failure`.

        A refusal and a dead host both arrive here as None, and they deserve opposite
        answers: a 403 is often a site that serves browsers and blocks crawlers, so a
        browser is worth trying, while a host that never answered will not answer chromium
        either. Without the distinction, every unreachable domain paid for a browser launch
        - and a parked page then came back looking like a successful crawl.
        """
        try:
            res = _get(url)
            if res.status_code >= 400:
                self._last_failure = "refused"
                return None
            self._last_failure = None
            return res.text
        except Exception as e:
            self._last_failure = "unreachable"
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
        # Marked copy comes out of the text, not the page: cutting the blocks from the markup
        # moved trafilatura's choice of main content and took the site's own copy with them.
        held = _nosnippet_text(html)
        try:
            painted = (trafilatura.extract(html, include_comments=False,
                                           include_tables=False,
                                           favor_precision=True) or "").strip()
        except Exception:
            painted = ""
        painted = _drop_held(painted, held)
        # The same copy also sits in the hydration payload; counting it as seen keeps it out.
        hydrated = _hydration_text(html, f"{painted} {held}" if held else painted)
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
