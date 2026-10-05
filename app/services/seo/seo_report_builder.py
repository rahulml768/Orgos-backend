"""
Two-level SEO audit models: Executive (founder, 30–60s) + Deep Dive (implementation).

Built from the SAME crawl + PageSpeed + issue list as the classic audit - no invented
traffic/ROI. The split is presentation: decide fast, then dig in on demand.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from app.core.logger import get_logger

log = get_logger(__name__)


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc or url.replace("https://", "").replace("http://", "").split("/")[0]
    except Exception:
        return url


def _short(u: str | None) -> str:
    return (u or "").replace("https://", "").replace("http://", "")


def _pct(x: float) -> int:
    return round(x * 100)


# ─── Thresholds ──────────────────────────────────────────────────────────────
#
# Written down once, with the reason. `< 300` for thin content appeared at seven separate
# call sites and `>= 400` at five: change one and six keep the old value, and the report
# starts disagreeing with itself - the thin-content finding firing on a page the content
# score still counts as adequate.
#
# The two groups below are NOT the same kind of number and are deliberately not merged into
# one tunable config. The first are external standards - Google's Core Web Vitals
# thresholds, the width a SERP truncates a title at. Moving those does not improve a site,
# it only changes what we tell the founder about it, which is the failure mode this whole
# module exists to prevent. The second are our own sampling and banding choices, and are
# ours to revise.

# --- External standards: what Google and the SERP actually do. Not ours to tune. ---
TITLE_MIN_CHARS, TITLE_MAX_CHARS = 30, 65   # outside this a SERP pads or truncates the title
INP_GOOD_MS = 200                           # Google's "good" threshold for Interaction to Next Paint
TBT_GOOD_MS = 200                           # lab proxy for INP; above this the main thread blocks
TBT_CRITICAL_MS = 600                       # 3x the threshold - the page is unresponsive, not slow
PERF_SCORE_GOOD = 90                        # Lighthouse's own green band
PERF_SCORE_PASSABLE = 75                    # its amber floor

# --- Our own choices: sampling, banding, and what we call "thin". ---
THIN_CONTENT_WORDS = 300          # below this a page is unlikely to satisfy its own intent
CONTENT_DEPTH_BANDS = (800, 400, 250)   # word counts that set the Content SEO starting score
CONTENT_BASE_BY_BAND = (82, 70, 55, 40)  # ...and the score each band earns. 82 caps the top
                                         # band on purpose: length is not content quality.
CONTENT_BASE_WITH_THIN_PAGE = 62  # any thin page holds the whole category down
DEPTH_CREDIT_WORDS = 400          # average depth that earns keyword-targeting credit
SCORE_BANDS = ((90, "Excellent", "A"), (75, "Good", "B"), (60, "Needs Work", "C"),
               (40, "Developing", "D"))   # label and grade for a 0-100 score


def _sev_status(sev: str | None) -> str:
    return {"critical": "issue", "warning": "warning", "info": "info"}.get(
        (sev or "").lower(), "info"
    )


def _score_label(score: int) -> str:
    for floor, label, _grade in SCORE_BANDS:
        if score >= floor:
            return label
    return "Critical Gap"


def _score_grade(score: int) -> str:
    for floor, _label, grade in SCORE_BANDS:
        if score >= floor:
            return grade
    return "F"


def _site_base(host: str) -> str:
    base = f"https://{host}" if host and "://" not in host else (host or "https://example.com")
    return base.rstrip("/")


def _company_name(facts: dict | None, host: str) -> str:
    pages = (facts or {}).get("pages") or []
    for p in pages:
        title = (p.get("title") or "").strip()
        if title and len(title) <= 80:
            return title.split("|")[0].split("-")[0].strip() or host
    return host.split(".")[0].replace("-", " ").title() if host else "Your Company"


def _schema_snippet_for(title: str, host: str, facts: dict | None = None) -> str | None:
    """Attach a concrete JSON-LD snippet when the finding is schema-shaped."""
    t = (title or "").lower()
    base = _site_base(host)
    contact = (facts or {}).get("contact") or {}
    company = _company_name(facts, host)
    phone = contact.get("phone") or "+91-00000-00000"
    email = contact.get("email") or f"info@{host.split('/')[0] if host else 'example.com'}"

    if "breadcrumb" in t or "breadcrumblist" in t:
        return (
            '<script type="application/ld+json">\n'
            '{\n'
            '  "@context": "https://schema.org",\n'
            '  "@type": "BreadcrumbList",\n'
            '  "itemListElement": [\n'
            '    {"@type": "ListItem", "position": 1, "name": "Home", '
            f'"item": "{base}/"}},\n'
            '    {"@type": "ListItem", "position": 2, "name": "Category", '
            f'"item": "{base}/category/"}},\n'
            '    {"@type": "ListItem", "position": 3, "name": "Article", '
            f'"item": "{base}/category/article/"}}\n'
            '  ]\n'
            '}\n'
            '</script>'
        )
    if "faq" in t:
        return (
            '<script type="application/ld+json">\n'
            '{\n'
            '  "@context": "https://schema.org",\n'
            '  "@type": "FAQPage",\n'
            '  "mainEntity": [\n'
            '    {\n'
            '      "@type": "Question",\n'
            '      "name": "What services do you offer?",\n'
            '      "acceptedAnswer": {\n'
            '        "@type": "Answer",\n'
            '        "text": "Replace with a concise answer from your page copy."\n'
            '      }\n'
            '    }\n'
            '  ]\n'
            '}\n'
            '</script>'
        )
    if any(k in t for k in ("article", "blogposting", "blog posting", "publication date", "published")):
        return (
            '<script type="application/ld+json">\n'
            '{\n'
            '  "@context": "https://schema.org",\n'
            '  "@type": "BlogPosting",\n'
            f'  "headline": "{company} — Article Title",\n'
            f'  "url": "{base}/blog/article-slug",\n'
            # Placeholders, not dates. Two plausible-looking timestamps sat here, and this
            # block is offered with a Copy button next to a finding that says the page has
            # no date - so the likeliest use is pasting it as-is, which publishes a
            # publication date the article never had. Wrong freshness data is worse than
            # none: it is the signal the finding was asking them to make truthful.
            '  "datePublished": "REPLACE-WITH-REAL-PUBLISH-DATE",   // e.g. 2026-01-15\n'
            '  "dateModified": "REPLACE-WITH-REAL-UPDATE-DATE",     // e.g. 2026-07-01\n'
            '  "author": {\n'
            '    "@type": "Organization",\n'
            f'    "name": "{company}"\n'
            '  },\n'
            '  "publisher": {\n'
            '    "@type": "Organization",\n'
            f'    "name": "{company}",\n'
            f'    "logo": {{"@type": "ImageObject", "url": "{base}/logo.png"}}\n'
            '  }\n'
            '}\n'
            '</script>'
        )
    if "open graph" in t or "og:" in t or "twitter card" in t or "social meta" in t:
        return None  # handled by _meta_snippet_for
    if any(k in t for k in (
        "localbusiness", "local business", "professional service", "professionalservice",
        "organization", "structured data", "schema", "json-ld", "jsonld",
    )):
        schema_type = (
            "ProfessionalService"
            if any(k in t for k in ("local", "professional", "nap"))
            else "Organization"
        )
        addr = contact.get("address") or "Your Street, Your City"
        return (
            '<script type="application/ld+json">\n'
            '{\n'
            '  "@context": "https://schema.org",\n'
            f'  "@type": "{schema_type}",\n'
            f'  "name": "{company}",\n'
            f'  "url": "{base}",\n'
            f'  "logo": "{base}/logo.png",\n'
            f'  "telephone": "{phone}",\n'
            f'  "email": "{email}",\n'
            '  "address": {\n'
            '    "@type": "PostalAddress",\n'
            f'    "streetAddress": "{addr}",\n'
            '    "addressLocality": "Your City",\n'
            '    "addressRegion": "Your State",\n'
            '    "postalCode": "000000",\n'
            '    "addressCountry": "IN"\n'
            '  }\n'
            '}\n'
            '</script>'
        )
    return None


def _meta_snippet_for(title: str, host: str, facts: dict | None = None) -> str | None:
    """HTML meta tags for Open Graph / Twitter issues."""
    t = (title or "").lower()
    if not any(k in t for k in ("open graph", "og:", "twitter", "social meta", "social tag")):
        return None
    base = _site_base(host)
    company = _company_name(facts, host)
    pages = (facts or {}).get("pages") or []
    page = pages[0] if pages else {}
    og_title = page.get("og_title") or page.get("title") or company
    og_image = page.get("og_image") or f"{base}/og-image.jpg"
    return (
        f'<meta property="og:title" content="{og_title}" />\n'
        f'<meta property="og:description" content="Replace with a compelling 150–160 char summary." />\n'
        f'<meta property="og:url" content="{base}/" />\n'
        f'<meta property="og:image" content="{og_image}" />\n'
        f'<meta property="og:type" content="website" />\n'
        f'<meta name="twitter:card" content="summary_large_image" />\n'
        f'<meta name="twitter:title" content="{og_title}" />\n'
        f'<meta name="twitter:description" content="Replace with a compelling summary." />\n'
        f'<meta name="twitter:image" content="{og_image}" />'
    )


def _performance_snippet_for(
    title: str, tech_stack: str | None, facts: dict | None = None
) -> str | None:
    """A hero fix written against the file this site actually serves.

    This used to emit `/hero.webp` - a placeholder no site has - so the reader had to find
    their real hero, work out which attributes were already set, and rewrite the snippet.
    The crawl knows the file and its attributes, so the snippet names it and asks only for
    what is genuinely missing. Claiming a page needs `fetchpriority` when it already has
    it is the same failure as inventing a missing robots.txt.
    """
    t = (title or "").lower()
    if not any(k in t for k in ("lcp", "cls", "core web vital", "cwv", "preload", "hero")):
        return None

    hero = None
    for p in ((facts or {}).get("pages") or []):
        if p.get("hero_image"):
            hero = p["hero_image"]
            preloaded = p.get("hero_preloaded")
            break
    if not hero or not hero.get("src"):
        return None                      # nothing observed - say nothing rather than guess

    src = hero["src"]
    path = urlparse(src).path or src
    ext = (path.rsplit(".", 1)[-1] or "webp").lower()
    is_next = (tech_stack or "").lower().startswith("next")

    lines = [f"<!-- Observed LCP candidate: {path} -->"]
    if not preloaded:
        lines.append(
            f'<link rel="preload" as="image" href="{path}" type="image/{ext}"'
            + (' fetchPriority="high" />' if is_next else ' fetchpriority="high">')
        )
    already = [name for name, ok in (("fetchpriority", hero.get("fetchpriority")),
                                     ("width/height", hero.get("has_dimensions"))) if ok]
    if already:
        lines.append(f"<!-- Already set on this image: {', '.join(already)} - leave as is -->")
    if hero.get("lazy"):
        lines.append('<!-- Remove loading="lazy" from this image: it defers the LCP paint -->')
    if is_next:
        lines.append(
            f'\n// Next.js: <Image> emits the preload itself when `priority` is set\n'
            f'<Image src="{path}" alt="..." width={{1920}} height={{1080}} priority />'
        )
    return "\n".join(lines)


def _code_snippet_for(
    title: str,
    host: str,
    cat_id: str,
    facts: dict | None,
    tech_stack: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (code, label) for copy-paste fix blocks."""
    meta = _meta_snippet_for(title, host, facts)
    if meta:
        return meta, "SOCIAL META TAGS — ADD TO PAGE <HEAD>"
    schema = _schema_snippet_for(title, host, facts)
    if schema:
        return schema, "RECOMMENDED JSON-LD — ADD TO PAGE <HEAD>"
    perf = _performance_snippet_for(title, tech_stack, facts)
    if perf:
        return perf, "PERFORMANCE FIX — LCP / HERO"
    if cat_id in ("schema", "local"):
        fallback = _schema_snippet_for("Organization schema missing", host, facts)
        if fallback:
            return fallback, "RECOMMENDED JSON-LD — ADD TO PAGE <HEAD>"
    return None, None


def _effort_for(sev: str | None, cat_id: str | None = None, page_count: int = 0) -> str:
    """How big the change is - which severity does not describe.

    Effort used to be read straight off severity, so every warning was "Medium" and only
    an info note was ever "Low". Quick Wins selects on Low, so the section could only ever
    surface info items, and once the one info note was correctly excluded from it the
    section went permanently empty. Severity says how much a problem HURTS; it says
    nothing about the work to fix it. A missing meta description is a warning and a
    five-minute edit; a 3.5s Total Blocking Time is critical and a sprint.

    What actually predicts the work is where the change lands. Markup that lives in a
    shared head or layout is edited once and every page inherits it, however many pages
    report the problem. Copy is written per page, so it scales with the count. Performance
    is engineering against the critical rendering path and never lands in an afternoon.
    """
    cat = (cat_id or "").lower()
    if cat in ("schema", "social", "technical", "local"):
        return "Low"                       # one template/head/config change covers the site
    if cat in ("performance", "ux"):
        # Render-path work is usually a sprint, but not when it is one attribute on one
        # element: adding `priority` to a single hero image is a five-minute change, and
        # calling it High buried it below work that takes weeks.
        return "Low–Medium" if page_count <= 1 else "High"
    if cat in ("content", "keyword", "onpage"):
        # page_count here is the number of DISTINCT changes, not of pages reporting the
        # problem - see _fact_issue. Twenty pages carrying the same three alt values are one
        # template and three edits; counting pages rated that High and the roadmap filed a
        # find-and-replace under "90+ days", below work that genuinely takes weeks.
        return "High" if page_count > 5 else "Medium"   # written page by page
    return {"critical": "Low–Medium", "warning": "Medium", "info": "Low"}.get(
        (sev or "").lower(), "Medium"
    )


# Clause joiners that separate one ACTION from the next in a recommendation. Split only
# on these, and only when what follows starts a new instruction - so "compress images,
# enable caching, and lazy-load off-screen content" becomes three steps, while "unique,
# descriptive alt text" stays one.
_STEP_SPLIT = re.compile(
    r",\s*(?:and\s+|then\s+|also\s+)?(?=[a-z]+(?:e|y|t|d|s|n|k|p|g|w|r|x|m)?\s)"
    r"|\s+(?:and|then)\s+(?=(?:add|set|use|apply|ensure|enable|compress|implement|update|"
    r"remove|replace|configure|create|write|audit|review|fix|optimis|optimiz|prioriti|"
    r"consider|lazy|serve|defer|minify|resize|convert|include|provide|verify)\w*\s)",
    re.I,
)
_STEP_VERB = re.compile(
    r"^(add|set|use|apply|ensure|enable|compress|implement|update|remove|replace|"
    r"configure|create|write|audit|review|fix|optimis|optimiz|prioriti|consider|lazy|"
    r"serve|defer|minify|resize|convert|include|provide|verify|check|reduce|move|split)",
    re.I,
)


def _is_placeholder_evidence(text: str | None) -> bool:
    """Evidence that names no observation - the line written when nothing was located.

    "Observed during live crawl of X (20 pages)" says the crawl happened, not that anything
    was seen. Printed under a heading reading "Measured:", it asserts a measurement that was
    never taken - which is how a model's guess about resources that "might reside" under a
    disallowed path came to be presented as a finding with evidence behind it.
    """
    t = (text or "").strip()
    return (not t
            or t.startswith("Observed during live crawl")
            or t.startswith("Confirmed from live crawl"))


def _merge_evidence(raw_ev: str | None, located: str, clean: str, n_pages: int) -> str:
    """Combine the audit's own evidence with the located per-page evidence.

    Neither source is reliably better. The audit LLM sometimes cites exact measurements
    ("Measured word counts: /=279") that beat a page list; other times it emits the same
    boilerplate on every finding. So: keep a specific LLM line and append the page detail
    to it, and only REPLACE the line when it is that boilerplate. Never drop detail.
    """
    raw_ev = (raw_ev or "").strip()
    boiler = _is_placeholder_evidence(raw_ev)
    if located and boiler:
        return located
    if located and raw_ev:
        return f"{raw_ev} — {located}"
    return raw_ev or f"Observed during live crawl of {clean} ({n_pages} pages)."


def _locate_issue(title: str, cat_id: str, pages: list[dict], clean: str) -> tuple[list[str], str]:
    """Find the exact pages an issue occurs on, and state the observed values.

    The crawl already records per-page signals (duplicate alt values, meta lengths,
    heading counts, word counts...), but issues were published with affected_pages set to
    the bare host and evidence set to the same boilerplate line on every finding -
    "Observed during live crawl of X (20 pages)". A developer handed that ticket has to
    re-audit the site to discover which pages actually fail, which is the work the audit
    was supposed to have done.

    Returns (page_urls, evidence). Empty when no matcher recognises the issue - the caller
    keeps its existing fallback rather than guessing, because a wrong page reference is
    worse than a general one.
    """
    t = (title or "").lower()

    def _u(p):
        return str(p.get("url") or "")

    # (keywords, predicate over a crawled page, how to describe what was seen)
    matchers = [
        (("duplicate alt", "alt attribute", "alt text"),
         lambda p: bool(p.get("duplicate_alt_values")),
         lambda ps: "; ".join(
             f"{_u(p).replace('https://', '')}: {p.get('img_count')} images, repeated alt "
             + ", ".join(f'"{v}"' for v in (p.get("duplicate_alt_values") or [])[:3])
             for p in ps[:5])),
        (("missing alt", "images without alt", "alt missing"),
         lambda p: (p.get("img_count") or 0) > (p.get("img_with_alt") or 0),
         lambda ps: "; ".join(
             f"{_u(p).replace('https://', '')}: {(p.get('img_count') or 0) - (p.get('img_with_alt') or 0)}"
             f" of {p.get('img_count')} images have no alt" for p in ps[:5])),
        # Length is derived from the string when the crawler didn't record it, so the
        # evidence can never read "only None chars".
        (("meta description",),
         lambda p: not (p.get("meta_description") or "").strip()
         or (p.get("meta_description_length") or len((p.get("meta_description") or ""))) < 70,
         lambda ps: "; ".join(
             f"{_u(p).replace('https://', '')}: "
             + ("no meta description" if not (p.get("meta_description") or "").strip()
                else f"only {p.get('meta_description_length') or len(p.get('meta_description') or '')} chars")
             for p in ps[:5])),
        (("title tag", "short title", "long title", "title length"),
         lambda p: not TITLE_MIN_CHARS <= (p.get("title_length") or 0) <= TITLE_MAX_CHARS,
         lambda ps: "; ".join(
             f"{_u(p).replace('https://', '')}: title is {p.get('title_length')} chars"
             for p in ps[:5])),
        (("h1",),
         lambda p: (p.get("h1_count") or 0) != 1,
         lambda ps: "; ".join(
             f"{_u(p).replace('https://', '')}: {p.get('h1_count')} H1 tag(s)" for p in ps[:5])),
        (("breadcrumb",),
         lambda p: not p.get("has_breadcrumb"),
         lambda ps: "; ".join(f"{_u(p).replace('https://', '')}: no breadcrumb markup"
                              for p in ps[:5])),
        (("viewport", "mobile-friendly", "responsive"),
         lambda p: not p.get("has_viewport"),
         lambda ps: "; ".join(f"{_u(p).replace('https://', '')}: no viewport meta tag"
                              for p in ps[:5])),
        (("visible date", "publication date", "publish date", "freshness"),
         lambda p: p.get("has_visible_date") is False,
         lambda ps: "; ".join(f"{_u(p).replace('https://', '')}: no visible date"
                              for p in ps[:5])),
        (("thin content", "word count", "content depth", "too short"),
         lambda p: 0 < (p.get("word_count") or 0) < THIN_CONTENT_WORDS,
         lambda ps: "; ".join(f"{_u(p).replace('https://', '')}: {p.get('word_count')} words"
                              for p in ps[:5])),
        (("schema", "structured data", "json-ld", "jsonld"),
         lambda p: not (p.get("jsonld_types") or []),
         lambda ps: "; ".join(f"{_u(p).replace('https://', '')}: no JSON-LD found"
                              for p in ps[:5])),
        (("open graph", "og:", "social card", "twitter card"),
         lambda p: not p.get("og_title") or not p.get("og_image"),
         lambda ps: "; ".join(
             f"{_u(p).replace('https://', '')}: missing "
             + " and ".join(x for x in (["og:title"] if not p.get("og_title") else [])
                            + (["og:image"] if not p.get("og_image") else [])) for p in ps[:5])),
    ]

    for keys, pred, describe in matchers:
        if not any(k in t for k in keys):
            continue
        hits = [p for p in pages if p.get("status") == 200 and pred(p)]
        if not hits:
            continue
        urls = [_u(p) for p in hits if _u(p)]
        more = f" (+{len(urls) - 5} more)" if len(urls) > 5 else ""
        return urls[:20], f"{len(urls)} page(s) affected — {describe(hits)}{more}"
    return [], ""


