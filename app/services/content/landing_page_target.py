"""
Resolve a user-requested website into brand + copy context for landing-page generation.

When someone asks for a landing page "for https://agentra.live", the page must be built
from THAT site's name, colours, and messaging — not from the Orgos account's stored
company profile (which may be a different brand entirely).
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from app.core.logger import get_logger

log = get_logger(__name__)

_URL_RE = re.compile(r"https?://[^\s\)\]>,\"']+", re.I)
_BARE_DOMAIN_RE = re.compile(
    r"(?:^|[\s(])([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.[a-z]{2,}(?:\.[a-z]{2,})?)",
    re.I,
)


def normalize_website_url(url: str) -> str:
    url = (url or "").strip().rstrip(".,;)")
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    return url


def _host(url: str) -> str:
    u = normalize_website_url(url)
    if not u:
        return ""
    return (urlparse(u).netloc or "").lower().removeprefix("www.")


def hosts_match(a: str, b: str) -> bool:
    ha, hb = _host(a), _host(b)
    return bool(ha and hb and ha == hb)


def extract_url_from_text(text: str) -> str | None:
    """Pull the first explicit URL (or bare domain) from free text."""
    text = (text or "").strip()
    if not text:
        return None
    m = _URL_RE.search(text)
    if m:
        return normalize_website_url(m.group(0))
    m = _BARE_DOMAIN_RE.search(text)
    if m:
        return normalize_website_url(m.group(1))
    return None


def derive_brand_name(title: str | None, url: str) -> str:
    """Best-effort display name from a scraped page title or the site's domain."""
    if title:
        t = title.strip()
        for sep in (" | ", " - ", " — ", " · ", " :: "):
            if sep in t:
                t = t.split(sep)[0].strip()
        if t and len(t) <= 80:
            return t
    host = _host(url)
    if not host:
        return ""
    base = host.split(".")[0]
    return base.replace("-", " ").title()


def _inspect_html_shell(url: str) -> dict:
    """Read facts that survive even when the site is a JS-rendered app shell.

    This is deliberately not called a full crawl: title/description/navigation from
    raw HTML are useful evidence, but they do not prove the rendered page's full copy.
    """
    facts = {
        "title": None,
        "description": None,
        "headings": [],
        "navigation": [],
        "logo_url": None,
    }
    try:
        from lxml import html as lxml_html

        from app.core.http_client import get_client

        response = get_client().get(url, timeout=12)
        if response.status_code >= 400:
            return facts
        doc = lxml_html.fromstring(response.text)
        title = " ".join(doc.xpath("string(//title)").split())
        facts["title"] = title[:160] or None
        descriptions = doc.xpath(
            '//meta[translate(@name,"ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz")='
            '"description"]/@content | //meta[@property="og:description"]/@content'
        )
        facts["description"] = next(
            (" ".join(v.split())[:600] for v in descriptions if v and v.strip()), None
        )
        facts["headings"] = [
            " ".join(node.text_content().split())[:220]
            for node in doc.xpath("//h1|//h2|//h3")
            if " ".join(node.text_content().split())
        ][:24]
        facts["navigation"] = [
            " ".join(node.text_content().split())[:80]
            for node in doc.xpath("//nav//a")
            if " ".join(node.text_content().split())
        ][:20]
        icons = doc.xpath(
            '//link[contains(translate(@rel,"ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),'
            '"icon")]/@href'
        )
        if icons:
            facts["logo_url"] = urljoin(str(response.url), icons[0])
    except Exception as e:
        log.warning(f"landing_page_target HTML shell inspection failed for {url}: {e}")
    return facts


