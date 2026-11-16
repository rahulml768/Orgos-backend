"""What a company's own site shows about how it is built and what it plugs into.

The product information document had nothing to say here, while the HTML plainly showed a web
app on its own subdomain, a separate API, Google sign-in and the framework it was built with. Each signal is read from the page, never guessed;
a site that shows nothing gets an empty list.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from app.core.logger import get_logger

log = get_logger(__name__)

#: Markup a framework or site builder leaves in every page it serves.
_BUILT_WITH = (
    ("Next.js", re.compile(r"/_next/static/|__next_f|__NEXT_DATA__")),
    ("Nuxt", re.compile(r"__NUXT__|/_nuxt/")),
    ("Gatsby", re.compile(r"___gatsby")),
    ("WordPress", re.compile(r"/wp-content/|/wp-includes/")),
    ("Shopify", re.compile(r"cdn\.shopify\.com")),
    ("Webflow", re.compile(r"webflow\.(?:js|com)")),
    ("Framer", re.compile(r"framerusercontent\.com")),
    ("Wix", re.compile(r"static\.wixstatic\.com")),
    ("Squarespace", re.compile(r"static1\.squarespace\.com")),
)
#: Scripts that say what the site measures or talks to visitors with.
_SCRIPTS = (
    ("Google Analytics / Tag Manager", re.compile(r"googletagmanager\.com|gtag\(")),
    ("Meta Pixel", re.compile(r"connect\.facebook\.net/[^\"']*fbevents|fbq\(")),
    ("PostHog", re.compile(r"posthog")),
    ("Hotjar", re.compile(r"hotjar")),
    ("Mixpanel", re.compile(r"mixpanel")),
    ("Segment", re.compile(r"cdn\.segment\.com")),
    ("Intercom chat", re.compile(r"widget\.intercom\.io|intercomSettings")),
    ("Crisp chat", re.compile(r"client\.crisp\.chat")),
)
_SIGN_IN = re.compile(r"(?i)(?:sign\s*in|log\s*in|continue|sign\s*up)\s+with\s+(google|github|microsoft|apple|linkedin)"
                      r"|accounts\.google\.com")
_HREF = re.compile(r"""href=["']([^"'#]+)["']""", re.I)
_STATIC = re.compile(r"(?i)\.(?:css|js|mjs|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|otf|mp4|webm|json|xml)$")
_ASSET_HOST = re.compile(r"(?i)asset|cdn|static|^img|image|media|^fonts?$")
_KINDS = {"app": "Web app", "api": "Separate API", "docs": "Documentation", "blog": "Blog",
          "help": "Help centre", "status": "Status page"}


def tech_signals(website: str) -> list[str]:
    """Plain lines about the site's build, its other subdomains, sign-in and named integrations."""
    if not website:
        return []
    url = website if "://" in website else f"https://{website}"
    try:
        from app.core.http_client import get_client
        r = get_client().get(url, timeout=12, follow_redirects=True,
                             headers={"User-Agent": "Mozilla/5.0 (compatible; AgentraBot/1.0)"})
        if r.status_code != 200:
            return []
        html = r.text[:600000]
    except Exception as e:  # noqa: BLE001
        log.debug(f"tech signals: {url} not read: {e}")
        return []
    out: list[str] = []
    built = [name for name, pat in _BUILT_WITH if pat.search(html)]
    if built:
        out.append("Built with " + ", ".join(built))
    root = (urlsplit(str(r.url)).hostname or "").lower().removeprefix("www.")
    subs: list[str] = []
    for href in _HREF.findall(html):
        link = urlsplit(urljoin(str(r.url), href))
        host = (link.hostname or "").lower()
        # A host reached for stylesheets, images or fonts is where files are kept, not a part of
        # the product, and listing it as one told the reader nothing.
        if _STATIC.search(link.path) or _ASSET_HOST.search(host.split(".")[0]):
            continue
        if host and host != root and host.endswith("." + root) and not host.startswith("www."):
            if host not in subs:
                subs.append(host)
    # Only a subdomain whose name says what it is: a campaign microsite linked from the home page
    # says nothing about how the product is built.
    out.extend([f"{_KINDS[h.split('.')[0]]} at {h}" for h in subs if h.split(".")[0] in _KINDS][:5])
    providers = sorted({(m.group(1) or "google").title() for m in _SIGN_IN.finditer(html)})
    if providers:
        out.append(" and ".join(providers) + " sign-in")
    seen = [name for name, pat in _SCRIPTS if pat.search(html)]
    if seen:
        out.append("Uses " + ", ".join(seen))
    try:
        from app.data.integration_catalog import CONNECTOR_CATALOG
        from app.services.seo.website_crawler import WebsiteCrawler
        text = WebsiteCrawler._extract(html)
        named = [str(e.get("name")) for e in CONNECTOR_CATALOG
                 if len(str(e.get("name") or "")) >= 4
                 and re.search(rf"(?<![\w.]){re.escape(str(e.get('name')))}(?![\w])", text)]
        if named:
            out.append("Integrations named on the site: " + ", ".join(dict.fromkeys(named[:15])))
    except Exception as e:  # noqa: BLE001
        log.debug(f"tech signals: integrations not read: {e}")
    return out