def _steps_from_recommendation(rec: str) -> list[str]:
    """Turn a multi-action recommendation into discrete steps.

    A recommendation like "compress images, enable server-side caching, and lazy-load
    off-screen content" is three separate jobs for whoever picks up the ticket, but it was
    being stored as ONE step identical to the recommendation itself - so the report showed
    a "Fix steps" block that just repeated the line above it and told the reader nothing
    new.

    Splits only on clause joiners that introduce another instruction, and only when the
    result is several substantial parts. A genuinely single-action recommendation is left
    as one step rather than padded into fake detail.
    """
    rec = " ".join(str(rec or "").split())
    if not rec:
        return []
    parts = [p.strip(" .;") for p in _STEP_SPLIT.split(rec) if p and p.strip(" .;")]
    # Every fragment must look like an instruction and carry real content, otherwise the
    # sentence was one action with commas inside it (e.g. "unique, descriptive alt text").
    # Short is fine when it is still a real instruction ("minify CSS"); the all-verbs
    # check below is what actually keeps fragments out, so this floor only rejects stubs.
    if len(parts) < 2 or any(len(p) < 8 for p in parts):
        return [rec]
    # Never split inside a parenthetical. "Optimize resources (e.g., compress images,
    # enable lazy loading) to lower LCP" is ONE instruction with a list inside it; cutting
    # on those commas produced "Optimize above-the-fold resources (e.g" and a fragment
    # carrying a stray closing bracket - worse than leaving it whole.
    if any(p.count("(") != p.count(")") for p in parts):
        return [rec]
    # EVERY fragment must read as its own instruction. Requiring only one to look like a
    # verb split "Provide unique, descriptive alt text" into "Provide unique" plus a
    # dangling fragment - an adjective list is not a list of actions.
    if not all(_STEP_VERB.match(p) for p in parts):
        return [rec]
    return [p[0].upper() + p[1:] if p else p for p in parts][:8]


def _is_starved(page: dict) -> bool:
    """The server sent so little that a crawler which does not execute JS sees nothing."""
    return (page.get("server_rendered_word_count", 0) < 200
            and page.get("client_rendered_word_count", 0) > 1000
            and (page.get("h1_count") or 0) == 0)


def _client_rendering_issue(page: dict) -> dict:
    srv = page.get("server_rendered_word_count")
    cli = page.get("client_rendered_word_count")
    no_h1 = (page.get("h1_count") or 0) == 0
    starved = _is_starved(page)
    return _fact_issue(
        (f"Server response carries almost no content ({srv} words) while {cli} arrive "
         f"via JavaScript" if starved else
         f"Content is mostly client-rendered ({srv} words server-side, {cli} hydrated)"),
        "Technical", "warning" if starved else "info",
        ("Server-render the headline, H1 and opening copy so the page says what it is "
         "before any JavaScript runs." if starved else
         "No action needed unless the numbers move: Googlebot renders JavaScript and "
         "reads the hydrated copy. Worth knowing because other crawlers and AI answer "
         "engines often do not."),
        ("The served markup has no H1 and almost no text, so a crawler that does not "
         "execute JavaScript sees an effectively empty page." if starved else
         "This is how a streaming framework normally works and is not a fault on its "
         "own; it is listed so the split is visible."),
        pages=[_short(page.get("url"))],
        evidence=(f"{srv} words in the served markup, {cli} recovered from the hydration "
                  f"payload; H1 in markup: {'no' if no_h1 else 'yes'}."),
        coverage_note=not starved,
    )


def _hero_path(home: dict) -> str:
    hero = home["hero_image"]
    return urlparse(hero.get("src") or "").path or hero.get("src") or ""


def _hero_preload_issue(c: "RuleContext", home: dict) -> dict:
    hero = home["hero_image"]
    path = _hero_path(home)
    is_next = (c.facts.get("tech_stack") or "").lower().startswith("next")
    missing = [n for n, ok in (('fetchpriority="high"', hero.get("fetchpriority")),
                               ("explicit width/height", hero.get("has_dimensions")))
               if not ok]
    already = ", ".join(n for n, ok in (("fetchpriority", hero.get("fetchpriority")),
                                        ("width/height", hero.get("has_dimensions"))) if ok)
    return _fact_issue(
        f"Hero image {path} is not preloaded", "Performance", "warning",
        ("Render it through next/image with `priority`, which emits the preload link "
         "itself." if is_next else
         f'Add <link rel="preload" as="image" href="{path}"> to the document head.')
        + (f" Also add {' and '.join(missing)} to the tag." if missing else ""),
        "The browser only discovers the hero after parsing the markup around it, so the "
        "largest paint starts late even when the file itself is small and well compressed.",
        pages=[_short(home.get("url"))], schema_hint=True, facts=c.facts,
        evidence=(f"{path} is the first non-icon image in the served HTML and no "
                  f"<link rel=preload> references it."
                  + (f" Already set on the tag: {already}." if already else "")),
    )


def _duplicate_value_issue(c: "RuleContext", dupes: list, label: str, field: str) -> dict:
    dupe_set = {" ".join(str(d).split()).lower() for d in dupes}
    culprits = [p for p in c.pages
                if " ".join(str(p.get(field) or "").split()).lower() in dupe_set]

    def where(d: str) -> str:
        """Pages carrying this exact value - empty when none could be paired, which must
        read as nothing rather than as a sentence ending in "on "."""
        key = " ".join(str(d).split()).lower()
        return ", ".join(_short(p.get("url")) for p in culprits
                         if " ".join(str(p.get(field) or "").split()).lower() == key)

    pairs = "; ".join(f'"{str(d)[:60]}" on {w}' for d in dupes[:3] if (w := where(d)))
    # Naming a count only when the pages were actually matched. A duplicate needs two sides,
    # so "Duplicate title tags on 1 pages" is both ungrammatical and impossible - it meant
    # the value was known but the second page had not been paired to it.
    return _fact_issue(
        f"Duplicate {label} on {len(culprits)} pages" if len(culprits) >= 2 else
        f"Duplicate {label} found across sampled pages",
        "On-Page", "warning",
        f"Rewrite duplicated {label} so every indexable page has a distinct search snippet.",
        f"Duplicate {label} make similar URLs harder to distinguish in search.",
        pages=[_short(p.get("url")) for p in culprits[:8]] or [c.clean],
        evidence=pairs or ("Duplicate values: "
                           + "; ".join(str(d)[:90] for d in dupes[:5])),
    )


class RuleContext:
    """Everything a rule may look at, computed once and shared.

    A rule reads facts and returns what it saw. It never reaches for anything else, which is
    what lets the registry below be a list of declarations rather than five hundred lines of
    procedure with shared locals threaded through it.
    """

    __slots__ = ("url", "clean", "pages", "sm", "rb", "psi", "facts", "_memo")

    def __init__(self, url: str, clean: str, pages: list[dict], sm: dict, rb: dict,
                 psi: dict | None, facts: dict) -> None:
        self.url, self.clean, self.pages = url, clean, pages
        self.sm, self.rb, self.psi, self.facts = sm, rb, psi, facts
        self._memo: dict = {}

    # Derived values several rules share. Computed on first use so a rule that never runs
    # never pays for them.
    @property
    def local(self) -> dict:
        return self.facts.get("local_signals") or {}

    @property
    def contact(self) -> dict:
        return self.facts.get("contact") or {}

    @property
    def generic_alts(self) -> list[str]:
        """Repeated alt values that say nothing about the picture.

        "Generic" was never tested - only repetition was - so a testimonial card reused
        across a site put "Austin Patton", "Jamil Gonzales" and "Tom Sawyer" under a heading
        calling them generic labels. On a photograph of Austin Patton, "Austin Patton" IS
        the subject. What is actually wrong is the other kind in the same list: "_",
        "_backg", and the brand name pasted onto every image.

        The brand is compared with its spacing removed: a site at nucleoanalytics.com writes
        its own name as "Nucleo Analytics", and matching word-by-word missed the clearest
        case of all.
        """
        if "generic_alts" not in self._memo:
            brand_host = self.clean.split("/")[0].lower()
            brand = re.sub(r"\W+", "", brand_host.rsplit(".", 1)[0].replace("www.", ""))

            def is_generic(value: str) -> bool:
                v = " ".join((value or "").split())
                if len(v) < 4 or not re.search(r"[a-z]", v, re.I):
                    return True                              # "_", "--", "»"
                if re.match(r"^[\W_]", v):
                    return True                              # "_backg" - a filename fragment
                return re.sub(r"\W+", "", v.lower()) == brand   # the brand, however spaced

            values = sorted({v for pg in self.pages
                             for v in (pg.get("duplicate_alt_values") or [])})
            self._memo["generic_alts"] = [v for v in values if is_generic(v)]
        return self._memo["generic_alts"]

    @property
    def serves_a_place(self) -> bool:
        """Whether this business serves somewhere at all.

        Told to "add geo modifiers (e.g. country/city)" to its titles, a global SaaS product
        would be narrowing its own reach to satisfy a check that was never about it - and the
        site had already answered the question by publishing no phone, no address, no map and
        no LocalBusiness schema.
        """
        return any((self.local.get("has_phone"), self.local.get("has_address_hint"),
                    self.local.get("has_maps_link"),
                    self.local.get("has_localbusiness_schema"),
                    self.contact.get("phone"), self.contact.get("address_hint")))

    @property
    def lcp_is_text(self) -> bool:
        """Lighthouse measured the largest paint on something that is not an image.

        The crawl can only offer a candidate - the first non-icon image - and on a real site
        that guess was wrong: the largest paint belonged to a paragraph of hero copy, so
        "preload the hero image" was work that could not move the metric.
        """
        el = (self.psi or {}).get("lcp_element")
        return bool(el) and not el.get("is_image")

    @property
    def hero_page(self) -> dict | None:
        """The page whose hero image is worth talking about - none when the LCP is text."""
        if self.lcp_is_text:
            return None
        return next((p for p in self.pages if p.get("hero_image")), None)

    @property
    def unsized_images(self) -> int:
        """Lighthouse decides this when it has run.

        It flags an image only when the missing dimensions actually shift layout, so a
        framework that sizes images in CSS passes. Counting tags without width/height called
        127 images faulty on a site Lighthouse passes clean - a fabricated finding dressed in
        a precise number.
        """
        measured = (self.psi or {}).get("unsized_images")
        if measured is not None:
            return measured
        return sum(p.get("images_without_dimensions") or 0 for p in self.pages)

    @property
    def schema_types(self) -> set:
        out: set = set()
        for p in self.pages:
            out |= set(p.get("jsonld_types") or [])
        return out

    @property
    def non_home(self) -> list[dict]:
        return [p for p in self.pages
                if _short(p.get("url")).rstrip("/") != self.clean]

    @staticmethod
    def _robots_match(path: str, rule: str) -> bool:
        """A trailing "$" anchors the rule to the end of the path.

        Without it, "Disallow: /marketplace$" - which blocks that one page - reads as a
        prefix and swallows /marketplace-agents, a page the site does want indexed.
        """
        if rule.endswith("$"):
            return path == rule[:-1]
        return path.startswith(rule)

    def robots_blocks(self, path: str, rule: str) -> bool:
        """Is this path actually blocked, once Allow is taken into account?

        robots.txt resolves a conflict by specificity: the LONGEST matching rule wins, so
        "Disallow: /" with "Allow: /public/" leaves /public/x crawlable. Reading only the
        Disallow lines reports a correct file as a site-wide block.
        """
        if not self._robots_match(path, rule):
            return False
        longest_allow = max(
            (len(a.rstrip("$")) for a in (self.rb.get("allow_paths") or [])
             if a and self._robots_match(path, a)),
            default=-1,
        )
        return longest_allow < len(rule.rstrip("$"))


class Rule:
    """One thing the audit knows how to notice.

    `when` looks at the context and returns what it saw - a list of pages, a count, any
    truthy evidence - or something falsy when there is nothing to report. `emit` turns that
    into the finding, or into several: duplicate titles and duplicate descriptions are one
    check that reports twice, and a page can be both slow to render and missing its hero
    preload. Splitting the two is the point: the condition is testable on its own,
    the finding is uniform because every rule builds it the same way, and adding a check is
    one entry rather than another branch in a function that had grown to fifty of them.

    `when` stays a Python callable rather than a JSON expression on purpose. The real
    conditions are things like "alt values that are generic, where generic means short OR
    non-letter OR the brand with its spacing removed" and "prefer PageSpeed's count, fall
    back to the crawl tally" - expressing those as data means inventing a small language and
    then debugging its interpreter instead of Python, with no types and no tests.

    `owns` names the page signals this rule reports on. Anything a rule owns is withheld
    from the audit model, because a signal it can see is one it will write its own finding
    about: shown img_count and img_with_alt, the model reported "6 out of 19 images lack alt
    text" beside the measured "13 images missing descriptive alt text" - two numbers, one
    fault, and the reader left to work out which is right. Declaring it here rather than in
    a list somewhere else means the withheld set cannot drift as rules are added.
    """

    __slots__ = ("id", "when", "emit", "owns")

    def __init__(self, id: str, when, emit, owns: tuple[str, ...] = ()) -> None:
        self.id, self.when, self.emit, self.owns = id, when, emit, owns