def build_target_context(url: str) -> dict:
    """Crawl `url` for copy + visual identity. Returns a dict safe to thread through
    write_landing_page → render spec. On failure, still returns url + derived brand name."""
    url = normalize_website_url(url)
    result: dict = {
        "url": url,
        "brand_name": "",
        "site_content": "",
        "source_pages": [],
        "site_facts": {},
        "audit_coverage": "unavailable",
        "scrape_error": None,
        "visuals": {"accent": None, "font_family": None, "dark": None},
        "thin": False,
    }
    if not url:
        result["scrape_error"] = "no url"
        return result

    result["site_facts"] = _inspect_html_shell(url)

    from app.services.content.brand_visuals import extract_brand_visuals

    try:
        result["visuals"] = extract_brand_visuals(url)
    except Exception as e:
        log.warning(f"landing_page_target visuals failed for {url}: {e}")

    from app.services.seo.website_crawler import WebsiteCrawler

    crawl = WebsiteCrawler().crawl(url)
    combined = (crawl.get("combined_text") or "").strip()
    result["source_pages"] = crawl.get("pages") or []
    result["thin"] = bool(crawl.get("thin"))
    # Carried so a caller can tell "this page says little" from "we could not read it" -
    # see the note in website_crawler. The two read the same downstream and are opposite.
    result["client_fetched"] = bool(crawl.get("client_fetched"))
    result["unreadable"] = bool(crawl.get("unreadable"))
    if crawl.get("note"):
        result["read_note"] = crawl["note"]
    if combined:
        result["site_content"] = combined[:6000]
        result["audit_coverage"] = "full"
    elif crawl.get("error"):
        result["scrape_error"] = crawl["error"]

    title = None
    if not combined:
        from app.services.content.web_content_service import scrape_url

        scrape = scrape_url(url)
        if scrape.get("success"):
            result["site_content"] = (scrape.get("text") or "")[:6000]
            title = scrape.get("title")
            result["audit_coverage"] = "full"
        elif not result["scrape_error"]:
            result["scrape_error"] = scrape.get("error") or "could not read site"

    facts = result["site_facts"]
    if not result["site_content"]:
        shell_lines = [
            f"Page title: {facts.get('title')}" if facts.get("title") else "",
            f"Meta description: {facts.get('description')}" if facts.get("description") else "",
            "Visible headings: " + "; ".join(facts.get("headings") or [])
            if facts.get("headings") else "",
            "Navigation: " + "; ".join(facts.get("navigation") or [])
            if facts.get("navigation") else "",
        ]
        shell_content = "\n".join(line for line in shell_lines if line)
        if shell_content:
            result["site_content"] = shell_content
            result["audit_coverage"] = "limited_html_shell"

    result["brand_name"] = derive_brand_name(title or facts.get("title"), url)
    if not result["brand_name"]:
        result["brand_name"] = derive_brand_name(None, url)
    return result


def resolve_target_website(*, explicit: str = "", task: str = "", company_website: str = "") -> str:
    """Pick the website to build for: explicit arg wins, then URL in the task, else own site."""
    explicit = normalize_website_url((explicit or "").strip())
    if explicit:
        return explicit
    from_task = extract_url_from_text(task or "")
    if from_task and company_website and hosts_match(from_task, company_website):
        return from_task
    if from_task:
        return from_task
    return normalize_website_url(company_website or "")


def format_target_evidence(ctx: dict) -> str:
    """Evidence block for the copy LLM when building for an external / named site.

    Principles, not keyword scripts: the inspected site is the source of truth for
    brand, vocabulary, and commercial terms. Anything absent from evidence or the
    user's explicit offer must not be invented.
    """
    url = ctx.get("url") or ""
    brand = ctx.get("brand_name") or ""
    content = (ctx.get("site_content") or "").strip()
    visuals = ctx.get("visuals") or {}
    lines = [
        f"SOURCE OF TRUTH: {brand or url} at {url}",
        f"Pages inspected: {', '.join(ctx.get('source_pages') or []) or url}",
        f"Audit coverage: {ctx.get('audit_coverage') or 'unavailable'}",
        f"Detected visuals: accent={visuals.get('accent')}, "
        f"font={visuals.get('font_family')}, dark={visuals.get('dark')}",
        "Build from this site's positioning, audience, offer, and vocabulary.",
        "Commercial terms (free trial length, pricing, guarantees, bonuses) may appear "
        "only when present in the site evidence or the user's explicit offer argument.",
    ]
    if content:
        lines.append("Inspected site evidence:")
        lines.append(content)
        if ctx.get("audit_coverage") == "limited_html_shell":
            lines.append(
                "Coverage is limited to HTML-shell metadata because the site is "
                "JavaScript-rendered. Stay within these facts and the user's offer."
            )
    elif ctx.get("scrape_error"):
        lines.append(
            f"(Could not read the site: {ctx['scrape_error']}. "
            "Use only what the user said about the site; do not invent product details.)"
        )
    return "\n".join(lines)
