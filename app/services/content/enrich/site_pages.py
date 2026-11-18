"""A site's own pages an article can link to: the pages its homepage links to (what it offers) and
the sitemap's pages closest to the topic (what it has written). Read once per site and kept for six
hours; every request goes through the reader that refuses private addresses."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from app.core.logger import get_logger
from app.services.content.enrich.markdown_links import host, key

log = get_logger(__name__)

#: Pages offered to the linker: the homepage's own links, then the sitemap's closest to the topic.
NAV_PAGES = 16
TOPIC_PAGES = 14
#: Sitemap addresses read per site, and child sitemaps followed from a sitemap index.
_SITEMAP_URLS = 2000
_CHILDREN = 4
_MAX_BYTES = 3_000_000
_KEEP_SECONDS = 6 * 3600
#: Not pages an article sends a reader to: files, account screens, legal pages and archive lists.
_NOT_A_PAGE = re.compile(
    r"\.(?:pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp4|xml|json|txt|rss|atom|csv)$"
    r"|/(?:log-?in|sign-?in|sign-?up|register|cart|checkout|account|my-account|privacy[\w-]*|terms[\w-]*"
    r"|cookies?[\w-]*|legal|tags?|categor(?:y|ies)|author|page/\d+|feed)(?:/|$)", re.IGNORECASE)

_cache: dict[str, tuple[float, list]] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class SitePage:
    url: str
    title: str
    nav: bool = False      # linked from the homepage


def label(url: str) -> str:
    """The words of an address: /blog/client-onboarding-checklist is "client onboarding checklist"."""
    segments = [s for s in urlsplit(url).path.split("/") if s]
    return re.sub(r"[-_]+", " ", segments[-1]).strip() if segments else ""


def _fetch(url: str) -> str:
    import httpx

    from app.services.analytics.site_reader import get_public
    try:
        r = get_public(url, _MAX_BYTES, timeout=httpx.Timeout(8.0, connect=3.0))
    except Exception as e:
        log.debug(f"site page not read ({url}): {type(e).__name__}")
        return ""
    return r.text if r.status_code == 200 else ""


def _sitemap_urls(root: str) -> list[str]:
    """Every page address the sitemap lists, following an index into its first few sitemaps."""
    from app.services.seo.seo_audit_service import _LOC, _SITEMAP_BLOCK
    declared = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", _fetch(urljoin(root, "/robots.txt")))
    for candidate in dict.fromkeys(declared + [urljoin(root, "/sitemap.xml")]):
        body = _fetch(candidate)
        if "<loc" not in body.lower():
            continue
        locs = [urljoin(candidate, u) for u in _LOC.findall(body)]
        if _SITEMAP_BLOCK.search(body):
            children, locs = locs[:_CHILDREN], []
            for child in children:
                locs += [urljoin(child, u) for u in _LOC.findall(_fetch(child))]
        return locs[:_SITEMAP_URLS]
    return []


def _read(website: str) -> list[SitePage]:
    from app.services.analytics.site_reader import read_site
    parts = urlsplit(website if "://" in website else "https://" + website)
    root = f"{parts.scheme}://{parts.netloc}/"
    home = read_site(root)
    own = host(home.get("url") or root)
    pages: dict[str, SitePage] = {}

    def add(url: str, title: str, nav: bool = False) -> None:
        url = url.split("#", 1)[0]
        k = key(url)
        if (not url.startswith(("http://", "https://")) or host(url) != own or k in pages
                or not urlsplit(url).path.strip("/") or _NOT_A_PAGE.search(urlsplit(url).path)):
            return
        pages[k] = SitePage(url, " ".join(str(title or "").split())[:90] or label(url), nav)

    if home.get("success"):
        for link in home.get("links") or []:
            if isinstance(link, dict):
                add(urljoin(home.get("url") or root, str(link.get("url") or "")), link.get("text") or "", nav=True)
    for url in _sitemap_urls(root):
        add(url, label(url))
    return list(pages.values())


def linkable_pages(website: str, topic: str = "") -> list[SitePage]:
    """The homepage's own pages, then the sitemap's pages that share the topic's words.
    [] when the site cannot be read."""
    if not str(website or "").strip():
        return []
    from app.services.content.keyword_research import content_words
    site = host(website)
    with _lock:
        hit = _cache.get(site)
    if hit and time.time() - hit[0] < _KEEP_SECONDS:
        pages = hit[1]
    else:
        try:
            pages = _read(website)
        except Exception as e:
            log.info(f"site pages not read for {site}: {type(e).__name__}")
            pages = []
        if pages:   # a site that did not answer is asked again next time
            with _lock:
                _cache[site] = (time.time(), pages)
    want = {w for w in content_words(topic) if len(w) > 2}
    nav = [p for p in pages if p.nav][:NAV_PAGES]
    scored = sorted(((len(want & set(content_words(f"{p.title} {label(p.url)}"))), i, p)
                     for i, p in enumerate(pages) if not p.nav), key=lambda x: (-x[0], x[1]))
    return nav + [p for score, _, p in scored if score][:TOPIC_PAGES]