FACT_RULES: list[Rule] = [
    Rule(
        "robots_missing",
        when=lambda c: not c.rb.get("exists"),
        emit=lambda c, _: _fact_issue(
            "robots.txt missing or inaccessible", "Technical", "critical",
            "Ensure /robots.txt is reachable and includes a Sitemap: directive.",
            "Googlebot may not know what to crawl or block.",
            pages=[c.clean],
            evidence=(f"Requested {c.clean}/robots.txt"
                      + (f" - HTTP {c.rb['status']}" if c.rb.get("status") else
                         " - no readable response")),
        ),
    ),
    # Whether robots blocks anything the site itself asks to have indexed. The report
    # previously reasoned about this from a COUNT - "26 paths disallowed, many likely
    # public-facing (e.g. /product, /pricing)" - and neither path was in the list; they
    # were app routes like /dashboard and /login, blocked on purpose. Comparing the two
    # lists answers it exactly, and says nothing when there is nothing to say.
    Rule(
        "robots_blocks_sitemap_urls",
        when=lambda c: [
            u for u in (c.sm.get("sample_urls") or [])
            if any(c.robots_blocks(urlparse(u).path or "/", p)
                   for p in (c.rb.get("disallow_paths") or []) if p and p != "/")
        ],
        emit=lambda c, blocked: _fact_issue(
            f"robots.txt blocks {len(blocked)} URL(s) the sitemap asks to have indexed",
            "Technical", "critical",
            "Either remove the Disallow rule covering these paths, or drop them from the "
            "sitemap - right now the site is asking for them to be indexed and refusing "
            "the crawl in the same breath.",
            "A URL in the sitemap is a request to index it; a Disallow on the same path "
            "refuses the crawl, so the page can neither be read nor ranked.",
            pages=[_short(u) for u in blocked[:6]],
            evidence=f"Sitemap lists {', '.join(_short(u) for u in blocked[:3])}; "
                     f"robots.txt disallows {', '.join((c.rb.get('disallow_paths') or [])[:6])}.",
        ),
    ),
    Rule(
        "sitemap_unreachable",
        when=lambda c: not c.sm.get("reachable"),
        emit=lambda c, _: _fact_issue(
            "XML sitemap not reachable", "Technical", "critical",
            "Publish a valid sitemap.xml and reference it from robots.txt.",
            "Discovery of deep pages is slower without a sitemap.",
            pages=[c.clean],
            evidence=(f"Requested {c.sm.get('url') or '/sitemap.xml'}"
                      + (f" - HTTP {c.sm['status']}" if c.sm.get("status") else " - no response")
                      + (f"; robots.txt declares {', '.join(c.sm['declared_in_robots'][:3])}"
                         if c.sm.get("declared_in_robots") else
                         "; robots.txt declares no Sitemap: line")),
        ),
    ),
    Rule(
        "no_structured_data",
        when=lambda c: ([p for p in c.pages if not (p.get("jsonld_types") or [])]
                        if c.pages and all(not (p.get("jsonld_types") or []) for p in c.pages)
                        else None),
        emit=lambda c, hits: _fact_issue(
            "No structured data / schema markup detected", "Schema", "critical",
            "Add Organization, LocalBusiness, FAQPage, Article JSON-LD where relevant.",
            "Rich results and entity understanding depend on schema.",
            evidence=f"No <script type=\"application/ld+json\"> block on any of the "
                     f"{len(c.pages)} crawled page(s).",
            per_page={_short(p.get("url")): "no JSON-LD found" for p in hits},
            schema_hint=True, facts=c.facts,
        ),
    ),
    Rule(
        "open_graph_incomplete",
        when=lambda c: (lambda miss: miss if miss and len(miss) >= max(1, len(c.pages) // 2)
                        else None)(
            [p for p in c.pages if not (p.get("og_title") or p.get("og_image"))]),
        emit=lambda c, hits: _fact_issue(
            "Open Graph / social meta tags incomplete", "Social", "critical",
            "Add og:title, og:description, og:image, twitter:card on key pages.",
            "Shares on LinkedIn/Facebook/WhatsApp show as bare links without OG tags.",
            per_page={_short(p.get("url")): "no og:title / og:image" for p in hits},
            facts=c.facts,
        ),
        owns=("og_title", "og_image", "twitter_card"),
    ),
    Rule(
        "meta_description_missing",
        when=lambda c: [p for p in c.pages if not p.get("meta_description")],
        emit=lambda c, hits: _fact_issue(
            f"Meta descriptions missing on {len(hits)} of {len(c.pages)} crawled pages",
            "On-Page", "critical" if len(hits) >= max(2, len(c.pages) // 2) else "warning",
            "Write a unique, intent-matched meta description for every affected page.",
            "Missing descriptions leave search snippets to Google's automatic extraction.",
            per_page={_short(p.get("url")): "no meta description" for p in hits},
            evidence=f"Live HTML crawl: {len(hits)}/{len(c.pages)} pages had no meta description.",
        ),
    ),
    Rule(
        "h1_structure_invalid",
        when=lambda c: [p for p in c.pages if (p.get("h1_count") or 0) != 1],
        emit=lambda c, hits: _fact_issue(
            f"H1 structure invalid on {len(hits)} crawled pages", "On-Page", "warning",
            "Use one descriptive H1 per page and move subordinate headings to H2/H3.",
            "A missing or repeated H1 weakens the page's primary topic signal.",
            per_page={_short(p.get("url")): f"{p.get('h1_count') or 0} H1 tag(s)"
                      for p in hits},
            evidence="H1 counts read from the served HTML.",
        ),
        owns=("h1_count",),
    ),
    Rule(
        "title_length_outside_range",
        when=lambda c: [p for p in c.pages if p.get("title")
                        and not TITLE_MIN_CHARS <= int(p.get("title_length") or 0) <= TITLE_MAX_CHARS],
        emit=lambda c, hits: _fact_issue(
            f"Title length outside {TITLE_MIN_CHARS}–{TITLE_MAX_CHARS} characters on "
            f"{len(hits)} page{'' if len(hits) == 1 else 's'}",
            "On-Page", "warning",
            "Rewrite affected titles to be unique, descriptive, and approximately 30–65 characters.",
            "Very short titles waste relevance space; long titles are likely to truncate.",
            per_page={_short(p.get("url")): f"{p.get('title_length')} chars" for p in hits},
            evidence="Title lengths measured from the served HTML.",
        ),
        owns=("title_length",),
    ),
    Rule(
        "images_missing_alt",
        when=lambda c: [p for p in c.pages
                        if (p.get("img_count") or 0) > (p.get("img_with_alt") or 0)],
        emit=lambda c, hits: _fact_issue(
            f"{sum((p.get('img_count') or 0) - (p.get('img_with_alt') or 0) for p in hits)}"
            f" images missing descriptive alt text", "On-Page", "warning",
            "Add concise, contextual alt text to meaningful images; keep decorative images empty.",
            "Image accessibility and image-search context depend on accurate alt attributes.",
            per_page={
                _short(p.get("url")):
                    f"{(p.get('img_count') or 0) - (p.get('img_with_alt') or 0)}"
                    f" of {p.get('img_count') or 0} images"
                for p in hits
            },
            evidence=f"Live HTML crawl counted "
                     f"{sum((p.get('img_count') or 0) - (p.get('img_with_alt') or 0) for p in hits)}"
                     f" images without non-empty alt text.",
        ),
        owns=("img_count", "img_with_alt"),
    ),
    Rule(
        "generic_alt_text",
        when=lambda c: c.generic_alts,
        emit=lambda c, generic: _fact_issue(
            "Generic image alt text repeated across images", "On-Page", "warning",
            "Describe what each image shows. Where an image is decorative, leave alt empty "
            "rather than repeating the brand name or a placeholder.",
            "An alt that names the site rather than the picture gives a screen reader and "
            "an image crawler nothing to work with, however many images carry it.",
            # Only the pages that actually carry one of these values. Listing every crawled
            # page sent a developer to open files that were never affected, and made the
            # finding look site-wide when two templates were responsible.
            per_page={
                _short(pg.get("url")): ", ".join(
                    '"' + v + '"'
                    for v in sorted(set(pg.get("duplicate_alt_values") or []) & set(generic))[:4])
                for pg in c.pages
                if set(pg.get("duplicate_alt_values") or []) & set(generic)
            },
            evidence="Values repeated across images: "
                     + ", ".join('"' + v + '"' for v in generic[:6]),
        ),
    ),
    Rule(
        "thin_content",
        when=lambda c: [pg for pg in c.pages
                        if 0 < (pg.get("word_count") or 0) < THIN_CONTENT_WORDS],
        emit=lambda c, hits: _fact_issue(
            f"Thin content detected on {len(hits)} crawled pages", "Content", "warning",
            "Expand pages only where search intent needs more explanation, proof, FAQs, or examples.",
            "Pages with little substantive copy may not fully satisfy their target intent.",
            per_page={_short(pg.get("url")): f"{pg.get('word_count')} words" for pg in hits},
            evidence="Word counts measured from the served HTML.",
        ),
    ),
    Rule(
        "excessive_heading_depth",
        when=lambda c: [pg for pg in c.pages
                        if (pg.get("h5_count") or 0) + (pg.get("h6_count") or 0) >= 8],
        emit=lambda c, hits: _fact_issue(
            "Excessive H5/H6 heading depth on key pages", "On-Page", "warning",
            "Simplify the hierarchy to H1 → H2 → H3; use styled text for minor labels.",
            "Overly deep heading levels obscure the document's semantic structure.",
            per_page={_short(pg.get("url")):
                      f"{pg.get('h5_count') or 0} H5 + {pg.get('h6_count') or 0} H6"
                      for pg in hits},
            evidence="Combined H5/H6 elements counted in the served HTML.",
        ),
        owns=("h5_count", "h6_count"),
    ),
    Rule(
        "breadcrumbs_absent",
        when=lambda c: (lambda missing: missing
                        if missing and len(missing) >= max(1, len(c.non_home) // 2) else None)(
            [pg for pg in c.non_home if not pg.get("has_breadcrumb")]),
        emit=lambda c, hits: _fact_issue(
            f"Breadcrumb navigation absent on {len(hits)} sampled inner pages",
            "On-Page", "warning",
            "Add visible breadcrumbs to inner pages and mirror them with BreadcrumbList JSON-LD.",
            "Breadcrumbs clarify hierarchy for users and may enhance search-result paths.",
            per_page={_short(pg.get("url")): "no breadcrumb marker" for pg in hits},
            evidence=f"Live crawl found no breadcrumb marker on {len(hits)} inner pages.",
            facts=c.facts, schema_hint=True,
        ),
        owns=("has_breadcrumb",),
    ),
    Rule(
        "articles_without_dates",
        when=lambda c: [
            pg for pg in c.pages
            if any(part in (pg.get("url") or "").lower()
                   for part in ("/blog", "/article", "/news", "/insight"))
            and not pg.get("has_visible_date")
        ],
        emit=lambda c, hits: _fact_issue(
            f"Visible publication/update dates missing on {len(hits)} sampled "
            f"article{'' if len(hits) == 1 else 's'}",
            "Content", "critical",
            "Show Published and Last updated dates and align them with Article/BlogPosting JSON-LD.",
            "Readers and search engines need explicit freshness and authorship context.",
            per_page={_short(pg.get("url")): "no visible date" for pg in hits},
            evidence="No visible published/updated date marker was found in served article HTML.",
            facts=c.facts, schema_hint=True,
        ),
    ),
    Rule(
        "sitemap_lastmod_is_build_time",
        when=lambda c: bool(c.sm.get("lastmods_build_generated")
                            and (c.sm.get("url_count") or 0) > 1),
        emit=lambda c, _: _fact_issue(
            f"Sitemap lastmod dates are build timestamps, not edit dates "
            f"({c.sm.get('url_count')} URLs share {c.sm.get('lastmod_unique_count') or 0} value(s))",
            "Technical", "warning",
            "Emit each URL's actual content modification date from the CMS or source record. "
            "On Next.js, return real updatedAt values from app/sitemap.ts instead of letting "
            "the generator stamp new Date() as it writes each entry.",
            "Crawlers use lastmod to decide what to re-crawl. Dates that all move whenever the "
            "site is rebuilt tell them nothing changed meaningfully, so genuinely updated pages "
            "wait behind untouched ones.",
            pages=[_short(c.sm.get("url"))],
            evidence=(
                f"All {c.sm.get('url_count')} sitemap URLs carry a lastmod, but only "
                f"{c.sm.get('lastmod_unique_count') or 0} distinct value(s)"
                + (f" spanning {c.sm.get('lastmod_span_seconds'):.0f}s - one build run, "
                   f"not {c.sm.get('url_count')} edits"
                   if isinstance(c.sm.get("lastmod_span_seconds"), (int, float)) else "")
            ),
        ),
    ),
    # Which pages share the value, not just that some do. "Duplicate title tags found
    # across sampled pages" with the site's own domain as the only location leaves the
    # reader to diff eight pages by hand to find the two that clash - the crawl already
    # knows, so it is named here.
    Rule(
        "duplicate_values",
        when=lambda c: [
            (dupes, label, field) for dupes, label, field in (
                (c.facts.get("duplicate_titles") or [], "title tags", "title"),
                (c.facts.get("duplicate_descriptions") or [], "meta descriptions",
                 "meta_description"),
            ) if dupes
        ],
        emit=lambda c, groups: [_duplicate_value_issue(c, *g) for g in groups],
    ),
    Rule(
        "localbusiness_schema_missing",
        when=lambda c: bool((c.local.get("has_phone") or c.local.get("has_address_hint")
                             or c.contact.get("phone"))
                            and not c.local.get("has_localbusiness_schema")),
        emit=lambda c, _: _fact_issue(
            "LocalBusiness Schema \u2014 Missing or Unverified", "Local", "critical",
            "Add ProfessionalService / LocalBusiness JSON-LD on the homepage and contact page.",
            "Physical NAP signals exist on-site but LocalBusiness schema was not detected.",
            pages=[c.clean], schema_hint=True, facts=c.facts,
            evidence=("Place signals on the site: " + (", ".join(
                label for label, found in (
                    ("phone number", c.local.get("has_phone") or c.contact.get("phone")),
                    ("postal address", c.local.get("has_address_hint")
                     or c.contact.get("address_hint")),
                    ("map link", c.local.get("has_maps_link")),
                ) if found) or "contact details")
                + ". JSON-LD found: " + (", ".join(sorted(c.schema_types)[:8]) or "none")
                + " - no LocalBusiness or ProfessionalService among them."),
        ),
    ),
    # An outline that skips a level: H2 followed by H4 says the H4 belongs to a section that
    # was never opened. Counts cannot show this - a page that skips has the same six counts
    # as one that does not - and H3 and H4 were not examined at all, so only a missing H1 or
    # H2 was ever caught.
    Rule(
        "heading_levels_skipped",
        when=lambda c: [
            (pg, sorted({f"H{a}\u2192H{b}"
                         for a, b in zip(pg.get("heading_order") or [],
                                         (pg.get("heading_order") or [])[1:]) if b - a > 1}))
            for pg in c.pages
            if any(b - a > 1 for a, b in zip(pg.get("heading_order") or [],
                                             (pg.get("heading_order") or [])[1:]))
        ],
        emit=lambda c, skips: _fact_issue(
            f"Heading levels skipped on {len(skips)} page{'' if len(skips) == 1 else 's'}",
            "On-Page", "warning",
            "Step heading levels one at a time - an H2 section opens with an H3, not an H4. "
            "Where a level was skipped for the way it looks, keep the correct tag and style "
            "it instead.",
            "A skipped level puts a subsection under a heading that was never opened, so the "
            "document outline a crawler builds does not match the one a reader sees.",
            # The title counted 13 pages and the evidence named four, so nine of them had no
            # address anywhere in the report - the reader was told a number they could not
            # act on. The breakdown carries every page and says how many it hid.
            per_page={_short(pg.get("url")): ", ".join(j) for pg, j in skips},
        ),
        owns=("heading_order",),
    ),
    # Site-wide, deliberately. A blog post answering "what is user intent in SEO" does not
    # want a city in its title, so per-page this asks twenty pages to do something wrong to
    # nineteen of them. The contradiction it was fixing - a table recommending a geo modifier
    # on every row while the section reported no issue - belongs to the table, and is fixed
    # there: the recommendation stops once the site-wide check passes.
    Rule(
        "no_title_names_a_location",
        when=lambda c: bool(c.pages and c.serves_a_place
                            and not c.local.get("location_in_titles")),
        emit=lambda c, _: _fact_issue(
            "No page title names a location the business serves", "Keyword", "warning",
            "Add geo modifiers (e.g. country/city) to service and homepage titles where relevant.",
            "Location-qualified queries need on-page title signals.",
            # The titles as they stand, page by page. Named only as a site-wide fault, this
            # left a developer to open every page and work out which titles were meant - and
            # gave no way to check the call, since the place the site serves is what makes
            # the finding apply at all.
            per_page={_short(pg.get("url")): f'title reads "{(pg.get("title") or "")[:60]}"'
                      for pg in c.pages
                      if pg.get("title")
                      and str(pg.get("url")) not in {str(u) for u in
                                                     (c.local.get("titles_with_location") or [])}},
            evidence="Place signals found on the site: " + (", ".join(
                label for label, found in (
                    ("phone number", c.local.get("has_phone") or c.contact.get("phone")),
                    ("postal address", c.local.get("has_address_hint")
                     or c.contact.get("address_hint")),
                    ("map link", c.local.get("has_maps_link")),
                    ("LocalBusiness schema", c.local.get("has_localbusiness_schema")),
                ) if found
            ) or "contact details") + ". Places the site names for itself: " + (
                ", ".join(c.local.get("places_served") or []) or "none declared"
            ) + ".",
        ),
    ),
    # Client-side rendering is how every App Router site works - server shell, hydration,
    # client render - so the split on its own is not a fault, and calling it one warns every
    # modern site about its own architecture. It only matters when the server sends so little
    # that a crawler which does not execute JS has nothing to work with. All three have to
    # hold: almost no server copy, a large hydrated payload, and no H1 in the markup. Short
    # of that it is recorded as an observation, not a warning.
    Rule(
        "server_rendered_content_starved",
        when=lambda c: [
            pg for pg in c.pages
            if isinstance(pg.get("server_rendered_word_count"), int)
            and isinstance(pg.get("client_rendered_word_count"), int)
            and pg["client_rendered_word_count"] > pg["server_rendered_word_count"]
            # Every starved page is worth naming; the harmless split is noted once, for the
            # entry page, rather than repeated for all twenty.
            and (_is_starved(pg) or pg is c.pages[0])
        ],
        emit=lambda c, hits: [_client_rendering_issue(pg) for pg in hits],
    ),
    Rule(
        "lcp_is_a_text_block",
        when=lambda c: bool(c.lcp_is_text and (c.psi or {}).get("lcp")),
        emit=lambda c, _: _fact_issue(
            "Largest Contentful Paint is a text block, not an image", "Performance", "info",
            "Prioritise the font and CSS that block this text from painting - preloading "
            "images will not move this metric.",
            "Knowing which element owns the LCP decides where the work goes; optimising the "
            "hero image cannot speed up a paint that belongs to a paragraph.",
            pages=[_short(c.pages[0].get("url"))] if c.pages else [],
            evidence="PageSpeed reports the LCP element as "
                     + str((c.psi or {}).get("lcp_element", {}).get("snippet")
                           or (c.psi or {}).get("lcp_element", {}).get("selector")) + ".",
            coverage_note=True,
        ),
    ),
    Rule(
        "hero_image_not_preloaded",
        when=lambda c: (c.hero_page
                        if c.hero_page and not c.hero_page.get("hero_preloaded") else None),
        emit=lambda c, home: _hero_preload_issue(c, home),
    ),
    Rule(
        "hero_image_lazy_loaded",
        when=lambda c: (c.hero_page
                        if c.hero_page and c.hero_page["hero_image"].get("lazy") else None),
        emit=lambda c, home: _fact_issue(
            f'Hero image {_hero_path(home)} carries loading="lazy"', "Performance", "critical",
            'Remove loading="lazy" from the hero image; lazy-load only below-the-fold images.',
            "Lazy-loading the largest above-the-fold image defers the paint that LCP "
            "measures, which delays the metric by the length of one extra round trip.",
            pages=[_short(home.get("url"))],
            evidence=f'The first non-icon image on the page, {_hero_path(home)}, has '
                     f'loading="lazy".',
        ),
    ),
    Rule(
        "images_without_dimensions",
        when=lambda c: c.unsized_images > 2,
        emit=lambda c, _: _fact_issue(
            f"{c.unsized_images} images served without explicit width/height",
            "Performance", "warning",
            ("Render images through next/image, which writes the intrinsic dimensions for you."
             if (c.facts.get("tech_stack") or "").lower().startswith("next")
             else "Set width and height attributes on every <img> so the box is reserved "
                  "before load."),
            "Without dimensions the browser cannot reserve space, so surrounding content "
            "moves when each image arrives - the layout shift CLS measures.",
            # A PageSpeed run measures one URL, so its number belongs to that URL alone -
            # spreading it over every crawled page would put a count on pages the run never
            # opened. The crawl figure is a per-page tally and is reported as one.
            per_page=(
                {_short(c.url): f"{c.unsized_images} image(s) flagged by PageSpeed"}
                if (c.psi or {}).get("unsized_images") is not None else
                {_short(pg.get("url")): f"{pg.get('images_without_dimensions')} image(s)"
                 for pg in c.pages if (pg.get("images_without_dimensions") or 0) > 0}
            ),
            evidence=(f"PageSpeed's unsized-images audit flags {c.unsized_images} image(s) as "
                      f"causing layout shift on the audited URL."
                      if (c.psi or {}).get("unsized_images") is not None else
                      f"{c.unsized_images} <img> tag(s) across {len(c.pages)} crawled page(s) "
                      f"lack both width and height attributes (not confirmed against a "
                      f"PageSpeed run)."),
        ),
    ),
    # Off-page / competitor honesty markers - never invent DA or review counts.
    Rule(
        "offpage_not_measured",
        when=lambda c: True,
        emit=lambda c, _: _fact_issue(
            "Off-page authority (DA / backlinks) not measured in this crawl", "Off-Page", "info",
            "Connect Ahrefs, Moz, or similar for referring domains and domain authority.",
            "This audit covers crawl + PageSpeed only; link equity was not queried.",
            pages=[c.clean], coverage_note=True,
        ),
    ),
    Rule(
        "breadcrumblist_schema_missing",
        when=lambda c: "BreadcrumbList" not in c.schema_types,
        emit=lambda c, _: _fact_issue(
            "BreadcrumbList schema \u2014 Missing", "Schema", "warning",
            "Add visible breadcrumbs and BreadcrumbList JSON-LD on non-homepage URLs.",
            "Breadcrumbs enable rich results and clearer site hierarchy.",
            pages=[c.clean], schema_hint=True, facts=c.facts,
            evidence=("JSON-LD found across crawled pages: "
                      + (", ".join(sorted(c.schema_types)[:8]) or "none")
                      + " - no BreadcrumbList among them."),
        ),
    ),
]


def _detect_fact_issues(url: str, clean: str, pages: list[dict], sm: dict, rb: dict,
                        psi: dict | None, facts: dict) -> list[dict]:
    """Findings read straight off the crawl - the half of the report a model never writes.

    Split out of build_seo_audit_bundle, which had grown to 1,095 lines and fifty branches
    doing five separate jobs. This is the detector stage: it observes, and decides nothing
    about scoring or presentation. Every finding here names a value that was measured, which
    is why these are the ones the report is allowed to grade a site on.
    """
    ctx = RuleContext(url, clean, pages, sm, rb, psi, facts)
    # Declared rules first, in registry order; the checks still written procedurally below
    # follow. Rules migrate from the top down, so the order the reader sees never changes.
    fact_issues: list[dict] = []
    for _rule in FACT_RULES:
        _hits = _rule.when(ctx)
        if not _hits:
            continue
        _made = _rule.emit(ctx, _hits)
        fact_issues.extend(_made if isinstance(_made, list) else [_made])
    return fact_issues


def _score_categories(pages: list[dict], n: int, sm: dict, rb: dict, psi: dict | None,
                      canon_ok: bool, url: str, facts: dict, enriched: list[dict]) -> dict:
    """Turn observations into numbers: a starting score per category, then the penalties.

    The scoring stage of the pipeline. It reads findings and facts and returns scores - it
    never decides what a finding IS, and never renders anything. `bases` and `base_parts`
    travel with the scores because a number the reader cannot trace back to its inputs is
    one they can only trust or dismiss.
    """
    tech_base = (
        (25 if url.lower().startswith("https") else 0)
        + (25 if rb.get("exists") else 0)
        + (25 if sm.get("reachable") else 0)
        + (25 if canon_ok else 0)
    )
    if pages:
        meta_cov = sum(1 for p in pages if p.get("meta_description")) / n
        title_cov = sum(1 for p in pages if p.get("title")) / n
        h1_ok = sum(1 for p in pages if (p.get("h1_count") or 0) == 1) / n
        onpage_base = _pct(meta_cov * 0.4 + title_cov * 0.35 + h1_ok * 0.25)
    else:
        onpage_base = 40
    words = [p.get("word_count") or 0 for p in pages]
    avg_w = round(sum(words) / n) if pages else 0
    content_base = CONTENT_BASE_BY_BAND[-1]
    for _band, _score in zip(CONTENT_DEPTH_BANDS, CONTENT_BASE_BY_BAND):
        if avg_w >= _band:
            content_base = _score
            break
    if any(0 < w < THIN_CONTENT_WORDS for w in words):
        content_base = min(content_base, CONTENT_BASE_WITH_THIN_PAGE)

    types_union = set()
    for p in pages:
        types_union |= set(p.get("jsonld_types") or [])
    schema_hits = sum(1 for t in (
        "Organization", "LocalBusiness", "ProfessionalService", "WebSite",
        "Article", "BlogPosting", "FAQPage", "BreadcrumbList",
    ) if t in types_union)
    schema_base = min(100, 20 + schema_hits * 12) if pages else 30
    if not types_union:
        schema_base = 25

    perf_base = int(psi.get("performance_score")) if psi and isinstance(
        psi.get("performance_score"), (int, float)
    ) else None
    og_ok = sum(1 for p in pages if p.get("og_title") or p.get("og_image"))
    tw_ok = sum(1 for p in pages if p.get("twitter_card"))
    social_base = _pct(((og_ok / n) * 0.6 + (tw_ok / n) * 0.4)) if pages else 35

    # Off-page SEO is inbound authority: referring domains and the trust they carry. A
    # crawl sees none of that - it can only count links pointing OUT, which say nothing
    # about who links in. Scoring the category from outbound links produced a confident
    # 52/100 for something the report states two lines later it did not measure, and that
    # invented number averaged into the site's overall grade. It is unmeasured until a
    # backlink tool is connected; the outbound count stays as an observation.
    ext = sum(p.get("external_links") or 0 for p in pages)
    offpage_base = None

    local = facts.get("local_signals") or {}
    local_base = (
        (20 if local.get("has_phone") else 0)
        + (15 if local.get("has_email") else 0)
        + (20 if local.get("has_address_hint") else 0)
        + (15 if local.get("has_maps_link") else 0)
        + (30 if local.get("has_localbusiness_schema") else 0)
    )
    # A site with no phone, no address, no map, no LocalBusiness schema and no geo in any
    # title is not a local business, and scoring it 40/100 for Local SEO reads as a failing
    # grade on something it never set out to do - then recommends adding a city to the
    # titles of a global SaaS product. Not applicable is the honest verdict, and it is a
    # fact about the site rather than a judgement about its market.
    # An email address is not a local signal. Every business on the internet publishes one,
    # including software sold in a hundred countries from no address at all - and one
    # jason@basecamp.com in a footer was enough to pull a global SaaS product back into this
    # section and grade it 15/100, "Critical Gap", with local-pack advice underneath. What
    # marks a business as serving a PLACE is a place: an address, a map, a phone, a
    # LocalBusiness declaration, or a location it puts in its own titles.
    local_signals_absent = not any((
        local.get("has_phone"), local.get("has_address_hint"),
        local.get("has_maps_link"), local.get("has_localbusiness_schema"),
        local.get("location_in_titles"),
    ))
    if local_signals_absent:
        local_base = None

    loc_titles = 1 if local.get("location_in_titles") else 0
    keyword_base = 45 + loc_titles * 20 + (10 if avg_w >= DEPTH_CREDIT_WORDS else 0)

    # Competitor section scores our readiness vs best-practice checklist (no fake rivals).
    bp_checks = [
        bool(pages and all(p.get("title") for p in pages)),
        bool(types_union),
        bool(og_ok),
        bool(local.get("location_in_titles")),
        bool(perf_base is None or perf_base >= PERF_SCORE_PASSABLE),
        "BreadcrumbList" in types_union,
    ]
    competitor_base = _pct(sum(1 for c in bp_checks if c) / max(1, len(bp_checks)))

    # What set each starting score, before any issue took points off it.
    #
    # Three sections came back reading "Content SEO 82/100" and "No issue detected in the
    # sampled evidence" - a number, a clean bill of health, and eighteen missing points with
    # nothing anywhere on the page to attribute them to. The reader can only trust it or
    # dismiss it. The bases are formulas over crawl facts, and some carry a ceiling on
    # purpose (content depth alone never earns full marks), so the inputs are recorded here
    # and shown, rather than the arithmetic starting from a number nobody can source.
    base_parts: dict[str, list[dict]] = {
        "technical": [
            {"label": "HTTPS", "detail": "yes" if url.lower().startswith("https") else "no",
             "points": 25 if url.lower().startswith("https") else 0},
            {"label": "robots.txt reachable", "detail": "yes" if rb.get("exists") else "no",
             "points": 25 if rb.get("exists") else 0},
            {"label": "XML sitemap reachable", "detail": "yes" if sm.get("reachable") else "no",
             "points": 25 if sm.get("reachable") else 0},
            {"label": "Canonical host consistent", "detail": "yes" if canon_ok else "no",
             "points": 25 if canon_ok else 0},
        ],
        "content": [
            {"label": "Average words per crawled page", "detail": f"{avg_w:,}"},
            {"label": "Depth band reached",
             "detail": ("800+ words - the highest band, which caps at 82: depth alone is "
                        "not content quality" if avg_w >= CONTENT_DEPTH_BANDS[0] else
                        f"{CONTENT_DEPTH_BANDS[1]}+ words" if avg_w >= CONTENT_DEPTH_BANDS[1] else
                        f"{CONTENT_DEPTH_BANDS[2]}+ words" if avg_w >= CONTENT_DEPTH_BANDS[2]
                        else f"under {CONTENT_DEPTH_BANDS[2]} words")},
        ],
        "schema": [
            {"label": "Core schema types found",
             "detail": f"{schema_hits} of 8 (Organization, LocalBusiness, ProfessionalService, "
                       f"WebSite, Article, BlogPosting, FAQPage, BreadcrumbList)"},
        ],
        "keyword": [
            {"label": "Crawl baseline",
             "detail": "45 starting points once pages were crawled", "points": 45},
            {"label": "Location modifier in any crawled title",
             "detail": "yes" if loc_titles else "no", "points": loc_titles * 20},
            {"label": "Average page depth 400+ words",
             "detail": "yes" if avg_w >= DEPTH_CREDIT_WORDS else "no",
             "points": 10 if avg_w >= DEPTH_CREDIT_WORDS else 0},
            # Formula tops out at 75 without rank data. Leaving the last 25 unnamed made
            # "Keyword Targeting 75/100" sit beside "No issue detected" with nothing to
            # attribute the missing points to.
            {"label": "Keyword rank / intent match",
             "detail": "not measured in this audit (needs Search Console or a named "
                       "target keyword) — remaining points unavailable",
             "points": 0},
        ],
        "competitor": [
            {"label": label, "detail": "pass" if ok else "fail"}
            for label, ok in zip(
                ("Every crawled page has a title", "Structured data present",
                 "Open Graph coverage", "Location modifier in titles",
                 "Mobile performance 75+ or unmeasured", "BreadcrumbList schema"),
                bp_checks,
            )
        ],
    }
    if pages:
        base_parts["onpage"] = [
            {"label": "Pages with a meta description", "detail": f"{round(meta_cov * 100)}%"},
            {"label": "Pages with a title", "detail": f"{round(title_cov * 100)}%"},
            {"label": "Pages with exactly one H1", "detail": f"{round(h1_ok * 100)}%"},
        ]
        base_parts["social"] = [
            {"label": "Pages with og:title or og:image", "detail": f"{og_ok} of {n}"},
            {"label": "Pages with twitter:card", "detail": f"{tw_ok} of {n}"},
        ]
    if local_base is not None:
        base_parts["local"] = [
            {"label": label, "detail": "found" if found else "not found",
             "points": pts if found else 0}
            for label, found, pts in (
                ("Phone number", local.get("has_phone"), 20),
                ("Email address", local.get("has_email"), 15),
                ("Postal address", local.get("has_address_hint"), 20),
                ("Map link", local.get("has_maps_link"), 15),
                ("LocalBusiness schema", local.get("has_localbusiness_schema"), 30),
            )
        ]
    if perf_base is not None:
        base_parts["performance"] = [
            {"label": "Lighthouse performance score (mobile)", "detail": f"{perf_base}/100"},
        ]

    by_cat = {
        "technical": [e for e in enriched if e.get("category_id") == "technical"],
        "onpage": [e for e in enriched if e.get("category_id") == "onpage"],
        "content": [e for e in enriched if e.get("category_id") == "content"],
        "schema": [e for e in enriched if e.get("category_id") == "schema"],
        "social": [e for e in enriched if e.get("category_id") == "social"],
        "offpage": [e for e in enriched if e.get("category_id") == "offpage"],
        "performance": [e for e in enriched if e.get("category_id") == "performance"],
        "local": [e for e in enriched if e.get("category_id") == "local"],
        "keyword": [e for e in enriched if e.get("category_id") == "keyword"],
        "competitor": [e for e in enriched if e.get("category_id") == "competitor"],
    }
    tech_score = _apply_penalties(tech_base, by_cat["technical"])
    onpage_score = _apply_penalties(onpage_base, by_cat["onpage"])
    content_score = _apply_penalties(content_base, by_cat["content"])
    if any(0 < w < THIN_CONTENT_WORDS for w in words):
        content_score = min(content_score, 60)
    schema_score = _apply_penalties(schema_base, by_cat["schema"])
    social_score = _apply_penalties(social_base, by_cat["social"])
    offpage_score = (
        _apply_penalties(offpage_base, by_cat["offpage"]) if offpage_base is not None else None
    )
    perf_score = (
        _apply_penalties(perf_base, by_cat["performance"]) if perf_base is not None else None
    )
    local_score = (
        _apply_penalties(local_base, by_cat["local"]) if local_base is not None else None
    )
    keyword_score = _apply_penalties(keyword_base, by_cat["keyword"])
    competitor_score = _apply_penalties(competitor_base, by_cat["competitor"])

    scores: list[dict] = []

    def add_score(label: str, val: Any) -> None:
        if isinstance(val, (int, float)):
            scores.append({"label": label, "value": int(val), "status": _score_label(int(val))})

    add_score("Technical SEO", tech_score)
    add_score("On-Page SEO", onpage_score)
    add_score("Content SEO", content_score)
    add_score("Schema / Structured Data", schema_score)
    add_score("Open Graph / Social", social_score)
    add_score("Off-Page SEO", offpage_score)
    # No PageSpeed run means User Experience was not assessed. It used to be scored 50
    # anyway, which both stated an assessment nobody made and pulled the overall average
    # toward it - so a site whose PSI call merely timed out looked measurably worse.
    add_score("User Experience", perf_score)
    add_score("Local SEO", local_score)
    add_score("Keyword Targeting", keyword_score)
    # Named for what it measures. "vs. Competitors" promised a comparison the section
    # never makes - it scores this site against crawlable SEO hygiene, with no competitor
    # fetched, and the report says so in its own subtitle.
    add_score("SEO Best-Practice Readiness", competitor_score)

    # Overall = average of Monday category scores (not inflated Lighthouse SEO/A11y chips).
    overall = round(sum(s["value"] for s in scores) / len(scores)) if scores else 0

    return {
        "scores": scores,
        "overall": overall,
        "bases": {"technical": tech_base, "onpage": onpage_base, "content": content_base,
                  "schema": schema_base, "social": social_base, "offpage": offpage_base,
                  "performance": perf_base, "local": local_base, "keyword": keyword_base,
                  "competitor": competitor_base},
        "base_parts": base_parts,
        "avg_w": avg_w,
        "local_signals": local,
        "by_category": {"technical": tech_score, "onpage": onpage_score,
                        "content": content_score, "schema": schema_score,
                        "social": social_score, "offpage": offpage_score,
                        "performance": perf_score, "local": local_score,
                        "keyword": keyword_score, "competitor": competitor_score},
    }


def _enrich_llm_issues(url: str, clean: str, pages: list[dict], psi: dict | None,
                       issues: list | None, facts: dict) -> list[dict]:
    """The audit model's findings, normalised into the shape the rest of the report uses.

    Category, severity and priority are regularised here, the pages each finding actually
    occurs on are located from the crawl's own signals, and anything restating a
    measurement the deterministic rows already own is dropped before it can be reported
    twice in different words.
    """
    # A PageSpeed row is a measurement, and says so: it is what separates a finding the
    # score may move on from one the model wrote (see _scoring).
    psi_rows = [{**row, "measured": True} for row in _psi_issue_rows(psi)]
    raw_issues = _drop_metrics_owned_by(psi_rows, list(issues or [])) + psi_rows
    enriched: list[dict] = []
    for i, raw in enumerate(raw_issues):
        sev = (raw.get("severity") or "info").lower()
        title = _strip_leaked_fields(raw.get("issue") or raw.get("title") or "Issue")
        # Drop invented international targeting unless the crawl shows multi-locale signals.
        if _looks_like_invented_intl(title):
            multi = any(p.get("hreflang") for p in pages) or bool(facts.get("hreflang_found"))
            # Without evidence the site targets multiple locales, skip the claim.
            if not multi:
                continue
        cat_id = _normalize_issue_category(raw.get("category"), title)
        priority = {"critical": "P1", "warning": "P2", "info": "P3"}.get(sev, "P3")
        owner = {
            "technical": "Engineering",
            "onpage": "Content / SEO",
            "content": "Content",
            "schema": "Engineering / SEO",
            "performance": "Engineering",
            "social": "Marketing / Engineering",
            "offpage": "SEO / PR",
            "local": "SEO / Local",
            "keyword": "SEO",
            "competitor": "SEO / Strategy",
        }.get(cat_id, "SEO")
        schema = raw.get("schema_code")
        code_label = raw.get("code_label")
        if not schema:
            schema, code_label = _code_snippet_for(
                title, clean, cat_id, facts, facts.get("tech_stack"),
            )
        located_pages, located_evidence = _locate_issue(title, cat_id, pages, clean)
        enriched.append({
            "id": f"issue-{i + 1}",
            "measured": bool(raw.get("measured")),
            "title": title,
            "category": {
                "technical": "Technical", "onpage": "On-Page", "content": "Content",
                "schema": "Schema", "performance": "UX", "social": "Social",
                "offpage": "Off-Page", "local": "Local", "keyword": "Keyword",
                "competitor": "Competitors",
            }.get(cat_id, "SEO"),
            "category_id": cat_id,
            "severity": sev,
            "priority": priority,
            "status": _sev_status(sev),
            # What the score lost to this finding - nothing, unless it was measured.
            "score_impact": _penalty(sev) if raw.get("measured") else 0,
            "recommendation": raw.get("recommendation") or "",
            "impact": raw.get("impact") or "",
            "why_matters": raw.get("impact")
            or raw.get("recommendation")
            or "Affects how search engines understand and rank this site.",
            # Where the issue actually occurs, from the crawl's own per-page signals.
            # The audit's own evidence WINS when it said something specific - it often
            # cites exact measurements ("word counts: /=279") that are better than a page
            # list. Located evidence replaces only the boilerplate line, and otherwise
            # appends, so this can add detail but never removes any.
            "evidence": _merge_evidence(
                raw.get("evidence"), located_evidence, clean, len(pages)),
            # Whether anything was actually observed. A model finding that no crawl signal
            # could be matched to keeps its place in the report as an observation to check,
            # but it cannot be scored or scheduled: "Significant unused JavaScript (~300 ms)"
            # arrived rated CRITICAL, headed Quick Wins, and took 14 points off the User
            # Experience score - directly under a line saying it was not measured and should
            # be confirmed before anyone books work against it.
            "verified": not _is_placeholder_evidence(
                _merge_evidence(raw.get("evidence"), located_evidence, clean, len(pages))),
            "fix_steps": raw.get("fix_steps")
            or (_steps_from_recommendation(raw.get("recommendation")) if raw.get("recommendation") else [
                "Review and remediate based on crawl evidence."
            ]),
            "effort": _effort_for(sev),
            "affected_pages": located_pages or raw.get("affected_pages") or [clean],
            "schema_code": schema,
            "code_label": code_label,
            "owner": owner,
            "detected_by": {"name": "Reese", "role": "SEO Specialist"},
            "ready_for": owner,
        })

    return enriched


def _assemble_report(url: str, clean: str, host: str, pages: list[dict], n: int,
                     sm: dict, rb: dict, psi: dict | None, canon_ok: bool, facts: dict,
                     enriched: list[dict], _sc: dict, scores: list, overall: int,
                     avg_w: int, base_parts: dict) -> dict:
    """Everything the reader sees, built from findings and scores that are already decided.

    The presentation stage: summary lists, the ten category cards, the roadmap, the tables
    and the two report variants. It decides nothing about what is wrong with the site or
    what it is worth - by the time it runs, both questions are answered.
    """
    _graded = [e for e in enriched if e.get("verified", True)]
    critical = [e for e in _graded if e.get("severity") == "critical"]
    warnings = [e for e in _graded if e.get("severity") == "warning"]
    infos = [e for e in _graded if e.get("severity") == "info"]
    unverified = [e for e in enriched if not e.get("verified", True)]

    # The three summary lists answer "what should we do?", so they carry only site work.
    # Coverage notes stay in the full issue list, where disclosing the limit is the point -
    # and so do observations nothing was measured for, which cannot head a list of work
    # while their own card asks the reader to confirm them first.
    actionable = [e for e in enriched
                  if not e.get("coverage_note") and e.get("verified", True)]

    top_critical = critical[:5] or warnings[:5]
    strengths = _strengths(url, rb, sm, pages, psi)
    # Only genuine criticals. This used to fall back to the top warnings when a site had
    # none, which both mislabelled them and emptied the other two lists - every warning
    # was consumed here, leaving Quick Wins and Longer-Term Fixes with nothing to show.
    # A site with no critical issues should be told so.
    gaps = [e["title"] for e in critical[:7]
            if not e.get("coverage_note") and e.get("verified", True)]

    # A quick win is defined by EFFORT, so the list was padded to five with whatever came
    # next when the site had fewer - which put "Lighthouse 57/100, TBT 3,550 ms" under
    # "Quick Wins (This Week)" while it also sat in Critical Gaps. A founder who tries to
    # clear that list in a week loses the week. Short and true beats five and padded, and
    # something already named as a critical gap is not also a quick win.
    _gap_titles = set(gaps)
    quick_wins = sorted(
        [e for e in actionable
         if (e.get("effort") or "").startswith("Low") and e["title"] not in _gap_titles],
        key=lambda e: {"critical": 0, "warning": 1, "info": 2}.get(e.get("severity"), 3),
    )[:5]

    # Everything real that is left over. These are outstanding ISSUES, not wins - the
    # report used to head them "Long-Term Wins", which read as achievements.
    _shown = _gap_titles | {e["title"] for e in quick_wins}
    long_term = [
        e["title"] for e in actionable
        if e.get("severity") in ("critical", "warning") and e["title"] not in _shown
    ][:6]

    categories = _build_categories(
        url=url, pages=pages, rb=rb, sm=sm, psi=psi, canon_ok=canon_ok,
        enriched=enriched, avg_w=avg_w, n=n, facts=facts,
        scores_map=_sc["by_category"],
        # The starting values the penalties were subtracted from, so each score can show
        # its own arithmetic instead of arriving as a bare number.
        bases_map=_sc["bases"],
        base_parts_map=base_parts,
    )
    # Keep the header overall identical to the category-strip overall chip.
    overall = next(
        (c["score"] for c in categories if c.get("id") == "overall"),
        overall,
    )

    summary_blurb = (
        f"{clean} was audited live across {len(pages)} page(s). "
        f"Overall SEO health is {overall}/100 ({_score_label(overall)}). "
        f"{len(critical)} critical and {len(warnings)} warning issues need attention."
    )

    generated_at = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    meta = {
        "url": url,
        "host": clean,
        "pages_audited": len(pages),
        "audit_date": generated_at,
        "sitemap_urls": sm.get("url_count"),
        "tech_stack": facts.get("tech_stack"),
        "industry": facts.get("industry"),  # only if caller supplies — never invent
        "platform_hint": facts.get("tech_stack"),
        # Which pages this run actually opened. Every finding is a statement about these
        # URLs and no others, and without the list a developer cannot tell "no breadcrumbs
        # anywhere" from "no breadcrumbs on the seven pages we happened to sample" - nor
        # check whether the page they were about to fix was even looked at. "8 pages
        # audited" out of a 222-URL sitemap is a coverage figure the reader is entitled to.
        "crawled_pages": [_short(p.get("url")) for p in pages],
        "crawl_coverage": (
            f"{len(pages)} of {sm.get('url_count')} URLs in the sitemap"
            if sm.get("url_count") else f"{len(pages)} pages reached by crawling links"
        ),
    }

    tables = _build_deep_dive_tables(
        url=url, pages=pages, rb=rb, sm=sm, psi=psi, canon_ok=canon_ok,
        facts=facts, enriched=enriched,
    )
    roadmap = _build_roadmap(enriched)
    code_fixes = _build_code_fixes(enriched, clean, facts.get("tech_stack"))

    executive_preview = {
        "variant": "seo_executive",
        "title": f"SEO Executive Report — {clean}",
        "subtitle": (
            "10-section summary · verified strengths · priority findings · quick wins"
        ),
        "overall": overall,
        "overall_label": _score_label(overall),
        "grade": _score_grade(overall),
        "scores": scores,
        "categories": categories,
        "summary_blurb": summary_blurb,
        "counts": {
            "critical": len(critical),
            "warnings": len(warnings),
            "info": len(infos),
            # Counted separately so the header total still accounts for every card on the
            # page, without folding unmeasured observations into the severity tally.
            "unverified": len(unverified),
            "total": len(enriched),
        },
        "top_critical": [
            {"id": e["id"], "title": e["title"], "category": e["category"],
             "score_impact": e["score_impact"], "effort": e["effort"],
             "severity": e.get("severity")}
            for e in top_critical
        ],
        "quick_wins": [
            {"id": e["id"], "title": e["title"], "category": e["category"],
             "effort": e["effort"], "score_impact": e["score_impact"],
             "severity": e.get("severity")}
            for e in quick_wins
        ],
        "long_term_wins": long_term,
        # What the three highest-value fixes are worth, so the list can be acted on rather
        # than only read.
        "projected_wins": _projected_wins(
            categories,
            _sc["bases"],
            enriched),
        "strengths": strengths,
        "gaps": gaps,
        "meta": meta,
        "team": {
            "detected_by": {"name": "Reese", "role": "SEO Specialist"},
        },
        "deep_dive_available": True,
    }

    deep_dive_preview = {
        "variant": "seo_deep_dive",
        "title": f"{clean} — Deep-Dive SEO Audit",
        "subtitle": (
            "Comprehensive 10-Section Analysis · Technical · On-Page · Content · Schema · "
            "Off-Page · UX · Local · Keywords · Competitors"
        ),
        "overall": overall,
        "overall_label": f"Overall SEO Health: {_score_label(overall)}",
        "summary_blurb": summary_blurb,
        "scores": scores,
        "categories": categories,
        "issues": enriched,
        "action_plan": roadmap["flat"],
        "roadmap": roadmap,
        "tables": tables,
        "code_fixes": code_fixes,
        "counts": {
            "critical": len(critical),
            "warnings": len(warnings),
            "info": len(infos),
            # Counted separately so the header total still accounts for every card on the
            # page, without folding unmeasured observations into the severity tally.
            "unverified": len(unverified),
            "total": len(enriched),
        },
        "meta": meta,
        "team": executive_preview["team"],
    }

    executive_spec = {
        "report_variant": "seo_executive",
        "preview": executive_preview,
        "title": executive_preview["title"],
        "score": overall,
        "stats": [
            {"label": "Overall", "value": f"{overall}/100"},
            {"label": "Critical", "value": str(len(critical))},
            {"label": "Warnings", "value": str(len(warnings))},
            {"label": "Pages", "value": str(len(pages))},
        ],
    }
    advanced = _build_advanced_sections(pages)
    deep_dive_spec = {
        "report_variant": "seo_deep_dive",
        "preview": deep_dive_preview,
        "psi": psi,
        "issues": enriched,
        # Cannibalisation, heading gaps, the link graph and decay signals - computed from
        # the pages this audit already crawled, so they add real coverage at no API cost.
        "extra_sections": advanced,
        "title": deep_dive_preview["title"],
        "score": overall,
        "stats": [
            {"label": "Overall", "value": f"{overall}/100"},
            {"label": "Issues", "value": str(len(enriched))},
            {"label": "Critical", "value": str(len(critical))},
            {"label": "Pages", "value": str(len(pages))},
        ],
    }


    return {
        "categories": categories, "overall": overall, "meta": meta,
        "executive_preview": executive_preview, "deep_dive_preview": deep_dive_preview,
        "executive_spec": executive_spec, "deep_dive_spec": deep_dive_spec,
    }


def build_seo_audit_bundle(
    url: str,
    facts: dict,
    psi: dict | None,
    issues: list[dict],
) -> dict[str, Any]:
    """Return {scores, overall, pages, executive_preview, executive_spec, deep_dive_preview, deep_dive_spec}."""
    clean = _short(url).rstrip("/")
    host = _host(url)
    pages, seen = [], set()
    for p in facts.get("pages") or []:
        if p.get("status") == 200 and (p.get("url") or "") not in seen:
            seen.add(p.get("url") or "")
            pages.append(p)
    sm = facts.get("sitemap") or {}
    rb = facts.get("robots") or {}
    n = max(1, len(pages))

    canon_ok = True
    for p in pages[:1]:
        c = p.get("canonical") or ""
        ch = c.split("/")[2] if "://" in c else ""
        if ch and host and ch != host:
            canon_ok = False

    # Merge measured PSI opportunities with LLM findings, then normalize/dedupe.
    #
    # A Core Web Vital this module has already measured belongs to the row it produced.
    # Reported by both, the same metric appeared twice with different numbers - CLS as
    # "0.302" from the lab beside "0.19 for real users" - and for LCP the general dedupe
    # kept the model's lab figure and discarded the field-based critical, which is the one
    # that reflects what visitors get. Ownership is only claimed for metrics actually
    # measured this run; with no PageSpeed data the model's observation is all there is,
    # and it stands.
    enriched = _enrich_llm_issues(url, clean, pages, psi, issues, facts)

    # Fact-derived issues that LLM may have missed (honest crawl signals)
    fact_issues = _detect_fact_issues(url, clean, pages, sm, rb, psi, facts)

    # A fault the crawl measured is reported in the audit's own words. Where the model had
    # written about the same thing, its version stood and the measured one was dropped - so
    # the same fault was worded differently on every run, and whether it was one a later
    # audit could compare depended on whether the model happened to mention it.
    for fi in fact_issues:
        fi["category_id"] = _normalize_issue_category(fi.get("category"), fi.get("title") or "")
        key = (fi.get("title") or "").lower()
        twins = [e for e in enriched
                 if (t := (e.get("title") or "").lower()) and (key[:28] in t or t[:28] in key)]
        if any(e.get("measured") for e in twins):
            continue                      # a measurement already says it (PageSpeed)
        enriched = [e for e in enriched if not any(e is t for t in twins)]
        enriched.append(fi)

    enriched = _dedupe_issues(enriched)
    for idx, e in enumerate(enriched):
        e["id"] = f"issue-{idx + 1}"
        if "breadcrumb" in (e.get("title") or "").lower():
            # Navigation + BreadcrumbList are one remediation; keep one owner/card.
            e["category_id"] = "schema"
            e["category"] = "Schema"
        if not e.get("category_id"):
            e["category_id"] = _normalize_issue_category(e.get("category"), e.get("title") or "")

    # Category bases from crawl facts — then penalties from owned issues.
    _sc = _score_categories(pages, n, sm, rb, psi, canon_ok, url, facts, enriched)
    scores, overall = _sc["scores"], _sc["overall"]
    avg_w, local = _sc["avg_w"], _sc["local_signals"]
    base_parts = _sc["base_parts"]

    # Severity is a claim about something that was observed. An unverified model observation
    # counted as one of "2 critical" in the header, which is the first number a founder
    # repeats to their team - and it was a guess the report itself asked them to confirm.
    # Those findings stay in the report, under their own label, and out of the tally.
    _rep = _assemble_report(url, clean, host, pages, n, sm, rb, psi, canon_ok, facts,
                            enriched, _sc, scores, overall, avg_w, base_parts)
    overall = _rep["overall"]
    executive_preview = _rep["executive_preview"]
    deep_dive_preview = _rep["deep_dive_preview"]
    executive_spec = _rep["executive_spec"]
    deep_dive_spec = _rep["deep_dive_spec"]
    meta = _rep["meta"]
    bundle = {
        "overall": overall,
        "scores": scores,
        "pages": pages,
        "issues": enriched,
        "executive_preview": executive_preview,
        "deep_dive_preview": deep_dive_preview,
        "executive_spec": executive_spec,
        "deep_dive_spec": deep_dive_spec,
        "meta": meta,
    }
    violations = self_check(bundle)
    if violations:
        log.warning("SEO report self-check on %s: %s", clean, "; ".join(violations))
        _record_self_check(clean, violations)
    bundle["self_check"] = violations
    return bundle


#: Where failing runs accumulate. Not a log line - those are written and never read - and
#: not a database table, which would need a migration to answer a question we can answer
#: with a file.
_LEDGER = Path(__file__).resolve().parents[2] / "storage" / "self_check.jsonl"


def _record_self_check(host: str, violations: list[str]) -> None:
    """Append a failing run to the ledger, so the long tail reports itself.

    There are more sites than anyone can write a test for, and the useful question is not
    "does this site work" but "which SHAPE of site keeps breaking". A rule that fires on
    thirty different hosts in a week is a structure we have not handled - a sitemap index, a
    sitemap of PDFs, a locale redirect - and one fix covers every site built that way.
    Counting them is what turns real usage into the test suite we cannot write.
    """
    try:
        _LEDGER.parent.mkdir(parents=True, exist_ok=True)
        # The rule that fired, not the specific numbers, so violations group.
        rows = [{"at": datetime.now(timezone.utc).isoformat(), "host": host,
                 "rule": re.sub(r"['\"][^'\"]*['\"]|\d+", "", v).strip()[:90],
                 "detail": v[:200]}
                for v in violations]
        with _LEDGER.open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as e:                    # a ledger must never break an audit
        log.debug(f"self-check ledger write skipped: {e}")


def self_check(bundle: dict) -> list[str]:
    """Rules this report has to obey, whatever site it is about.

    Every bug in this file was found the same way: someone read a finished report and
    noticed it contradicting itself. That does not scale - there is always another site,
    and the next contradiction is on a site nobody thought to open. What DOES scale is
    checking the report against its own rules, on every run, so a broken one announces
    itself instead of waiting to be read.

    Each rule here is a bug that actually shipped. None of them looks at the site: they
    compare the report with itself.
    """
    out: list[str] = []
    issues = bundle.get("issues") or []
    preview = bundle.get("deep_dive_preview") or {}
    meta = preview.get("meta") or {}
    crawled = set(meta.get("crawled_pages") or [])
    pages_n = len(bundle.get("pages") or [])
    sitemap_n = (meta.get("sitemap_urls") or 0)

    # A title that counts pages has to be able to name that many.
    for i in issues:
        m = re.search(r"\bon (\d+)\s+(?:sampled\s+)?(?:inner\s+)?(?:crawled\s+)?pages?\b",
                      i.get("title") or "", re.I)
        if m and len(i.get("affected_pages") or []) < int(m.group(1)):
            out.append(f"'{i['title'][:60]}' counts {m.group(1)} pages but names "
                       f"{len(i.get('affected_pages') or [])}")

    # A finding may only point at pages this run actually opened. Compared without the
    # trailing slash, because "zavorik.com" and "zavorik.com/" are the same page written two
    # ways - a real inconsistency in the report, but not a page nobody visited.
    if crawled:
        # ...and without the scheme, for the same reason: a finding located from the crawl
        # names "https://site/pricing" where the page list says "site/pricing", and read as
        # two pages every audit with such a finding declared itself inconsistent.
        _key = lambda p: _short(str(p)).rstrip("/").lower()
        # The site itself is not a page reference: a site-wide disclosure ("off-page
        # authority not measured") is about the whole property, and where the entry URL
        # redirects - notion.so to /en-us, gov.uk to www.gov.uk - the bare host is not among
        # the crawled pages at all. Sitemap findings name the sitemap for the same reason.
        crawled_keys = {_key(p) for p in crawled} | {_key(meta.get("host") or "")}
        for i in issues:
            stray = [p for p in (i.get("affected_pages") or [])
                     if _key(p) not in crawled_keys and "sitemap" not in str(p).lower()]
            if stray:
                out.append(f"'{i['title'][:60]}' points at pages that were not crawled: "
                           f"{stray[:2]}")

    # An unmeasured observation cannot be graded or scheduled.
    unverified = [i for i in issues if not i.get("verified", True)]
    counts = preview.get("counts") or {}
    graded = [i for i in issues if i.get("verified", True)]
    if counts.get("critical") is not None and counts["critical"] != sum(
            1 for i in graded if i.get("severity") == "critical"):
        out.append("critical count does not match the graded findings")
    planned = {r.get("action") for tier in ("quick", "medium", "long")
               for r in ((preview.get("roadmap") or {}).get(tier) or [])}
    for i in unverified:
        if i.get("title") in planned:
            out.append(f"unmeasured finding scheduled as work: '{i['title'][:60]}'")

    # Coverage arithmetic that cannot be true. "7 of 6 URLs in the sitemap" is what a
    # sitemap INDEX produced: its six entries are other sitemaps, and read as pages the
    # audit crawled six XML files and graded the site on them.
    if sitemap_n and pages_n > sitemap_n:
        out.append(f"{pages_n} pages crawled from a sitemap of {sitemap_n} - the sitemap was "
                   f"not a list of pages")

    # An audit is about web pages. A sitemap, feed or document that reaches the page list
    # fails every on-page check by construction and drags the score down for it.
    not_a_page = [p for p in (bundle.get("pages") or [])
                  if str(p.get("url") or "").lower().rsplit("?", 1)[0]
                  .endswith((".xml", ".json", ".pdf", ".txt", ".rss"))]
    if not_a_page:
        out.append(f"{len(not_a_page)} audited 'page(s)' are not web pages: "
                   f"{[_short(p.get('url')) for p in not_a_page][:3]}")

    # A measured finding can always say what it saw.
    #
    # Now that every fact rule is a declaration in one registry, this is checkable rather
    # than a habit each rule kept or dropped on its own - which is how 7 of 23 came to fall
    # back on "Confirmed from live crawl facts in this audit run", a line that records a
    # crawl happened and names nothing it found. A coverage note is exempt: measuring
    # nothing is precisely what it is disclosing.
    for i in issues:
        if (i.get("measured") and not i.get("coverage_note")
                and _is_placeholder_evidence(i.get("evidence"))):
            out.append(f"'{i.get('title', '')[:50]}' was measured but states no measurement")

    # The impact a finding reports is the impact the score took. Each rule used to declare
    # its own number beside its severity while the score subtracted _penalty(severity), and
    # all 23 disagreed: "robots.txt missing or inaccessible" told the reader it cost 8
    # points while the score dropped 14.
    for i in issues:
        counts = i.get("measured") and not i.get("coverage_note")
        expected = _penalty(i.get("severity")) if counts else 0
        if i.get("score_impact") != expected:
            out.append(f"'{i.get('title', '')[:50]}' reports {i.get('score_impact')} "
                       f"points but the score moves {expected}")

    # A score below 100 has to be explainable - by a penalty or by its inputs.
    for c in preview.get("categories") or []:
        if c.get("id") == "overall" or c.get("score") is None:
            continue
        if int(c["score"]) < 100 and len(c.get("breakdown") or []) < 2:
            out.append(f"{c.get('name')} scores {c['score']} with nothing behind it")

    # One measurement, one finding.
    seen_vitals: dict[str, str] = {}
    for i in issues:
        blob = f"{i.get('title', '')} {i.get('evidence', '')}".lower()
        for vital, names in _VITAL_ALIASES.items():
            if any(n in (i.get("title") or "").lower() for n in names):
                if vital in seen_vitals:
                    out.append(f"{vital.upper()} reported twice: "
                               f"'{seen_vitals[vital][:40]}' and '{i['title'][:40]}'")
                seen_vitals[vital] = i.get("title") or ""
        del blob

    # A sample of one page from a sitemap of many means the sample failed, not that the
    # site has one page - which is how a 171-URL site was audited on its homepage alone.
    if sitemap_n > 5 and pages_n <= 1:
        out.append(f"only {pages_n} page(s) crawled from a {sitemap_n}-URL sitemap - "
                   f"the sample did not resolve")
    return out


# Page signals this module turns into findings itself. Handed to the model as well, they
# get reported twice in different words - the hero preload appeared as both "Hero image
# /homebgimg/herobg.webp is not preloaded" and "Hero image is not preloaded and not
# lazy-loaded (hero_preloaded = false, lazy = false)", and the unsized-image count landed
# in the same section as both "One image" and "127 images". Neither reader nor writer can
# tell which to believe, and the model's phrasing leaked raw field names into the report.
#: Page signals the deterministic rules report on, which the audit model therefore never
#: sees. A signal the model can see is one it will write its own finding about, in its own
#: words and often with its own number: shown img_count and img_with_alt it reported "6 out
#: of 19 images lack alt text" beside the measured "13 images missing descriptive alt text",
#: and shown title_length it reported "homepage title is only 8 characters long" beside
#: "title length outside 30-65 characters on 1 page". Two findings, one fault, and a reader
#: left to decide which number to believe.
#:
#: Derived from the registry rather than maintained beside it, so a rule added tomorrow
#: withholds what it reports without anyone remembering to update a second list. The few
#: below are signals no single rule owns outright - the hero pair is read by three, the
#: render split by one that reports it twice under different titles.
_AGENT_OWNED_PAGE_SIGNALS = tuple(sorted({
    "hero_image", "hero_preloaded", "images_without_dimensions",
    "lcp_element_measured", "has_visible_date",
    "server_rendered_word_count", "client_rendered_word_count", "client_rendered",
    # Reported twice otherwise, at two severities: 'Generic image alt text repeated across
    # images' (warning, measured) beside 'All 13 images have alt attributes, but the alt
    # text "nucleo analytics" is duplicated across multiple images' (info, model-written).
    # One fault, and the reader has to work out they are the same one.
    "duplicate_alt_values",
} | {signal for rule in FACT_RULES for signal in rule.owns}))


# An internal field name and its value, left in prose the founder reads: "(has_visible_date
# = false)", "(hero_preloaded = false, lazy = false)". Withholding the signal above is the
# real fix and removes the cause; this catches the leak for any field still in the JSON,
# because an instruction not to quote identifiers has now failed twice.
_BRACKETED = re.compile(r"\s*[(\[]([^()\[\]]*)[)\]]")
# Every clause inside must be `name = value`, and at least one name snake_case - the shape
# of a field dump, not of prose. "(target ≤2.5s)" and "(222 URLs share 2 value(s))" have no
# assignment and are left alone.
_ASSIGNMENT = re.compile(r"^\s*[a-z][a-z0-9_]*\s*[:=]\s*[^,]+\s*$", re.I)
_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")


def _strip_leaked_fields(text: str) -> str:
    """Remove `snake_case = value` fragments from text meant for a person."""
    if not text or "_" not in text:
        return text

    def drop(m: re.Match) -> str:
        inner = m.group(1)
        clauses = inner.split(",")
        if clauses and all(_ASSIGNMENT.match(c) for c in clauses) and _SNAKE.search(inner):
            return ""
        return m.group(0)

    cleaned = re.sub(r"\s{2,}", " ", _BRACKETED.sub(drop, text)).strip(" -–—,;")
    return cleaned or text


# The Core Web Vitals, by every name a finding is likely to call them. These are measured
# quantities with one correct value per run, so exactly one row may report each.
_VITAL_ALIASES = {
    "lcp": ("largest contentful paint", "lcp"),
    "cls": ("cumulative layout shift", "cls"),
    "inp": ("interaction to next paint", "inp"),
    "tbt": ("total blocking time", "tbt"),
}


def _drop_metrics_owned_by(owner_rows: list[dict], candidates: list[dict]) -> list[dict]:
    """Remove candidate findings about a metric one of `owner_rows` already reports."""
    def metrics_in(row: dict, *, deep: bool = False) -> set[str]:
        text = f"{row.get('issue') or row.get('title') or ''}".lower()
        if deep:
            # What a measured row OWNS is not only what its title says. The composite
            # PageSpeed row is titled "Lighthouse performance score 64/100" and carries
            # "LCP 20.2 s, CLS 0.035, TBT 0 ms" as its impact - reading the title alone, it
            # owned no vital at all, so the model's own "Mobile Largest Contentful Paint is
            # 20.2 seconds" survived beside it as a second, unmeasured finding about the
            # same number.
            text += " " + " ".join(str(row.get(k) or "").lower()
                                   for k in ("impact", "evidence", "recommendation"))
        return {m for m, names in _VITAL_ALIASES.items() if any(n in text for n in names)}

    owned: set[str] = set()
    for row in owner_rows:
        owned |= metrics_in(row, deep=True)
    if not owned:
        return candidates
    return [c for c in candidates if not (metrics_in(c) & owned)]


def facts_for_model(facts: dict) -> dict:
    """The crawl facts minus the signals this module already reports on its own.

    Everything here still reaches the reader - through a deterministic finding that names
    the observed value and cannot drift. What the model gets is the material it is better
    at: the things that need judgement rather than a threshold.
    """
    out = dict(facts)
    if out.get("pages"):
        out["pages"] = [
            {k: v for k, v in p.items() if k not in _AGENT_OWNED_PAGE_SIGNALS}
            for p in out["pages"]
        ]
    return out


def reconcile_with_measurement(facts: dict, psi: dict | None) -> dict:
    """Strike crawl heuristics that a real measurement has overruled.

    The crawl can only nominate a hero image and count tags missing width/height. Both are
    guesses about things Lighthouse measures directly, and on a live site both were wrong:
    the LCP belonged to a paragraph, and images sized in CSS shift no layout. Left in the
    facts they are not inert - whoever reads them next reports them. That is how one
    section ended up advising a hero preload directly above a note saying the LCP is text.

    So the correction happens once, at the source, and everything downstream - the model's
    prompt and the deterministic findings alike - sees a single reconciled set of facts.
    Nothing is silently deleted: each overruled signal is replaced by what was measured, so
    the reason it is absent stays legible.
    """
    if not psi:
        return facts
    out = dict(facts)
    pages = [dict(p) for p in (out.get("pages") or [])]

    el = psi.get("lcp_element") or {}
    if el and not el.get("is_image"):
        for p in pages:
            if p.pop("hero_preloaded", None) is not None or p.get("hero_image"):
                p["lcp_element_measured"] = (
                    f"Not an image - PageSpeed measured the LCP as "
                    f"{el.get('snippet') or el.get('selector')}. Preloading the hero image "
                    f"cannot improve this page's LCP."
                )
                p.pop("hero_image", None)

    measured_unsized = psi.get("unsized_images")
    if measured_unsized is not None:
        for p in pages:
            p.pop("images_without_dimensions", None)
        out["unsized_images_measured"] = (
            f"{measured_unsized} - PageSpeed's unsized-images audit, which counts only "
            f"images that actually shift layout (dimensions set in CSS pass)."
        )
    if pages:
        out["pages"] = pages
    return out


def _fact_issue(
    title: str, category: str, severity: str, recommendation: str, why: str,
    *, pages: list[str] | None = None, schema_hint: bool = False,
    evidence: str | None = None, facts: dict | None = None,
    coverage_note: bool = False, per_page: dict[str, str] | None = None,
) -> dict:
    # A finding that counts something across the site has to say where the count came from.
    # "61 images served without explicit width/height" listed six URLs and left the split
    # between them unknown, so a developer could not tell whether one template was
    # responsible or every page carried a few - and had to re-crawl to find out. Passing the
    # per-page measurement writes it into the evidence for every such finding at once,
    # instead of each one deciding for itself whether to mention it.
    if per_page:
        pages = pages or list(per_page)
        breakdown = "; ".join(f"{u} - {v}" for u, v in list(per_page.items())[:8])
        if len(per_page) > 8:
            breakdown += f"; +{len(per_page) - 8} more"
        evidence = f"{evidence.rstrip('. ')}. Per page: {breakdown}" if evidence else \
                   f"Per page: {breakdown}"
    pages = pages or []
    cat_id = _normalize_issue_category(category, title)
    host = _host(str(pages[0])) if pages else "example.com"
    schema, code_label = None, None
    if schema_hint:
        schema, code_label = _code_snippet_for(
            title, host, cat_id, facts, (facts or {}).get("tech_stack"),
        )
    elif cat_id in ("schema", "local", "social"):
        schema, code_label = _code_snippet_for(
            title, host, cat_id, facts, (facts or {}).get("tech_stack"),
        )
    return {
        "id": f"fact-{sum(ord(c) for c in title) % 10_000}",
        "title": title,
        "category": category,
        "category_id": _normalize_issue_category(category, title),
        "severity": severity,
        "status": _sev_status(severity),
        # What the score ACTUALLY lost, not a second opinion about it.
        #
        # Each rule declared score_hit alongside its severity, and the score then
        # subtracted _penalty(severity) instead - 14/7/3. All 23 rules disagreed with
        # themselves: "robots.txt missing or inaccessible" told the reader it cost 8
        # points while the score dropped 14, and the breakdown that shows the
        # arithmetic was reading the other dial.
        # A coverage note is not site work, so it costs the site nothing.
        #
        # "Content is mostly client-rendered" says in its own text that no action is needed
        # - it is how a streaming framework works - and "the LCP element is a paragraph" is
        # a diagnostic telling you where to look, not something that went wrong. Both
        # declared a zero cost and were charged three points anyway, because the number a
        # rule declared and the number the score subtracted were different dials. They were
        # already flagged coverage_note, which kept them off the roadmap; keeping them off
        # the score too is the same statement carried through.
        "score_impact": 0 if coverage_note else _penalty(severity),
        "recommendation": recommendation,
        "impact": why,
        "why_matters": why,
        "evidence": evidence or "Confirmed from live crawl facts in this audit run.",
        "fix_steps": _steps_from_recommendation(recommendation),
        # Sized by how many DIFFERENT changes there are, not by how many pages report the
        # problem. Where every affected page shows the same measurement the fault lives in
        # one template and is edited once, however many pages inherit it.
        "effort": _effort_for(
            severity, cat_id,
            len(set(per_page.values())) if per_page else len(pages),
        ),
        "affected_pages": pages,
        # A record of what this audit did NOT examine, rather than something wrong with the
        # site. It stays in the issue list so the limit is disclosed, but it is not site
        # work: left untagged, "Off-page authority not measured in this crawl" sorted into
        # Quick Wins as the single thing to do this week.
        "coverage_note": coverage_note,
        # Read off the crawl, so there is always something behind it.
        "verified": True,
        "schema_code": schema,
        "code_label": code_label,
        "detected_by": {"name": "Reese", "role": "SEO Specialist"},
        "ready_for": "Development / Engineering",
        # Read off the crawl rather than written by the model, so the wording is the same
        # every run. Only these can be compared between audits: a model-authored finding
        # comes back phrased differently each time ("The homepage lacks BreadcrumbList
        # structured data" then "Missing BreadcrumbList structured data"), which a diff
        # reads as one fixed and another appearing.
        "measured": True,
    }


def _strengths(url: str, rb: dict, sm: dict, pages: list, psi: dict | None) -> list[str]:
    out = []
    if url.lower().startswith("https"):
        out.append("HTTPS enabled")
    if sm.get("reachable"):
        out.append(f"XML sitemap reachable ({sm.get('url_count') or '?'} URLs)")
    if rb.get("exists"):
        out.append("robots.txt present")
    if pages and all(p.get("title") for p in pages):
        out.append("Unique title tags on crawled pages")
    if psi and (psi.get("accessibility_score") or 0) >= PERF_SCORE_GOOD:
        out.append("Strong accessibility score")
    if psi and (psi.get("seo_score") or 0) >= PERF_SCORE_GOOD:
        out.append("Strong Lighthouse SEO score")
    return out[:7]


def _normalize_issue_category(raw_category: str | None, title: str) -> str:
    """Map an issue to exactly ONE Monday 10-section category."""
    blob = f"{raw_category or ''} {title or ''}".lower()

    def has(*keys: str) -> bool:
        return any(k in blob for k in keys)

    if has("lcp", "cls", "cwv", "core web vital", "pagespeed", "unused css",
           "unused javascript", "unused js", "performance score", "tbt", "fcp", "ttfb",
           "largest contentful", "bounce", "page load"):
        return "performance"
    if has("open graph", "og:", "twitter card", "twitter:", "social meta", "og image"):
        return "social"
    if has("backlink", "domain authority", "referring domain", "off-page", "off page",
           "guest post", "trustpilot", "clutch", "editorial list"):
        return "offpage"
    if has("google business", "gbp", "localbusiness", "local seo", "nap ", "nap consistency",
           "location page", "maps ranking", "local pack"):
        return "local"
    if has("keyword gap", "target keyword", "location modifier", "search volume",
           "keyword targeting", "missing keyword"):
        return "keyword"
    if has("competitor", "vs.", "competitive gap", "competitive advantage"):
        return "competitor"
    if has("title tag", "meta description", "h1", "heading hierarchy", "alt text",
           "alt attribute", "on-page", "on page"):
        return "onpage"
    if has("thin content", "word count", "duplicate content", "cannibal",
           "author", "byline", "blog post", "publication date", "citation", "pillar"):
        return "content"
    if has("faqpage", "howto", "structured data", "schema", "json-ld", "jsonld",
           "breadcrumblist", "organization schema", "article schema", "blogposting"):
        return "schema"
    if has("breadcrumb navigation", "breadcrumb"):
        # Visible nav → on-page; schema-only wording already caught above.
        return "onpage" if "schema" not in blob and "json" not in blob else "schema"
    if has("faqpage", "howto", "ai search", "ai-seo", "ai seo", "answer engine", "aeo", "geo optimization"):
        return "keyword"
    if has("robots", "sitemap", "canonical", "hreflang", "crawl", "https", "technical",
           "redirect", "404"):
        return "technical"
    rc = (raw_category or "").lower()
    for key, label in (
        ("performance", "performance"), ("ux", "performance"), ("user experience", "performance"),
        ("social", "social"), ("content", "content"), ("on-page", "onpage"), ("on page", "onpage"),
        ("schema", "schema"), ("structured", "schema"),
        ("off-page", "offpage"), ("off page", "offpage"),
        ("local", "local"), ("keyword", "keyword"), ("competitor", "competitor"),
        ("ai", "keyword"), ("technical", "technical"),
    ):
        if key in rc:
            return label
    return "technical"


def _dedupe_issues(issues: list[dict]) -> list[dict]:
    """Keep the strongest severity when the same finding is repeated."""
    rank = {"critical": 0, "warning": 1, "info": 2}
    best: dict[str, dict] = {}
    order: list[str] = []
    for issue in issues:
        title = re.sub(r"\s+", " ", (issue.get("title") or "").strip().lower())
        # Collapse near-duplicates: "LCP is 2.9s" vs "Largest Contentful Paint (LCP) is 2.9…"
        key = title
        for prefix in ("largest contentful paint (lcp)", "lcp"):
            if prefix in key:
                key = "lcp"
                break
        if "unused css" in key:
            key = "unused css"
        if "unused javascript" in key or "unused js" in key:
            key = "unused javascript"
        if "breadcrumb" in key:
            key = "breadcrumb schema"
        if "hreflang" in key:
            key = "hreflang"
        if "thin content" in key:
            key = "thin content"
        prev = best.get(key)
        if not prev:
            best[key] = issue
            order.append(key)
            continue
        # The measured one stands whatever the other was rated: its wording is the same
        # every run and its severity came from a threshold, not from a model's mood.
        if bool(issue.get("measured")) != bool(prev.get("measured")):
            if issue.get("measured"):
                best[key] = issue
            continue
        if rank.get((issue.get("severity") or "info").lower(), 3) < rank.get(
            (prev.get("severity") or "info").lower(), 3
        ):
            best[key] = issue
    return [best[k] for k in order]


def _penalty(severity: str | None) -> int:
    return {"critical": 14, "warning": 7, "info": 3}.get((severity or "").lower(), 4)


def _scoring(issues: list[dict]) -> list[dict]:
    """The findings a score is allowed to move.

    A score is arithmetic over things that were measured: read off the crawl by a rule, or
    reported by PageSpeed. An unverified model observation took 14 points off User
    Experience while the card under it said the audit had not measured it - so the headline
    number partly graded a guess, and re-running the audit moved it for reasons no one could
    trace to the site.

    Being "verified" was not enough to count either. A finding the model wrote is verified
    when a crawl signal can be matched to the words of its title, which shows there is
    something in that area and not that the finding is the one a rule would make. One crawl
    of one site, audited three times, scored 69, 72 and 71: each difference was a finding
    the model had written that run about titles or alt text, charged on top of the rule
    that had already charged for them. Those stay in the report to be read. They do not
    move the number, and with nothing from the model at all the same crawl scores 72.
    """
    return [i for i in issues
            if i.get("measured") and not i.get("coverage_note")]


def _apply_penalties(base: int, issues: list[dict]) -> int:
    score = base
    for issue in _scoring(issues):
        score -= _penalty(issue.get("severity"))
    return max(0, min(100, score))


def diff_audits(previous: dict | None, current: dict) -> dict:
    """What moved between the last audit of this site and this one.

    Every run started from zero, so a founder who fixed twelve things saw a report that
    looked exactly like the one that told them to. Nothing showed the work had landed, and
    a regression - a page that lost its H1 in a deploy - looked identical to one that never
    had one.

    Computed by comparing the two stored reports, never written by a model: "what changed"
    is the one question a model will answer confidently from nothing.
    """
    if not previous:
        return {}

    def _titles(preview: dict) -> set[str]:
        """Finding titles, from wherever this preview keeps them.

        The executive preview has no top-level `issues` - they live inside each category -
        so reading only the top level found nothing on both sides and the diff silently
        did nothing on every run. Both shapes are read because the deep-dive preview does
        carry the flat list, and a diff that works for one report and not the other is
        worse than none.
        """
        rows = list(preview.get("issues") or [])
        for cat in preview.get("categories") or []:
            rows += list(cat.get("issues") or [])
        # Measured findings only. A model-authored one is phrased differently on every run
        # - "The homepage lacks BreadcrumbList structured data" one week, "Missing
        # BreadcrumbList structured data" the next - and comparing those reports the same
        # unchanged fault as one fixed and another appearing, which is worse than silence.
        return {i.get("title") for i in rows if i.get("title") and i.get("measured")}

    prev_titles = _titles(previous)
    now_titles = _titles(current)

    # A finding whose NUMBER moved is the same finding, not one cured and another born.
    # Matched on the exact wording, "Lighthouse performance score 71/100" leaving and
    # "...75/100" arriving read as a fix and a regression in the same breath, when the
    # score had simply improved - and the founder is left to pair them up by eye.
    def _stem(t: str) -> str:
        return " ".join(re.sub(r"[\d.,]+", "", (t or "").lower()).split())

    prev_by_stem = {_stem(t): t for t in prev_titles}
    now_by_stem = {_stem(t): t for t in now_titles}
    moved_values = [
        {"was": prev_by_stem[s], "now": now_by_stem[s]}
        for s in prev_by_stem.keys() & now_by_stem.keys()
        if prev_by_stem[s] != now_by_stem[s]
    ]
    paired = {v["was"] for v in moved_values} | {v["now"] for v in moved_values}
    prev_titles -= paired
    now_titles -= paired
    prev_cats = {c.get("id"): c.get("score") for c in (previous.get("categories") or [])}
    now_cats = {c.get("id"): c.get("score") for c in (current.get("categories") or [])}

    # The overall is a mean of whatever was measured, so it moves when a category drops out
    # of it - and PageSpeed answering one audit and not the next took a site from 66 to 72
    # with nothing on it changed, reported here as a six-point improvement. Compared over
    # the categories BOTH audits measured it says what the site did, and the ones only one
    # of them measured are named instead of folded in.
    def _measured(cats: dict) -> set:
        return {i for i, v in cats.items() if i != "overall" and isinstance(v, int)}

    shared = _measured(prev_cats) & _measured(now_cats)
    one_sided = (_measured(prev_cats) | _measured(now_cats)) - shared
    if one_sided and shared:
        prev_cats["overall"] = round(sum(prev_cats[i] for i in shared) / len(shared))
        now_cats["overall"] = round(sum(now_cats[i] for i in shared) / len(shared))
    names = {c.get("id"): c.get("name")
             for c in (previous.get("categories") or []) + (current.get("categories") or [])}

    moved = []
    for c in current.get("categories") or []:
        was, now = prev_cats.get(c.get("id")), now_cats.get(c.get("id"))
        if isinstance(was, int) and isinstance(now, int) and was != now:
            name = c.get("name")
            if c.get("id") == "overall" and one_sided:
                name = f"{name} (over the {len(shared)} categories both audits measured)"
            moved.append({"name": name, "was": was, "now": now, "delta": now - was})
    moved.sort(key=lambda m: -abs(m["delta"]))

    return {
        "previous_at": previous.get("meta", {}).get("audit_date") or "",
        "measured_in_one_only": sorted(names.get(i) or i for i in one_sided),
        "fixed": sorted(prev_titles - now_titles)[:10],
        "new": sorted(now_titles - prev_titles)[:10],
        "value_changed": moved_values[:6],
        "unchanged_count": len(prev_titles & now_titles),
        "categories_moved": moved[:6],
        # Pairing a moved value empties both title sets, so a run whose ONLY change was a
        # number improving reported nothing at all - the most encouraging result there is.
        # ...and a headline that differs only because a category dropped out of it is
        # the case that most needs a line here: the two numbers disagree and nothing
        # else on the page says why.
    } if (prev_titles or now_titles or moved_values or moved or one_sided) else {}


def _projected_wins(categories: list[dict], bases: dict[str, int | None],
                    issues: list[dict], top: int = 3) -> dict:
    """What the score becomes if the highest-value fixes land.

    The report says what is wrong and how hard each fix is, and stops there - so a founder
    reading ten findings has no way to tell which three are worth Monday morning. Every
    penalty is already known, so the answer is arithmetic rather than an opinion: returning
    a finding's penalty to its category and re-taking the mean gives the score afterwards.

    Only measured categories move, and a category cannot exceed the base it started from -
    fixing every issue restores the base, it does not invent points beyond it.
    """
    measured = {c["id"]: c for c in categories
                if c.get("id") != "overall" and c.get("score") is not None}
    if not measured:
        return {}
    actionable = [e for e in issues
                  if not e.get("coverage_note") and e.get("category_id") in measured]
    if not actionable:
        return {}

    # Points per unit of work, not points alone. Ranked on the penalty by itself this
    # picked three High-effort rewrites - technically the biggest movers, and the opposite
    # of what "worth starting on Monday" means. A cheap fix worth four points beats an
    # expensive one worth seven.
    _cost = {"low": 1.0, "low–medium": 1.5, "low-medium": 1.5, "medium": 2.5, "high": 5.0}
    ranked = sorted(
        actionable,
        key=lambda e: -_penalty(e.get("severity")) / _cost.get(
            str(e.get("effort") or "medium").strip().lower(), 2.5),
    )[:top]
    regained: dict[str, int] = {}
    for e in ranked:
        regained[e["category_id"]] = regained.get(e["category_id"], 0) + _penalty(e.get("severity"))

    after = []
    for cid, cat in measured.items():
        base = bases.get(cid)
        score = cat["score"] + regained.get(cid, 0)
        after.append(min(score, base if base is not None else 100, 100))
    projected = round(sum(after) / len(after))
    now = round(sum(c["score"] for c in measured.values()) / len(measured))
    if projected <= now:
        return {}
    return {
        "now": now, "projected": projected,
        "items": [{"title": e["title"], "category": e["category"],
                   "effort": e.get("effort"),
                   "points": round(_penalty(e.get("severity")) / len(measured), 1)}
                  for e in ranked],
    }


def _score_breakdown(base: int | None, issues: list[dict],
                     base_parts: list[dict] | None = None) -> list[dict]:
    """Every step from the starting score to the final one.

    A category score arrived with nothing behind it: "User Experience 36/100" and no way
    to tell what produced it or which fix would move it. A reader who cannot see the
    arithmetic has to either trust the number or dismiss it, and neither is useful. Each
    row names the issue that cost points and what it cost.

    "Starting score" was itself unsourced, and that was the larger hole: a section reading
    "Content SEO 82/100" beside "No issue detected in the sampled evidence" hands the reader
    eighteen missing points with nothing to attribute them to, and no fix that would recover
    them. The base is a formula over crawl facts - and some of them cap on purpose, because
    average word count is not content quality - so the inputs are listed above the starting
    score. Where nothing was ever deducted, those inputs are the whole explanation.
    """
    if base is None:
        return []
    steps = [
        {"label": p.get("label"), "detail": p.get("detail"), "delta": p.get("points"),
         "running": None, "is_input": True}
        for p in (base_parts or [])
    ]
    steps.append({"label": "Starting score", "delta": None, "running": base})
    issues = _scoring(issues)
    running = base
    for issue in issues:
        cost = _penalty(issue.get("severity"))
        running -= cost
        steps.append({
            "label": issue.get("title") or "Issue",
            "severity": issue.get("severity"),
            "delta": -cost,
            "running": max(0, min(100, running)),
        })
    steps.append({"label": "Final", "delta": None, "running": max(0, min(100, running))})
    return steps


def _issues_for_id(enriched: list[dict], cat_id: str) -> list[dict]:
    out = []
    for e in enriched:
        if e.get("category_id") != cat_id:
            continue
        # Where, on the summary too. The executive view carried the title and the reason and
        # nothing about location, so the first question it produced - "which page?" - could
        # only be answered by opening the deep dive, and a reader without one had a list of
        # faults with no address attached to any of them.
        locs = e.get("affected_pages") or []
        where = ""
        if locs:
            where = f" Where: {', '.join(locs[:2])}"
            if len(locs) > 2:
                where += f" +{len(locs) - 2} more"
        out.append({
            "title": e["title"],
            "detail": (e.get("why_matters") or e.get("recommendation") or "") + where,
            "severity": e.get("severity") or "warning",
            # Carried so a later audit can tell which findings are stable enough to
            # compare - see diff_audits.
            "measured": bool(e.get("measured")),
        })
    return out[:8]


def _looks_like_invented_intl(title: str) -> bool:
    t = (title or "").lower()
    return "hreflang" in t and any(
        m in t for m in ("us,", "india", "europe", "uk,", "canada", "australia")
    )


def _psi_issue_rows(psi: dict | None) -> list[dict]:
    """Turn measured PageSpeed opportunities into typed issues — not LLM restatements."""
    if not psi:
        return []
    rows: list[dict] = []
    # Field first. A lab run is one throttled load and swings hard - the same site measured
    # 2.0s and 4.5s LCP twenty minutes apart, so a report built on it says something
    # different every time the founder asks, and none of those readings is what their users
    # got. CrUX is 28 days of real Chrome sessions and is what Google ranks on. The source
    # is named in the evidence either way, because "4.1s" means different things.
    _field_lcp = psi.get("field_lcp_ms")
    _has_field_lcp = isinstance(_field_lcp, (int, float))
    if _has_field_lcp:
        seconds = round(_field_lcp / 1000, 1)
        _src = (f"Chrome UX Report field data - the 75th percentile of real "
                f"{'page' if psi.get('field_source') == 'page' else 'origin'} sessions over "
                f"the last 28 days (Google rates this {psi.get('field_lcp_category') or 'n/a'})")
    else:
        m = re.search(r"([\d.]+)\s*s", str(psi.get("lcp") or ""), re.I)
        seconds = float(m.group(1)) if m else None
        _src = ("PageSpeed lab run (single throttled load; no field data available for this "
                "URL yet, and lab numbers vary between runs)")
    lcp = str(psi.get("lcp") or "")
    if seconds is not None:
        if seconds >= 2.5:
            # Where the work goes depends on WHICH element paints last. Told to "preload the
            # LCP image" on a page whose LCP is a paragraph, a team optimises an image that
            # was never on the critical path and the metric does not move.
            el = psi.get("lcp_element") or {}
            if el and not el.get("is_image"):
                rec = ("The LCP element is text, so preloading images will not help: "
                       "self-host the font with font-display: swap, inline the CSS that "
                       "styles this block, and cut render-blocking JS above it.")
            elif el.get("is_image"):
                rec = ("Preload the measured LCP image and mark it high priority, then "
                       "reduce TTFB and defer non-critical JS/CSS.")
            else:
                rec = "Preload the LCP resource, reduce TTFB, and defer non-critical JS/CSS."
            ev = f"LCP {seconds}s from {_src}."
            if _has_field_lcp and lcp:
                ev += f" The lab run for comparison reported {lcp}."
            if el.get("snippet") or el.get("selector"):
                ev += f" Measured LCP element: {el.get('snippet') or el.get('selector')}."
            rows.append({
                "category": "Performance",
                "issue": (f"Largest Contentful Paint (LCP) is {seconds}s for real users "
                          if _has_field_lcp else
                          f"Largest Contentful Paint (LCP) is {seconds}s ")
                         + "(target ≤2.5s)",
                "severity": "critical" if seconds >= 4 else "warning",
                "recommendation": rec,
                "impact": "Core Web Vitals are a ranking and engagement factor.",
                "evidence": ev,
            })

    # CLS and TBT were never checked, so a site could fail them outright and the report
    # would say nothing beyond a lower overall score. CLS in particular is the vital most
    # often failed and the one a crawl cannot see at all.
    _field_cls = psi.get("field_cls")
    if isinstance(_field_cls, (int, float)):
        cls_v, _cls_src, _cls_real = float(_field_cls), "real-user (CrUX, 28-day)", True
    else:
        try:
            cls_v = float(str(psi.get("cls") or "").strip() or "nan")
        except ValueError:
            cls_v = float("nan")
        _cls_src, _cls_real = "mobile lab", False
    if cls_v == cls_v and cls_v > 0.1:                       # NaN-safe
        rows.append({
            "category": "Performance",
            "issue": f"Cumulative Layout Shift (CLS) is {cls_v:g}"
                     + (" for real users" if _cls_real else "") + " (target ≤0.1)",
            "severity": "critical" if cls_v > 0.25 else "warning",
            "recommendation": "Reserve space for anything that loads after first paint - "
                              "images, embeds, ad slots and web fonts. Set explicit "
                              "dimensions or aspect-ratio, and load fonts with a metric-"
                              "compatible fallback so swapping does not reflow the text.",
            "impact": "Content moving under the reader's cursor is the failure CLS measures; "
                      "above 0.25 the page is rated Poor for this vital.",
            "evidence": f"CLS={cls_v:g} from PageSpeed {_cls_src} data"
                        + (f"; Google rates this {psi.get('field_cls_category')}."
                           if _cls_real and psi.get("field_cls_category") else "."),
        })
    # INP replaced FID as a Core Web Vital and has no lab equivalent - Lighthouse cannot
    # simulate a real interaction, so this number exists only if real users produced it.
    _inp = psi.get("field_inp_ms")
    if isinstance(_inp, (int, float)) and _inp > INP_GOOD_MS:
        rows.append({
            "category": "Performance",
            "issue": f"Interaction to Next Paint is {int(_inp)}ms for real users (target ≤200ms)",
            "severity": "critical" if _inp > 500 else "warning",
            "recommendation": "Break up the long tasks that run while users are clicking - "
                              "defer third-party scripts, and yield to the main thread inside "
                              "handlers that do more than trivial work.",
            "impact": "INP is a Core Web Vital measuring how long the page takes to respond "
                      "visibly to a tap or click. It is the vital most tied to how broken a "
                      "site feels rather than how slowly it loads.",
            "evidence": f"Chrome UX Report: 75th-percentile INP {int(_inp)}ms over the last "
                        f"28 days; Google rates this {psi.get('field_inp_category') or 'n/a'}.",
        })
    tbt_ms = re.search(r"([\d,]+)\s*ms", str(psi.get("tbt") or ""), re.I)
    if tbt_ms:
        tbt_v = int(tbt_ms.group(1).replace(",", ""))
        if tbt_v > TBT_GOOD_MS:
            rows.append({
                "category": "Performance",
                "issue": f"Total Blocking Time is {tbt_v:,}ms (target ≤200ms)",
                "severity": "critical" if tbt_v > TBT_CRITICAL_MS else "warning",
                "recommendation": "Split long tasks and defer non-critical third-party "
                                  "scripts until after interaction.",
                "impact": "Blocked main-thread time is what makes a loaded page feel dead "
                          "to taps and clicks; it drives the INP vital.",
                "evidence": f"PageSpeed Insights (mobile lab) reported TBT={tbt_v:,}ms.",
            })
    for opp in (psi.get("top_opportunities") or [])[:5]:
        title = (opp.get("issue") or "").strip()
        if not title:
            continue
        savings = opp.get("savings_ms")
        # Lighthouse writes its descriptions in markdown, and this field is rendered as
        # plain text - so the fix read "...page can be loaded. [Learn how to avoid page
        # redirects](https://developer.chrome.com/docs/lighthouse/performan" with the URL
        # cut off mid-word by the length cap. The link text is the useful half; the target
        # is Lighthouse documentation the reader did not ask for.
        detail = re.sub(r"\[([^\]]+)\]\((https?://[^)]*)\)?", r"\1", opp.get("detail") or "")
        # The source text is capped upstream, so a link can arrive already cut - "[Learn
        # how to reduce unused" with no closing bracket at all, which the pattern above
        # cannot match. A dangling opener is dropped with whatever follows it.
        detail = re.sub(r"\[[^\]]*$", "", detail)
        detail = re.sub(r"\s{2,}", " ", detail).strip(" .")
        detail = f"{detail}." if detail else ""      # never a lone full stop
        rows.append({
            "category": "Performance",
            "issue": title,
            "severity": "warning",
            "recommendation": detail or "Address this PageSpeed opportunity.",
            "impact": f"~{savings}ms potential saving" if savings else "Page-speed opportunity",
            "evidence": "Google PageSpeed Insights opportunity list.",
        })
    # The composite score, and only when the vitals did not already speak for themselves.
    #
    # It used to be emitted first, unconditionally, with its own impact line reading
    # "LCP 4.5 s, CLS 0, TBT 40 ms" - a restatement of the findings underneath it. One slow
    # paint then cost the category three separate penalties: the composite, the LCP finding,
    # and the note naming which element owns the LCP. The number is already on the page
    # twice over, in the Core Web Vitals card and as the category's own starting score, so
    # a third appearance that also deducts points is counting one fault three times.
    perf = psi.get("performance_score")
    if isinstance(perf, (int, float)) and perf < 90 and not rows:
        rows.append({
            "category": "Performance",
            "issue": f"Lighthouse performance score {int(perf)}/100 (mobile)",
            "severity": "critical" if perf < 50 else "warning",
            "recommendation": "Improve Core Web Vitals using the opportunities below.",
            "impact": f"LCP {psi.get('lcp')}, CLS {psi.get('cls')}, TBT {psi.get('tbt')}",
            "evidence": "Google PageSpeed Insights (mobile lab).",
        })
    return rows



def _build_categories(
    *,
    url: str,
    pages: list,
    rb: dict,
    sm: dict,
    psi: dict | None,
    canon_ok: bool,
    enriched: list[dict],
    avg_w: int,
    n: int,
    scores_map: dict[str, int | None],
    bases_map: dict[str, int | None] | None = None,
    base_parts_map: dict[str, list[dict]] | None = None,
    facts: dict | None = None,
) -> list[dict]:
    """Monday 10-section category cards: score + What's Present + Issues Found."""
    facts = facts or {}
    local = facts.get("local_signals") or {}
    cats: list[dict] = []

    def add(cid: str, name: str, icon: str, index: int, present: list, score_key: str | None = None):
        raw = scores_map.get(score_key or cid)
        base = (bases_map or {}).get(score_key or cid)
        # A category whose measurement did not run has no score. It used to be handed a
        # flat 50 - which read as a real assessment, and averaged into the headline number,
        # so part of the site's overall grade was invented. Unmeasured says so instead.
        measured = isinstance(raw, (int, float))
        sc = int(raw) if measured else 0
        cats.append({
            "id": cid, "name": name, "icon": icon, "index": index,
            "score": sc if measured else None,
            "status": _score_label(sc) if measured else "Not measured",
            "measured": measured,
            # How this score was reached, step by step, so it can be checked rather than
            # taken on trust - and so the reader can see which fix buys back the most.
            "breakdown": _score_breakdown(
                base, [e for e in enriched if e.get("category_id") == cid],
                (base_parts_map or {}).get(score_key or cid)) if measured else [],
            "present": present, "issues": _issues_for_id(enriched, cid),
        })

    tech_present = []
    if url.lower().startswith("https"):
        tech_present.append({"title": "HTTPS Enabled",
                             "detail": "Site runs on HTTPS. No plain-HTTP primary URL."})
    if sm.get("reachable"):
        tech_present.append({"title": "XML Sitemap Exists",
                             "detail": f"Sitemap reachable with {sm.get('url_count') or '?'} URLs."})
    if rb.get("exists"):
        tech_present.append({"title": "robots.txt Present",
                             "detail": "robots.txt is reachable and readable."})
    if canon_ok:
        tech_present.append({"title": "Canonical Host Consistent",
                             "detail": "Canonical tags match the served host on checked pages."})
    add("technical", "Technical SEO", "⚙️", 1, tech_present)

    on_present = []
    if pages and all(p.get("title") for p in pages):
        on_present.append({"title": "Title Tags Present",
                           "detail": "Every crawled page has a <title> tag."})
    if pages and sum(1 for p in pages if p.get("meta_description")) == len(pages):
        on_present.append({"title": "Meta Descriptions Present",
                           "detail": "Meta descriptions found on crawled pages."})
    if pages and all((p.get("h1_count") or 0) == 1 for p in pages):
        on_present.append({"title": "Single H1 Per Page",
                           "detail": "Each crawled page has exactly one H1."})
    add("onpage", "On-Page SEO", "📄", 2, on_present)

    content_present = []
    if avg_w >= THIN_CONTENT_WORDS:
        content_present.append({"title": "Solid Content Depth",
                                "detail": f"Average ~{avg_w} words across crawled pages."})
    if pages:
        content_present.append({"title": "Pages Indexed in Crawl",
                                "detail": f"{len(pages)} live page(s) returned 200 OK."})
    add("content", "Content SEO", "✍️", 3, content_present)

    types_union: set[str] = set()
    for p in pages:
        types_union |= set(p.get("jsonld_types") or [])
    schema_present = [{"title": f"{t} detected", "detail": "Found in JSON-LD on crawled pages."}
                      for t in sorted(types_union)[:6]]
    add("schema", "Schema / Structured Data", "🧩", 4, schema_present)

    social_present = []
    og_ok = sum(1 for p in pages if p.get("og_title") or p.get("og_image"))
    tw_ok = sum(1 for p in pages if p.get("twitter_card"))
    if og_ok == len(pages) and pages:
        social_present.append({"title": "Open Graph Tags Present",
                               "detail": "OG tags found on crawled pages."})
    if tw_ok == len(pages) and pages:
        social_present.append({"title": "Twitter Card Tags Present",
                               "detail": "twitter:card found on crawled pages."})
    add("social", "Open Graph & Social", "📣", 5, social_present)

    off_present = []
    ext = sum(p.get("external_links") or 0 for p in pages)
    if ext:
        off_present.append({"title": "Outbound links present",
                            "detail": f"{ext} external link(s) observed in crawl (not a DA measure)."})
    # "Link-equity audit pending - not measured here" used to sit in this list, but the
    # list is headed "What was verified" and an unrun check is the opposite of a verified
    # one. The gap is already reported as a finding; claiming it twice, once as a tick,
    # is how a report ends up looking thorough while saying nothing.
    add("offpage", "Off-Page SEO", "🔗", 6, off_present)

    perf = scores_map.get("performance")
    perf_present = []
    if isinstance(perf, int) and perf >= PERF_SCORE_PASSABLE:
        perf_present.append({"title": "Solid Performance Score",
                             "detail": f"Lighthouse performance {perf}/100 (mobile)."})
    elif psi and (psi.get("field_lcp_ms") or psi.get("lcp")):
        # Quote the same source the findings judge on. This line used to print the lab
        # numbers unconditionally, so the section showed "CLS 0" as a verified fact directly
        # above "CLS is 0.19 for real users" - one reading from a throttled load, the other
        # from 28 days of real sessions, with nothing saying which was which.
        fl, fc = psi.get("field_lcp_ms"), psi.get("field_cls")
        if isinstance(fl, (int, float)):
            detail = f"Real-user (CrUX) LCP {fl / 1000:.1f} s"
            detail += f" · CLS {fc:g}" if isinstance(fc, (int, float)) else ""
            detail += f" · lab LCP {psi.get('lcp')}" if psi.get("lcp") else ""
        elif isinstance(fc, (int, float)):
            # CrUX reports each vital separately and needs enough samples for each, so a
            # URL can have real-user CLS and no real-user LCP. Testing only for field LCP
            # printed "no field data for this URL yet" directly beneath a card headed
            # "Real-World CrUX" showing that CLS.
            detail = (f"Real-user (CrUX) CLS {fc:g} · lab LCP {psi.get('lcp')} "
                      f"(no real-user LCP for this URL yet)")
        else:
            detail = (f"Mobile lab LCP {psi.get('lcp')} · CLS {psi.get('cls')} "
                      f"(single throttled load; no field data for this URL yet)")
        perf_present.append({"title": "PageSpeed data available", "detail": detail + "."})
    add("performance", "User Experience", "🖥️", 7, perf_present)

    local_present = []
    if local.get("has_phone"):
        local_present.append({"title": "Phone on website", "detail": "Clickable tel: or phone pattern found."})
    if local.get("has_email"):
        local_present.append({"title": "Email on website", "detail": "Contact email detected."})
    if local.get("has_address_hint"):
        local_present.append({"title": "Address hint present", "detail": "Address-like text detected on homepage."})
    if local.get("has_maps_link"):
        local_present.append({"title": "Google Maps link", "detail": "Maps URL found on homepage."})
    if local.get("has_localbusiness_schema"):
        local_present.append({"title": "LocalBusiness schema", "detail": "LocalBusiness/ProfessionalService JSON-LD found."})
    add("local", "Local SEO", "📍", 8, local_present)

    kw_present = []
    if local.get("location_in_titles"):
        # The count, not "at least one". A single geo title made this read as a verified
        # strength while the table beside it told nineteen other pages to add one, and the
        # section closed with "no issue detected".
        _with_loc = len(local.get("titles_with_location") or [])
        kw_present.append({"title": "Location modifiers in titles",
                           "detail": f"Found on {_with_loc} of {n} crawled title(s): "
                                     f"{', '.join(local.get('places_served') or []) or 'geo terms'}."})
    else:
        kw_present.append({"title": "Title keyword review needed",
                           "detail": "No clear geo modifiers in crawled titles."})
    add("keyword", "Keyword Targeting", "🔑", 9, kw_present)

    comp_present = [
        {"title": "Best-practice readiness scored",
         "detail": "Compared against crawlable SEO hygiene — not invented competitor DA."},
    ]
    add("competitor", "SEO Best-Practice Readiness", "⚔️", 10, comp_present)

    # Average only what was measured. Including an unmeasured category as a flat 50 meant
    # a PageSpeed call that merely timed out dragged the headline grade down, and the
    # founder saw a worse site rather than a thinner audit.
    scored = [c["score"] for c in cats if c.get("score") is not None]
    overall = round(sum(scored) / len(scored)) if scored else 0
    # The headline number is the one a founder repeats to their team, and it arrived with
    # nothing behind it: asked "how is it 60?" there was no answer on the page. It is the
    # mean of the measured categories, so that is shown - each contributor, and which
    # categories were left out for having nothing to measure.
    contributors = [{"label": c["name"], "delta": None, "running": c["score"]}
                    for c in cats if c.get("score") is not None]
    skipped = [c["name"] for c in cats if c.get("score") is None]
    breakdown = contributors + [{
        "label": (f"Mean of {len(scored)} measured categor"
                  f"{'y' if len(scored) == 1 else 'ies'}"
                  + (f" ({', '.join(skipped)} not measured)" if skipped else "")),
        "delta": None, "running": overall,
    }] if contributors else []
    cats.append({
        "id": "overall", "name": "Overall Score", "icon": "📊", "index": 11,
        "score": overall, "status": _score_label(overall), "measured": bool(scored),
        "breakdown": breakdown, "present": [], "issues": [],
    })
    return cats


def _build_advanced_sections(pages: list[dict]) -> list[dict]:
    """Analyses that need no extra fetching - every input here was already collected by
    the crawl that produced the audit, so these cost nothing in API quota and are pure
    functions of the page data (deterministic, and therefore testable).

    Covers four checks the report previously had no answer for: keyword cannibalisation,
    heading-structure gaps, the internal-link graph, and freshness/decay signals.
    """
    sections: list[dict] = []
    ok = [p for p in (pages or []) if isinstance(p, dict) and p.get("url")]
    if len(ok) < 1:
        return sections

    def _norm(s):
        s = re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower())
        stop = {"the","a","an","and","or","for","to","of","in","on","with","your","best","top","how","what","is","are"}
        return {w for w in s.split() if w and w not in stop and len(w) > 2}

    # ── Cannibalisation: two pages competing on the same intent ──────────────────
    rows = []
    for i in range(len(ok)):
        for j in range(i + 1, len(ok)):
            a, b = ok[i], ok[j]
            ta, tb = _norm(a.get("title")), _norm(b.get("title"))
            if len(ta) < 2 or len(tb) < 2:
                continue
            overlap = ta & tb
            # Jaccard over the smaller set: "SEO Services" vs "SEO Services Delhi" is a
            # real clash even though one title is longer.
            score = len(overlap) / max(1, min(len(ta), len(tb)))
            if score >= 0.75:
                rows.append([
                    a["url"], b["url"], f"{round(score * 100)}%",
                    ", ".join(sorted(overlap))[:80] or "-",
                ])
    if rows:
        sections.append({
            "heading": "Keyword cannibalisation", "icon": "⚔️", "accent": "amber",
            "note": (f"{len(rows)} page pair(s) target near-identical intent. Competing pages "
                     "split link equity and let Google pick the wrong one - consolidate or "
                     "differentiate the titles."),
            "table": {"headers": ["Page A", "Page B", "Title overlap", "Shared terms"],
                      "rows": rows[:15]},
        })

    # ── Heading structure: the exact pages missing H1/H2 ─────────────────────────
    hrows = []
    for p in ok:
        h1n, h2n = int(p.get("h1_count") or 0), int(p.get("h2_count") or 0)
        problems = []
        if h1n == 0:
            problems.append("no H1")
        elif h1n > 1:
            problems.append(f"{h1n} H1s (should be 1)")
        if h2n == 0:
            problems.append("no H2 - page has no visible structure")
        if problems:
            hrows.append([p["url"], (p.get("h1_text") or "-")[:60], str(h1n), str(h2n),
                          "; ".join(problems)])
    if hrows:
        sections.append({
            "heading": "Heading structure gaps", "icon": "🔤", "accent": "red",
            "note": (f"{len(hrows)} page(s) have a broken heading outline. A page with no H1, "
                     "or several, gives search engines no single statement of what it is about."),
            "table": {"headers": ["Page", "H1 text", "H1s", "H2s", "Problem"],
                      "rows": hrows[:20]},
        })

    # ── Internal link graph: hubs and orphans ────────────────────────────────────
    if any(p.get("internal_links") is not None for p in ok):
        lrows = sorted(
            ([p["url"], str(int(p.get("internal_links") or 0)), str(int(p.get("word_count") or 0))]
             for p in ok),
            key=lambda r: int(r[1]),
        )
        orphans = [r for r in lrows if int(r[1]) == 0]
        sections.append({
            "heading": "Internal link graph", "icon": "🔗", "accent": "blue",
            "note": (f"{len(orphans)} page(s) link out to nothing internally. "
                     "Pages with no outgoing internal links are dead ends that trap crawlers "
                     "and pass no equity onward."
                     if orphans else
                     "Every crawled page links onward internally - no dead ends found."),
            "table": {"headers": ["Page", "Internal links out", "Words"], "rows": lrows[:20]},
        })

    # ── Freshness / decay signals ────────────────────────────────────────────────
    undated = [p for p in ok if p.get("has_visible_date") is False]
    thin = [p for p in ok if 0 < int(p.get("word_count") or 0) < THIN_CONTENT_WORDS]
    if undated or thin:
        drows = [[p["url"], str(int(p.get("word_count") or 0)),
                  "no visible date" if p.get("has_visible_date") is False else "dated",
                  f"thin (<{THIN_CONTENT_WORDS} words)"
                  if 0 < int(p.get("word_count") or 0) < THIN_CONTENT_WORDS else "-"]
                 for p in ok
                 if p.get("has_visible_date") is False
                 or 0 < int(p.get("word_count") or 0) < THIN_CONTENT_WORDS]
        sections.append({
            "heading": "Content decay signals", "icon": "📉", "accent": "amber",
            "note": (f"{len(undated)} page(s) show no visible date and {len(thin)} are thin. "
                     "Undated pages read as stale to both users and AI answer engines, which "
                     "prefer citing content they can date."),
            "table": {"headers": ["Page", "Words", "Date", "Depth"], "rows": drows[:20]},
        })

    return sections


def _build_deep_dive_tables(
    *,
    url: str,
    pages: list,
    rb: dict,
    sm: dict,
    psi: dict | None,
    canon_ok: bool,
    facts: dict,
    enriched: list[dict],
) -> dict:
    local = facts.get("local_signals") or {}
    types_union: set[str] = set()
    for p in pages:
        types_union |= set(p.get("jsonld_types") or [])

    def status_row(check: str, status: str, detail: str) -> dict:
        return {"check": check, "status": status, "detail": detail}

    technical_checklist = [
        status_row("HTTPS", "Pass" if url.lower().startswith("https") else "Fail",
                   "Full HTTPS" if url.lower().startswith("https") else "Not on HTTPS"),
        status_row("Sitemap.xml",
                   "Pass" if sm.get("reachable") else "Fail",
                   f"{sm.get('url_count') or 0} URLs" if sm.get("reachable") else "Not reachable"),
        status_row("robots.txt",
                   "Pass" if rb.get("exists") else "Fail",
                   "Reachable" if rb.get("exists") else "Missing or inaccessible"),
        status_row("Canonical Tags",
                   "Pass" if canon_ok else "Warning",
                   "Host matches" if canon_ok else "Canonical host mismatch on homepage"),
        status_row("Mobile CWV (lab)",
                   "Pass" if psi and _metric_ok(psi.get("lcp"), "lcp") else (
                       "Fail" if psi and psi.get("lcp") else "Unverified"),
                   f"LCP {psi.get('lcp')}" if psi else "No PageSpeed data"),
        status_row("Desktop CWV (lab)",
                   "Pass" if (psi or {}).get("desktop") and _metric_ok(
                       ((psi or {}).get("desktop") or {}).get("lcp"), "lcp") else (
                       "Fail" if (psi or {}).get("desktop") else "Unverified"),
                   ((psi or {}).get("desktop") or {}).get("lcp") or "Desktop PSI not fetched"),
    ]

    # The Issues column tested three things - a missing meta description, an H1 count that
    # is not one, a title under 20 characters - so a site clear of those three showed a
    # dash on every row while the section scored 59 and listed real problems underneath: 35
    # images with no alt text, duplicate titles, titles outside the length range. The
    # findings already name the pages they apply to, so the column is filled from them and
    # the score can be traced to the rows that caused it.
    by_page: dict[str, list[str]] = {}
    for e in enriched:
        if e.get("category_id") not in ("onpage", "content", "schema"):
            continue
        for loc in (e.get("affected_pages") or []):
            by_page.setdefault(str(loc), []).append(e["title"])

    onpage_table = []
    # Every page that was crawled, not a slice of them. The header promises "20 of 222 URLs -
    # every finding below refers to these pages only", so showing 12 of those 20 quietly broke
    # that promise and hid pages the crawl had already paid for. The crawl itself is what caps
    # the count; capping again here only withholds measured data.
    for p in pages:
        short = _short(p.get("url"))
        issues = []
        if not p.get("meta_description"):
            issues.append("Missing meta description")
        if (p.get("h1_count") or 0) != 1:
            issues.append(f"H1 count={p.get('h1_count')}")
        tlen = p.get("title_length") or len(p.get("title") or "")
        if tlen and tlen < 20:
            issues.append("Short title")
        # Google truncates a SERP title past ~60 chars; worth naming per page, not globally.
        elif tlen > 60:
            issues.append(f"Title may truncate in SERPs ({tlen} chars)")
        issues += [t for t in by_page.get(short, []) if t not in issues][:3]
        imgs, with_alt = p.get("img_count") or 0, p.get("img_with_alt") or 0
        onpage_table.append({
            "page": _short(p.get("url")),
            "title": (p.get("title") or "")[:70],
            # Length sits next to the text because that is the number that decides whether the
            # title survives the SERP - reading the string alone tells you nothing about it.
            "title_len": str(tlen or "—"),
            "h1": (p.get("h1_text") or f"Count: {p.get('h1_count') or 0}")[:70],
            "h2": str(p.get("h2_count") if p.get("h2_count") is not None else "—"),
            "meta": "Yes" if p.get("meta_description") else "Missing",
            "words": str(p.get("words") or "—"),
            "alt": (f"{with_alt}/{imgs}" if imgs else "—"),
            "issues": "; ".join(issues) or "—",
        })

    wanted_schema = [
        ("Organization", "Homepage"),
        ("LocalBusiness", "Homepage / Contact"),
        ("WebSite", "Homepage"),
        ("Article", "Blog / articles"),
        ("FAQPage", "FAQ / service pages"),
        ("BreadcrumbList", "Non-homepage URLs"),
    ]
    schema_table = []
    for stype, where in wanted_schema:
        present = stype in types_union or (
            stype == "LocalBusiness" and "ProfessionalService" in types_union
        )
        schema_table.append({
            "type": stype,
            "page": where,
            "status": "Present" if present else "Missing / Unverified",
            "priority": "Critical" if stype in ("Organization", "LocalBusiness") else "High",
        })

    social_table = []
    for p in pages:
        social_table.append({
            "page": _short(p.get("url")),
            "og_title": "Yes" if p.get("og_title") else "Missing",
            "og_image": "Yes" if p.get("og_image") else "Missing",
            "twitter": "Yes" if p.get("twitter_card") else "Missing",
        })

    offpage_table = [
        {"signal": "External links (crawl)", "status": str(sum(p.get("external_links") or 0 for p in pages)),
         "detail": "Observed outbound links — not referring-domain count"},
        {"signal": "Domain Authority", "status": "Not measured",
         "detail": "Requires Ahrefs/Moz — intentionally omitted"},
        {"signal": "Referring domains", "status": "Not measured",
         "detail": "Requires a backlink tool"},
    ]

    local_table = [
        {"signal": "Phone on website", "status": "Present" if local.get("has_phone") else "Missing",
         "notes": (facts.get("contact") or {}).get("phone") or "—"},
        {"signal": "Email on website", "status": "Present" if local.get("has_email") else "Missing",
         "notes": (facts.get("contact") or {}).get("email") or "—"},
        {"signal": "Address hint", "status": "Present" if local.get("has_address_hint") else "Missing",
         "notes": (facts.get("contact") or {}).get("address_hint") or "—"},
        {"signal": "Maps link", "status": "Present" if local.get("has_maps_link") else "Missing", "notes": "—"},
        {"signal": "LocalBusiness schema",
         "status": "Present" if local.get("has_localbusiness_schema") else "Missing",
         "notes": "Critical for Local Pack"},
        {"signal": "Location in titles",
         "status": ("Present" if len(local.get("titles_with_location") or []) == len(pages)
                    else "Partial" if local.get("location_in_titles") else "Missing"),
         "notes": (f"{len(local.get('titles_with_location') or [])} of {len(pages)} crawled "
                   f"titles name a place the site serves")},
    ]

    keyword_table = []
    # Read off the crawl, which resolved this against the places the SITE declares - not a
    # fixed list of cities, which reported "No" for every title of a business anywhere the
    # list did not cover. And a title only needs a geo modifier where the business serves a
    # place at all: telling a global product to name a city narrows its own reach.
    with_location = {str(u) for u in (local.get("titles_with_location") or [])}
    serves_a_place = bool(local.get("places_served"))
    for p in pages:
        title = p.get("title") or ""
        has_geo = str(p.get("url")) in with_location
        keyword_table.append({
            "page": _short(p.get("url")),
            "title_signal": title[:60] or "—",
            "location_modifier": "Yes" if has_geo else ("No" if serves_a_place else "n/a"),
            # Recommend only while NO title names a place. Once some do, the site has made
            # the call about where geo belongs, and a blog post explaining what user intent
            # is does not want a city in its title - printing the advice on every row
            # contradicted the section's own "no issue detected" verdict.
            "action": ("—" if has_geo or not serves_a_place or with_location
                       else "Add the location to service and location page titles"),
        })

    og_ok = sum(1 for p in pages if p.get("og_title") or p.get("og_image"))

    competitor_table = [
        {"signal": "HTTPS + crawlable sitemap", "us": "Yes" if sm.get("reachable") and url.lower().startswith("https") else "Partial",
         "benchmark": "Expected"},
        {"signal": "Structured data present", "us": "Yes" if types_union else "No", "benchmark": "Expected"},
        {"signal": "Open Graph coverage", "us": "Yes" if og_ok == len(pages) and pages else "Partial/No",
         "benchmark": "Expected"},
        {"signal": "Location modifiers in titles", "us": "Yes" if local.get("location_in_titles") else "No",
         "benchmark": "Expected for local/geo queries"},
        {"signal": "Mobile CWV passing", "us": "Yes" if psi and _metric_ok(psi.get("lcp"), "lcp") else "No / Unknown",
         "benchmark": "LCP ≤ 2.5s"},
        {"signal": "BreadcrumbList schema", "us": "Yes" if "BreadcrumbList" in types_union else "No",
         "benchmark": "Expected"},
    ]

    return {
        "technical_checklist": technical_checklist,
        "onpage_table": onpage_table,
        "schema_table": schema_table,
        "social_table": social_table,
        "offpage_table": offpage_table,
        "local_table": local_table,
        "keyword_table": keyword_table,
        "competitor_table": competitor_table,
    }


def _metric_ok(value: Any, kind: str) -> bool:
    if value is None:
        return False
    m = re.search(r"([\d.]+)", str(value))
    if not m:
        return False
    n = float(m.group(1))
    if kind == "lcp":
        return n <= 2.5
    if kind == "cls":
        return n <= 0.1
    return False


def _build_roadmap(enriched: list[dict]) -> dict:
    # A roadmap is a list of work, so coverage notes are not on it. "Off-page authority not
    # measured in this crawl" was scheduled under Do This Week, where it read as a task; it
    # is a disclosure about the audit's reach, and it stays in the findings that carry that.
    sorted_issues = sorted(
        [e for e in enriched
         if not e.get("coverage_note") and e.get("verified", True)],
        key=lambda x: (
            {"P1": 0, "P2": 1, "P3": 2}.get(x.get("priority") or "P3", 3),
            {"critical": 0, "warning": 1, "info": 2}.get(x.get("severity") or "info", 3),
        ),
    )
    flat = [{
        "priority": e.get("priority") or "P3",
        "category": e.get("category"),
        "action": e.get("title"),
        "effort": e.get("effort"),
        "owner": e.get("owner") or e.get("ready_for"),
        "impact": e.get("impact") or f"+{e.get('score_impact', 0)} potential",
        "severity": e.get("severity"),
        # A horizon is a statement about TIME, so effort decides it and severity does not.
        # Requiring P1 as well meant no warning could ever be a quick win however small,
        # which emptied the tier and triggered the fallback below; and it let a critical
        # that takes a sprint sit under "do this week".
        "horizon": (
            "quick" if (e.get("effort") or "").startswith("Low")
            else "long" if (e.get("effort") or "") == "High"
            else "medium"
        ),
    } for e in sorted_issues]

    # No topping-up. The tiers used to fall back to `flat[:5]` when nothing qualified as
    # quick, which listed five issues that also appear in their real tier - the same item
    # under "Do This Week" and again under "90+ Days" - and put High-effort work in the
    # week bucket. Each issue belongs to exactly one horizon, and an empty tier is a fact.
    return {
        "flat": flat,
        "quick": [f for f in flat if f["horizon"] == "quick"][:10],
        "medium": [f for f in flat if f["horizon"] == "medium"][:10],
        "long": [f for f in flat if f["horizon"] == "long"][:10],
    }


def _build_code_fixes(enriched: list[dict], host: str, tech_stack: str | None) -> list[dict]:
    """Appendix of copy-paste snippets from schema_code + common CWV fixes."""
    out: list[dict] = []
    seen = set()
    for e in enriched:
        code = e.get("schema_code")
        if not code:
            continue
        key = code[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "title": e.get("title") or "Schema fix",
            "lang": "json" if "script" in code or code.strip().startswith("{") else "html",
            "label": e.get("code_label") or "RECOMMENDED JSON-LD — ADD TO PAGE <HEAD>",
            "code": code,
        })
    # Generic CWV snippets used to be appended here whenever any performance issue existed:
    # a preload for "/hero.webp" and an <img> for "/logo.svg", neither of which any site
    # serves. Sitting in the same appendix as the real snippet, they contradicted it - the
    # reader saw the observed hero named correctly above, then a block telling them to
    # preload a different, non-existent file. A findings-derived snippet already covers
    # every case where the report knows the actual file; where it does not, an invented
    # filename is worse than no appendix entry.
    return out[:16]


def _executive_html_spec(preview: dict, clean: str, page_count: int) -> dict:
    """Monday-style executive HTML for download."""
    scores = [{"label": s["label"], "value": s["value"]} for s in preview.get("scores") or []]
    sections: list[dict] = [
        {
            "heading": "Executive Summary",
            "icon": "📊",
            "note": preview.get("summary_blurb") or "",
            "items": [
                {"label": "Key Strengths", "status": "pass",
                 "detail": " · ".join(preview.get("strengths") or []) or "—"},
                {"label": "Critical Gaps", "status": "issue",
                 "detail": " · ".join(preview.get("gaps") or [])
                           or "None - no critical issues found in this crawl"},
                {"label": "Quick Wins (This Week)", "status": "warning",
                 "detail": " · ".join(i.get("title", "") for i in (preview.get("quick_wins") or []))
                           or "None - every open issue needs more than a week"},
                {"label": "Longer-Term Fixes", "status": "info",
                 "detail": " · ".join(preview.get("long_term_wins") or []) or "—"},
            ],
        },
    ]
    for cat in preview.get("categories") or []:
        if cat.get("id") == "overall":
            continue
        items = []
        for p in cat.get("present") or []:
            items.append({"label": p.get("title"), "status": "pass", "detail": p.get("detail") or ""})
        for iss in cat.get("issues") or []:
            sev = (iss.get("severity") or "warning").lower()
            st = "issue" if sev == "critical" else "warning" if sev == "warning" else "info"
            items.append({"label": iss.get("title"), "status": st, "detail": iss.get("detail") or ""})
        sections.append({
            "heading": f"{cat.get('index', '')}. {cat.get('name')} — Score {cat.get('score')}/100",
            "icon": cat.get("icon") or "📄",
            "note": cat.get("status") or "",
            "items": items or [{"label": "No findings in this category", "status": "info", "detail": ""}],
        })

    counts = preview.get("counts") or {}
    action_plan = [
        {
            "priority": "high",
            "action": i["title"],
            "when": "This week",
            "impact": f"+{i.get('score_impact')} potential",
        }
        for i in (preview.get("top_critical") or [])[:5]
    ]
    return {
        "title": f"SEO Executive Report — {clean}",
        "subtitle": f"{page_count} pages · {counts.get('critical', 0)} critical · "
                    f"{counts.get('warnings', 0)} warnings · founder glance",
        "score": preview.get("overall"),
        "score_label": "Overall SEO health",
        "scores": scores,
        "summary": [
            f"Grade {preview.get('grade')} — {preview.get('overall_label')}",
            preview.get("summary_blurb") or "",
            "Ask for the Deep Dive report for evidence and step-by-step fixes.",
        ],
        "stats": [
            {"label": "Overall", "value": f"{preview.get('overall')}/100"},
            {"label": "Critical", "value": str(counts.get("critical", 0))},
            {"label": "Warnings", "value": str(counts.get("warnings", 0))},
            {"label": "Pages", "value": str(page_count)},
        ],
        "sections": sections,
        "action_plan": action_plan,
        "footer": "Executive Report · Detected by Reese (SEO Specialist) · Zavorik AI",
        "report_variant": "seo_executive",
    }


def _deep_dive_html_spec(
    url: str, clean: str, host: str, facts: dict, pages: list, psi: dict | None,
    issues: list[dict], scores: list[dict], overall: int, rb: dict, sm: dict, canon_ok: bool,
) -> dict:
    """Full implementation report — expandable-equivalent HTML for download."""
    n = max(1, len(pages))
    sev_to_status = {"critical": "issue", "warning": "warning", "info": "info"}
    sections: list[dict] = []

    # CWV
    cwv: list[dict] = []
    if psi:
        for lbl, key in [
            ("LCP (lab)", "lcp"), ("FCP (lab)", "fcp"), ("CLS (lab)", "cls"), ("TBT (lab)", "tbt"),
        ]:
            if psi.get(key) is not None:
                cwv.append({"label": lbl, "status": "info", "detail": str(psi[key])})
        if psi.get("field_lcp_ms"):
            v = psi["field_lcp_ms"] / 1000
            st = "pass" if v < 2.5 else "warning" if v < 4 else "issue"
            cwv.insert(0, {"label": "Largest Contentful Paint (LCP)", "status": st,
                           "detail": f"{round(v, 3)} s"})
    if cwv:
        sections.append({"heading": "Core Web Vitals", "icon": "⚡",
                         "note": "Real-user field data where available, else lab.", "items": cwv})

    sections.append({"heading": "Technical foundation", "icon": "⚙️", "items": [
        {"label": "HTTPS", "status": "pass" if url.lower().startswith("https") else "issue",
         "detail": "Served over HTTPS" if url.lower().startswith("https") else "Not secured"},
        {"label": "robots.txt", "status": "pass" if rb.get("exists") else "warning",
         "detail": "Present and readable" if rb.get("exists") else "Not found"},
        {"label": "XML sitemap", "status": "pass" if sm.get("reachable") else "warning",
         "detail": f"Reachable - {sm.get('url_count')} URLs" if sm.get("reachable") else "Not reachable"},
        {"label": "Canonical consistency", "status": "pass" if canon_ok else "issue",
         "detail": "Canonicals match host" if canon_ok else "Canonical host mismatch"},
    ]})

    # Per-issue deep cards
    for e in issues:
        item: dict[str, Any] = {
            "label": e["title"],
            "status": sev_to_status.get(e.get("severity"), "info"),
            "detail": (
                f"{e.get('category')} · Severity: {e.get('severity')} · "
                f"Score impact: −{e.get('score_impact')} · "
                f"Affected: {', '.join((e.get('affected_pages') or [])[:4])}\n"
                f"Why: {e.get('why_matters')}\n"
                f"Evidence: {e.get('evidence')}\n"
                f"Fix: {' → '.join(e.get('fix_steps') or [])}\n"
                f"Detected by {e.get('detected_by', {}).get('name')}"
                + (f" · Ready for {e.get('ready_for')}" if e.get("ready_for") else "")
            ),
            "impact": e.get("impact"),
            "effort": e.get("effort"),
        }
        if e.get("schema_code"):
            item["code"] = e["schema_code"]
            item["code_lang"] = "json"
            item["recommended"] = "Paste into a <script type=\"application/ld+json\"> block"
        sections.append({
            "heading": e["title"][:80],
            "icon": "🔍",
            "status": item["status"],
            "note": f"{e.get('category')} · −{e.get('score_impact')} potential",
            "items": [item],
        })

    # Meta table (compact)
    meta_rows = []
    for p in pages:
        u = _short(p.get("url"))
        meta_rows.append([
            u, p.get("title_length") or 0, p.get("meta_description_length") or 0,
            "yes" if (p.get("og_title") or p.get("og_image")) else "no",
            "yes" if p.get("twitter_card") else "no",
        ])
    if meta_rows:
        sections.append({
            "heading": "Meta tags by page", "icon": "🏷️",
            "table": {"headers": ["Page", "Title len", "Meta len", "OG", "Twitter"], "rows": meta_rows},
        })

    schema_counter: Counter = Counter()
    for p in pages:
        for t in p.get("jsonld_types") or []:
            schema_counter[t] += 1
    if schema_counter:
        sections.append({
            "heading": "Structured data", "icon": "🧩",
            "chart": {"type": "pie", "data": [{"label": k, "value": v}
                                              for k, v in schema_counter.most_common()]},
        })

    when = {"critical": "Today", "warning": "This week", "info": "Later"}
    plan = sorted(issues, key=lambda i: {"critical": 0, "warning": 1, "info": 2}.get(i.get("severity"), 3))
    action_plan = [{
        "priority": "high" if i.get("severity") == "critical" else
                    "medium" if i.get("severity") == "warning" else "low",
        "action": i.get("recommendation") or i.get("title"),
        "when": when.get(i.get("severity"), "Later"),
        "impact": i.get("impact"),
    } for i in plan]

    return {
        "title": f"SEO Deep Dive — {clean}",
        "subtitle": f"{len(pages)} pages · {len(issues)} issues · implementation guide",
        "score": overall,
        "score_label": "Overall SEO health",
        "scores": [{"label": s["label"], "value": s["value"]} for s in scores],
        "sections": sections,
        "action_plan": action_plan,
        "footer": "Deep Dive · Detected by Reese (SEO Specialist) · Zavorik AI",
        "report_variant": "seo_deep_dive",
    }
