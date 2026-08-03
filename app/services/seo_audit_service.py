"""
SEO facts - what the site ACTUALLY serves, fetched rather than guessed.

The audit tool previously had two inputs: real PageSpeed numbers, and a web search
for "site:<url> SEO issues" that returns nothing for any site Google has not indexed
yet. Everything else in the report came from the model, so a brand new deployment was
told it had no sitemap, that robots.txt was blocking its CSS, and that it carried no
structured data. All three were false, and the one real problem - a robots.txt
pointing its Sitemap line at a domain that was not serving the site yet - went
unmentioned, because nothing had looked.

This gathers only what can be read off the wire: status codes, head tags, the robots
file, whether the sitemap it advertises actually resolves. It draws no conclusions.
Judging what matters stays with the agent, which is the part a model is good at; what
it cannot do is observe a page it never requested.
"""

from __future__ import annotations

import re
from datetime import datetime
from html import unescape as _unescape
from urllib.parse import urljoin, urlparse

from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_UA = {"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"}
_TIMEOUT = 15
MAX_PAGES = 20
#: Child sitemaps to follow from an index. Enough to reach a real spread of the
#: site without turning one audit into a hundred requests.
MAX_SITEMAP_CHILDREN = 5
#: Extensions a sitemap may legitimately list that are not web pages. An audit is about
#: pages; a PDF or a feed judged as one fails every on-page check by construction.
NOT_A_PAGE = (".xml", ".pdf", ".json", ".txt", ".rss", ".atom", ".csv", ".zip",
              ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
              ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".mp4", ".mp3")

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_META = re.compile(r"<meta\s+[^>]*>", re.I)
_ATTR = re.compile(r'(\w[\w:-]*)\s*=\s*["\']([^"\']*)["\']')
_CANONICAL = re.compile(r'<link\s+[^>]*rel=["\']canonical["\'][^>]*>', re.I)
_HREF = re.compile(r'href=["\']([^"\']+)["\']', re.I)
_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_H2 = re.compile(r"<h2[^>]*>(.*?)</h2>", re.I | re.S)
_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)
_H4 = re.compile(r"<h4[^>]*>(.*?)</h4>", re.I | re.S)
_H5 = re.compile(r"<h5[^>]*>(.*?)</h5>", re.I | re.S)
_H6 = re.compile(r"<h6[^>]*>(.*?)</h6>", re.I | re.S)
# The heading levels in the order they appear. Counts alone cannot see an outline that
# skips a level - a page going H2 straight to H4 has the same six counts as one that does
# not - and the skip is the fault: it tells a crawler the H4 sits under a section that was
# never opened. H1 and H2 presence were checked, H3 and H4 not at all.
_H_ANY = re.compile(r"<h([1-6])\b[^>]*>", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_ALT_VALUE = re.compile(r'alt=["\']([^"\']*)["\']', re.I)
# Everything that carries no reading copy. Counting words without stripping these first
# scores a script-heavy page as long-form, which is the opposite of the truth.
_NONTEXT = re.compile(r"<(script|style|noscript|svg|template)[^>]*>.*?</\1>", re.I | re.S)
_JSONLD = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")
# Where one block of text ends and the next begins. Everything a browser renders on its
# own line: replacing these with a space is what glued a nav label to the heading under it.
_BLOCKS = (r"p|div|li|ul|ol|h[1-6]|section|article|header|footer|nav|aside|main|"
           r"td|th|tr|table|blockquote|figcaption|label|button")
# A block boundary is where a block ENDS or where the next one BEGINS. Closing tags alone
# missed the common badge-then-heading shape - <span>Did</span><h4>Drafted a summary</h4>
# has no closing block tag between the two, so they arrived as one sentence and came back
# as "after the auxiliary verb 'do', use the base form of a verb". The page never wrote
# that sentence; our stripping did.
_BLOCK_END = re.compile(
    rf"</(?:{_BLOCKS}|a)\s*>|<(?:{_BLOCKS})\b[^>]*>|<br\s*/?>", re.I,
)
# A break the markup made mid-sentence: the line above did not close a sentence and the
# line below opens lower-case, so the two are one sentence that a <br> happened to wrap.
_WRAPPED = re.compile(r"(?<=[^.!?:•\-–—\n])\n(?=[a-z])")
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)
_URL_BLOCK = re.compile(r"<url\b[^>]*>(.*?)</url>", re.I | re.S)
_LASTMOD = re.compile(r"<lastmod>\s*([^<\s]+)\s*</lastmod>", re.I)
# A sitemap INDEX lists other sitemaps; only a urlset lists pages. Both use <loc>, so
# nothing but the wrapper tells them apart - and read as pages, monday.com's index made
# the audit crawl six XML files and report that "6 of 7 pages have no meta description".
_SITEMAP_BLOCK = re.compile(r"<sitemap\b[^>]*>(.*?)</sitemap>", re.I | re.S)


_SCRIPTS = re.compile(r"<script[^>]*>(.*?)</script>", re.I | re.S)
# A quoted string long enough, and spaced enough, to be prose rather than a class name,
# a URL, a module id or a CSS rule. Framework payloads are mostly the latter.
_PROSE_LITERAL = re.compile(r'"((?:[^"\\]|\\.){40,600})"')


def _hydration_text(html: str, already_visible: str) -> str:
    """Copy a JS-rendering crawler would see that this HTML does not paint on its own.

    A page built on a streaming framework ships most of its copy as hydration data inside
    script tags, not as markup. Counting only the markup called a 4,000-word homepage
    "thin content at 279 words" - a verdict about the site that was really a fact about
    our fetcher. Googlebot renders JavaScript, so it reads the whole page; a report that
    does not cannot tell a genuinely empty page from a client-rendered one.

    Nothing here is framework-specific: Next.js, Nuxt, SvelteKit and Remix all embed their
    copy as JSON string literals, so long spaced literals are extracted and counted. Text
    already painted in the markup is excluded, so the two counts never overlap.
    """
    payload = " ".join(_SCRIPTS.findall(html or ""))
    if not payload:
        return ""
    payload = (payload.replace("\\u003c", "<").replace("\\u003e", ">")
               .replace('\\"', '"').replace("\\n", " ").replace("\\/", "/"))
    seen = already_visible.lower()
    out, taken = [], set()
    for lit in _PROSE_LITERAL.findall(payload):
        # Prose has spaces and is mostly letters; ids, URLs and CSS are neither.
        if lit.count(" ") < 5 or "://" in lit:
            continue
        letters = sum(c.isalpha() or c.isspace() for c in lit)
        if letters / len(lit) < 0.85:
            continue
        key = lit[:40].lower()
        if key in seen or key in taken:       # already painted, or already collected
            continue
        taken.add(key)
        out.append(_unescape(lit))
    return " ".join(out)


def _hydration_words(html: str, already_visible: str) -> int:
    return len(_hydration_text(html, already_visible).split())


def _hero_image(html: str, page_url: str) -> dict | None:
    """The page's likely LCP image, read off the served HTML.

    Lighthouse names the true LCP element, but that needs a PageSpeed key and the keyless
    endpoint rate-limits, so the report cannot depend on it. What the HTML does say is
    which image the document paints first, and in practice that is the LCP candidate.

    It is reported as a candidate rather than a measurement, and only the attributes that
    ARE facts about it - whether it carries fetchpriority, dimensions, or lazy loading -
    are used to judge it. Icons, logos and tracking pixels are skipped: they are never the
    largest paint, and naming one would send the reader to fix the wrong file.
    """
    for tag in _IMG.findall(html):
        src = (m.group(1).strip() if (m := re.search(r'\bsrc=["\']([^"\']+)', tag, re.I)) else "")
        if not src or src.startswith("data:"):
            continue
        low = src.lower()
        if low.endswith(".svg") or any(w in low for w in ("logo", "icon", "favicon", "sprite")):
            continue
        loading = (m.group(1).lower()
                   if (m := re.search(r'\bloading=["\']([^"\']+)', tag, re.I)) else "")
        return {
            "src": urljoin(page_url, src),
            "alt": (m.group(1).strip()
                    if (m := re.search(r'\balt=["\']([^"\']*)', tag, re.I)) else ""),
            "has_dimensions": bool(re.search(r'\bwidth\s*=', tag, re.I)
                                   and re.search(r'\bheight\s*=', tag, re.I)),
            "fetchpriority": bool(re.search(r'\bfetchpriority\s*=\s*["\']?high', tag, re.I)),
            "lazy": loading == "lazy",
        }
    return None


def _lastmod_span_seconds(values: list[str]) -> float | None:
    """Seconds between the oldest and newest <lastmod>, or None if undatable.

    Sitemaps carry either a full timestamp or a bare date; both are parsed, and a mixed
    or unparseable set simply yields None rather than a guess.
    """
    stamps = []
    for v in values:
        try:
            stamps.append(datetime.fromisoformat(v.strip().replace("Z", "+00:00")))
        except ValueError:
            continue
    if len(stamps) < 2:
        return None
    aware = [s for s in stamps if s.tzinfo]
    naive = [s for s in stamps if not s.tzinfo]
    if aware and naive:          # can't subtract across the two without inventing a zone
        return None
    return (max(stamps) - min(stamps)).total_seconds()


def _text(html: str) -> str:
    """Visible text from an HTML fragment: tags removed AND entities decoded.

    Without the decode, every title/description/heading kept its source escaping and that
    string is what gets stored, exported and displayed - a spreadsheet cell read
    "Digital Marketing &amp; Technology Company". Decoding here rather than at each
    consumer keeps one clean value everywhere; the HTML report re-escapes on render, which
    is the correct direction (store text, escape at output).

    Runs of whitespace are collapsed because they are ours, not the site's: every tag is
    replaced by a space, so a nav of twenty links leaves twenty spaces in a row. Fed to a
    grammar checker that text produced 242 "you repeated a whitespace" and "too many
    consecutive spaces" findings, which were reported to the founder as their own copy
    needing 364 corrections. We were grading our own tag-stripping.

    Block boundaries survive as line breaks for the same reason. Flattened to spaces, a nav
    item and the heading below it become one sentence - "Services Services" was reported as
    a repeated word, and text that never touches on the page ran together into sentences
    nobody wrote, which is also what a readability score was being computed from. The
    boundary between two blocks is a fact about the page, so it is kept.

    Kept, but not trusted blindly: a <br> or a wrapping link inside a sentence is a LAYOUT
    break, not a sentence break, and splitting there left "It doesn't wait" / "to be asked."
    as two paragraphs - the second of which a grammar checker duly reported for not starting
    with a capital. English says which it was: a line that opens lower-case continues the
    line above unless that line already closed a sentence. That is a property of the prose,
    so it holds for any page and any markup, where a list of inline tags would not.
    """
    text = _BLOCK_END.sub("\n", html or "")
    text = _unescape(_TAGS.sub(" ", text))
    text = re.sub(r"[^\S\n]+", " ", text)          # runs of spaces, but not the newlines
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    return _WRAPPED.sub(" ", text)


def _own_places(pages: list[dict], contact: dict | None) -> set[str]:
    """The places this site says it is in, from its own address - never a list of cities.

    Whether a title carries a geo modifier was decided against a fixed
    india|usa|uk|delhi|mumbai|london pattern, which answers the question only for the
    handful of places on it. A firm in Ahmedabad, Toronto or Lyon was told none of its
    titles named a location while its address sat in its own footer and its own
    LocalBusiness schema. What a geo modifier means is "the place this business serves",
    and the site is the authority on that.

    Schema first, because addressLocality/Region/Country are declared, not inferred. The
    visible address is the fallback: its last components before the postcode are the
    locality and region in every common address format.
    """
    places: set[str] = set()
    for p in pages:
        places |= {str(v).strip() for v in (p.get("jsonld_places") or []) if str(v).strip()}
    hint = ((contact or {}).get("address_hint") or "").strip()
    if hint:
        # Drop the postcode and any building/street number, then keep the named components
        # - "Sahibzada Ajit Singh Nagar", "Punjab".
        cleaned = re.sub(r"\b\d[\d\s-]{2,}\b", " ", hint)
        for part in re.split(r"[,\n]", cleaned):
            part = part.strip(" .-")
            if len(part) >= 4 and re.search(r"[A-Za-z]", part):
                places.add(part)
    # addressCountry is an ISO 3166 code by specification - "IN", not "India" - so the
    # country a site declares never matched a title that spells it out. Resolved through the
    # standard rather than a hand-written table, so it holds for every country.
    out: set[str] = set()
    for place in places:
        if re.fullmatch(r"[A-Za-z]{2}", place):
            try:
                from babel import Locale
                name = Locale("en").territories.get(place.upper())
            except Exception:
                name = None
            if name:
                out.add(name)
            continue
        out.add(place)
    # A place has to be distinctive enough to match on: a street component like "Sector 82"
    # or "Industrial Area" appears in addresses everywhere and would credit any title that
    # happened to contain the word.
    return {p for p in out if len(p) >= 4 and not re.search(r"\d", p)}


def _titles_name_a_place(title: str | None, places: set[str]) -> bool:
    t = (title or "").lower()
    if not t or not places:
        return False
    return any(re.search(rf"\b{re.escape(p.lower())}\b", t) for p in places)


def _line(html: str) -> str:
    """`_text` for a value that is one line by definition - a title, a heading.

    Block boundaries matter when reading a page as prose; inside a single heading they are
    just markup. A heading written <h2>Your command<br>centre</h2> is one heading, and
    storing it as two lines would put a line break through a title in the report and in
    every export made from it.
    """
    return re.sub(r"\s*\n\s*", " ", _text(html))


def _metas(html: str) -> dict:
    """name/property -> content for every meta tag on the page."""
    out: dict[str, str] = {}
    for tag in _META.findall(html or ""):
        attrs = {k.lower(): v for k, v in _ATTR.findall(tag)}
        key = attrs.get("name") or attrs.get("property")
        if key:
            out[key.lower()] = attrs.get("content", "")
    return out


class SeoAuditService:

    def gather(self, url: str, max_pages: int = MAX_PAGES) -> dict:
        base = self._normalize(url)
        if not base:
            return {"error": "invalid url"}
        facts: dict = {"base_url": base}
        facts["robots"] = self._robots(base)
        facts["sitemap"] = self._sitemap(base, facts["robots"].get("sitemaps") or [])

        pages_to_check = [base] + [u for u in (facts["sitemap"].get("sample_urls") or [])
                                   if u != base][: max_pages - 1]
        # Deduplicated on the FINAL url, after redirects. The entry url and the sitemap
        # entry for the same page differ by a "www." that a redirect then resolves, so the
        # homepage was fetched twice and appeared twice in the results - which made its
        # title and meta description duplicates of themselves, and the audit reported
        # "duplicate title tags" and "duplicate meta descriptions" on a site that has
        # neither. It also inflated the page count and skewed every per-page average.
        fetched: dict[str, dict] = {}
        for u in pages_to_check:
            page = self._page(u)
            key = (page.get("url") or u).rstrip("/").lower()
            if key not in fetched:
                fetched[key] = page
        facts["pages"] = list(fetched.values())

        # Duplicate titles/descriptions across pages are the classic on-page fault, and
        # they can only be seen by comparing pages, not by inspecting one.
        ok = [p for p in facts["pages"] if p.get("status") == 200]
        facts["duplicate_titles"] = self._dupes(p.get("title") for p in ok)
        facts["duplicate_descriptions"] = self._dupes(p.get("meta_description") for p in ok)
        facts["pages_checked"] = len(facts["pages"])
        # Nothing was reachable. A typo'd domain - "nucloeanalytics.com" for
        # nucleoanalytics.com - was still graded 27/100 with an F, "HTTPS Enabled" and
        # "Canonical Host Consistent" ticked off, category scores for On-Page, Content,
        # Schema and Keywords, and three fixes to raise it to 33. All of it about a site
        # that does not exist. There is nothing to audit and saying so is the whole answer.
        if not ok:
            reasons = sorted({str(p.get("error") or f"HTTP {p.get('status')}")
                              for p in facts["pages"]})
            return {"error": "site_unreachable", "base_url": base,
                    "detail": f"No page at {base} could be fetched"
                              + (f": {reasons[0][:120]}" if reasons else ".")}
        home_html = ""
        if ok:
            # Re-fetch homepage body only when we need NAP / stack signals (cheap, one page).
            try:
                hr = get_client().get(
                    ok[0]["url"], timeout=_TIMEOUT, headers=_UA, follow_redirects=True,
                )
                home_html = hr.text if hr.status_code == 200 else ""
            except Exception:
                home_html = ""
        facts["tech_stack"] = self._detect_tech(home_html, ok[0] if ok else {})
        facts["contact"] = self._detect_contact(home_html)
        facts["local_signals"] = {
            "has_phone": bool((facts["contact"] or {}).get("phone")),
            "has_email": bool((facts["contact"] or {}).get("email")),
            "has_address_hint": bool((facts["contact"] or {}).get("address_hint")),
            "has_maps_link": bool(re.search(r"maps\.google|google\.com/maps|goo\.gl/maps", home_html or "", re.I)),
            "has_localbusiness_schema": any(
                "LocalBusiness" in (p.get("jsonld_types") or [])
                or "ProfessionalService" in (p.get("jsonld_types") or [])
                for p in ok
            ),
            "places_served": sorted(_own_places(ok, facts["contact"])),
            "location_in_titles": any(
                _titles_name_a_place(p.get("title"), _own_places(ok, facts["contact"]))
                for p in ok
            ),
            # Per page, so the report can say WHICH titles carry it rather than reducing the
            # whole site to one yes/no - a single geo title made "Location in titles:
            # Present" while nineteen other pages were each told to add one.
            "titles_with_location": [
                p.get("url") for p in ok
                if _titles_name_a_place(p.get("title"), _own_places(ok, facts["contact"]))
            ],
        }
        return facts

    # ── Pieces ────────────────────────────────────────────────────────────────

    def _page(self, url: str) -> dict:
        try:
            r = get_client().get(url, timeout=_TIMEOUT, headers=_UA, follow_redirects=True)
        except Exception as e:
            return {"url": url, "status": None, "error": str(e)[:120]}
        html = r.text if r.status_code == 200 else ""
        metas = _metas(html)
        title = _line((_TITLE.search(html) or [None, ""])[1]) if _TITLE.search(html) else ""
        canon = ""
        cm = _CANONICAL.search(html)
        if cm:
            hrefs = _HREF.findall(cm.group(0))
            canon = hrefs[0] if hrefs else ""
        jsonld_types: list[str] = []
        # The place names the site publishes about ITSELF, taken from its own PostalAddress
        # rather than from a list of cities someone thought to write down. A hardcoded
        # india|delhi|mumbai|london list answers "does this title name a location" only for
        # the handful of places on it: a firm in Ahmedabad, Toronto or Lyon was told none of
        # its titles carried a geo modifier while its address sat in the footer. Schema is
        # the site's own declaration, so it works wherever the business is.
        jsonld_places: list[str] = []
        for block in _JSONLD.findall(html):
            jsonld_types += [t for t in re.findall(r'"@type"\s*:\s*"([^"]+)"', block)]
            jsonld_places += [
                v.strip() for v in re.findall(
                    r'"address(?:Locality|Region|Country)"\s*:\s*"([^"]{2,60})"', block)
            ]
        desc = metas.get("description", "")
        # Image alt coverage + link split (internal vs external) - the signals monday's
        # audit reports, computed off the real HTML here so the report can show them.
        from urllib.parse import urlparse as _urlparse
        imgs = _IMG.findall(html)
        alt_values = [m.group(1).strip() for t in imgs if (m := _ALT_VALUE.search(t))]
        img_with_alt = sum(1 for v in alt_values if v)
        host = _urlparse(str(r.url)).netloc
        hero = _hero_image(html, str(r.url))
        _visible = _text(_NONTEXT.sub(" ", html))
        visible_words = len(_visible.split())
        hydrated_words = _hydration_words(html, _visible)
        preloaded = {
            (m.group(1) or "").split("?")[0]
            for m in re.finditer(r'<link[^>]+rel=["\']preload["\'][^>]*href=["\']([^"\']+)', html, re.I)
        }
        unsized = sum(
            1 for t in imgs
            if not (re.search(r'\bwidth\s*=', t, re.I) and re.search(r'\bheight\s*=', t, re.I))
        )
        internal_links = external_links = 0
        for h in _HREF.findall(html):
            if h.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            net = _urlparse(h).netloc
            if h.startswith("/") or not net or net == host:
                internal_links += 1
            elif h.startswith("http"):
                external_links += 1
        return {
            "url": str(r.url),
            "status": r.status_code,
            "title": title[:200],
            "title_length": len(title),
            "meta_description": desc[:300],
            "meta_description_length": len(desc),
            "canonical": canon,
            "has_viewport": "viewport" in metas,
            "robots_meta": metas.get("robots", ""),
            "og_title": metas.get("og:title", "")[:120],
            "og_image": bool(metas.get("og:image")),
            "twitter_card": bool(metas.get("twitter:card")),
            "h1_count": len(_H1.findall(html)),
            "h1_text": _line((_H1.findall(html) or [""])[0])[:180],
            "h2_count": len(_H2.findall(html)),
            "h3_count": len(_H3.findall(html)),
            "h4_count": len(_H4.findall(html)),
            "h5_count": len(_H5.findall(html)),
            "h6_count": len(_H6.findall(html)),
            "h2_sample": [_line(h)[:70] for h in _H2.findall(html)[:8]],
            # Levels in document order, so a skipped one can be seen. Capped because the
            # first few dozen headings settle the outline and the rest only repeat it.
            "heading_order": [int(m) for m in _H_ANY.findall(html)[:60]],
            "img_count": len(imgs),
            "img_with_alt": img_with_alt,
            "duplicate_alt_values": self._dupes(alt_values),
            # The real hero file, so a fix can name it instead of a placeholder. A report
            # that says 'preload /hero.webp' when the page serves /homebgimg/herobg.webp
            # is a template the reader still has to do the work of applying.
            "hero_image": hero,
            "hero_preloaded": bool(hero and hero.get("src")
                                   and hero["src"].split("?")[0] in preloaded),
            "images_without_dimensions": unsized,
            "internal_links": internal_links,
            "external_links": external_links,
            "has_breadcrumb": bool(re.search(
                r'(?:aria-label=["\']breadcrumb|class=["\'][^"\']*breadcrumb|BreadcrumbList)',
                html, re.I,
            )),
            "has_visible_date": bool(re.search(
                r'(?:published|updated|last modified|datePublished|dateModified)[^<]{0,40}'
                r'(?:20\d{2}|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)',
                html, re.I,
            )),
            # Measured, not estimated. This is the number a content brief is built on
            # ("how long to beat them"), and it was previously the model's guess about a
            # page it had never opened.
            #
            # `word_count` is what Googlebot reads, which means markup PLUS the copy a
            # streaming framework ships as hydration data - Googlebot renders JavaScript.
            # The server-only figure is kept beside it because the two differing is itself
            # worth knowing: it means the text depends on JS executing.
            "word_count": visible_words + hydrated_words,
            "server_rendered_word_count": visible_words,
            "client_rendered_word_count": hydrated_words,
            "client_rendered": hydrated_words > visible_words,
            "jsonld_types": sorted(set(jsonld_types)),
            "jsonld_places": sorted({p for p in jsonld_places if p}),
            "html_bytes": len(html),
        }

    def _robots(self, base: str) -> dict:
        url = urljoin(base, "/robots.txt")
        try:
            r = get_client().get(url, timeout=_TIMEOUT, headers=_UA, follow_redirects=True)
        except Exception as e:
            return {"url": url, "status": None, "error": str(e)[:120]}
        if r.status_code != 200:
            return {"url": url, "status": r.status_code, "exists": False}
        body = r.text[:8000]
        return {
            "url": url,
            "status": 200,
            "exists": True,
            "sitemaps": re.findall(r"(?im)^\s*sitemap:\s*(\S+)", body),
            "disallow_count": len(re.findall(r"(?im)^\s*disallow:\s*\S+", body)),
            # The actual rules, not just how many. Given only a count, the report said the
            # list "likely" blocked public pages and named /product and /pricing as
            # examples - neither of which appears in it. A disallow list is a short, exact
            # thing; there is no reason to reason about it from a number.
            # Kept verbatim, "$" and all: that character anchors the rule to the end of the
            # path, so "Disallow: /marketplace$" blocks /marketplace and nothing else.
            # Stripping it turned the rule into a prefix and reported /marketplace-agents
            # as blocked when it is not.
            "disallow_paths": re.findall(r"(?im)^\s*disallow:\s*(\S+)", body),
            # Allow wins over Disallow on the more specific path - that is the robots.txt
            # rule, and skipping it is how a correct file gets reported as broken. A very
            # common shape is "Disallow: /" plus "Allow: /public/", which reads as a total
            # block until the Allow lines are read too.
            "allow_paths": re.findall(r"(?im)^\s*allow:\s*(\S+)", body),
            # Only the rules that would stop rendering matter here; a Disallow on an app
            # route is intentional and must not be reported as a fault.
            "blocks_assets": bool(re.search(r"(?im)^\s*disallow:\s*/?(_next|static|assets|.*\.(css|js))",
                                            body)),
            "raw": body[:1200],
        }

    def _sitemap(self, base: str, declared: list[str]) -> dict:
        """Check the sitemap the site advertises, then the conventional path.

        A declared sitemap that does not resolve is worse than none at all: the site
        looks configured while search engines get a dead link, and nothing on the page
        reveals it.
        """
        candidates = list(dict.fromkeys(declared + [urljoin(base, "/sitemap.xml")]))
        for cand in candidates:
            try:
                r = get_client().get(cand, timeout=_TIMEOUT, headers=_UA, follow_redirects=True)
            except Exception as e:
                if cand == candidates[-1]:
                    return {"url": cand, "status": None, "reachable": False, "error": str(e)[:120],
                            "declared_in_robots": declared}
                continue
            if r.status_code == 200 and "<loc" in r.text.lower():
                blocks = _URL_BLOCK.findall(r.text)
                # Resolved against the sitemap that carried them. The spec asks for absolute
                # URLs and most sitemaps oblige, but not all: basecamp.com lists "/shapeup",
                # "/handbook", "/guides/..." - and handed to the fetcher as-is, all nineteen
                # sampled pages failed. The audit then reported on the one page that had
                # worked, the homepage, and called it a site audit of a 171-URL sitemap.
                locs = [urljoin(cand, u) for u in _LOC.findall(r.text)]
                # An index points at sitemaps, not pages. robots.txt on monday.com declares
                # /sitemap_index.xml, whose six entries are other sitemaps - and taken as
                # pages the audit crawled six XML files and reported "meta descriptions
                # missing on 6 of 7 crawled pages", "thin content: 18 words" and an
                # "article" with no publication date, scoring the site 33/100 for faults
                # that belong to its sitemap format. Following the index costs a few
                # requests and is the only way to reach the pages it is pointing at.
                index_children = 0
                if _SITEMAP_BLOCK.search(r.text):
                    index_children = len(locs)
                    child_locs: list[str] = []
                    child_blocks: list[str] = []
                    for child in locs[:MAX_SITEMAP_CHILDREN]:
                        try:
                            cr = get_client().get(child, timeout=_TIMEOUT, headers=_UA,
                                                  follow_redirects=True)
                        except Exception as e:
                            log.warning(f"sitemap child {child} failed: {e}")
                            continue
                        if cr.status_code != 200 or "<loc" not in cr.text.lower():
                            continue
                        child_locs += [urljoin(child, u) for u in _LOC.findall(cr.text)]
                        child_blocks += _URL_BLOCK.findall(cr.text)
                    if child_locs:
                        locs, blocks = child_locs, child_blocks
                lastmods = [
                    (_LASTMOD.search(block).group(1) if _LASTMOD.search(block) else None)
                    for block in blocks
                ]
                # Whatever a sitemap lists, only a web page can be audited as one.
                # duckduckgo.com's sitemap includes its hiring PDFs; graded as pages they
                # have no title, no H1, no meta description and no schema, so they fail
                # every on-page check by construction and pull the score down for it.
                locs = [u for u in locs
                        if not urlparse(u).path.lower().endswith(NOT_A_PAGE)]
                samples = self._representative_urls(locs, MAX_PAGES)
                present = [x for x in lastmods if x]
                span = _lastmod_span_seconds(present)
                return {"url": cand, "status": 200, "reachable": True, "url_count": len(locs),
                        "sample_urls": samples, "declared_in_robots": declared,
                        # So the report can say the count came from following an index
                        # rather than from one file, and never prints "7 of 6 URLs".
                        # Named in full because "is_index" read to the audit model as "is
                        # indexed by Google": it turned a perfectly normal <urlset> sitemap
                        # into the warning "Sitemap is marked as not indexed... pages may be
                        # missed by search engines" on a site that indexes fine. This flag is
                        # about the FILE FORMAT - <sitemapindex> vs <urlset> - and nothing else.
                        "is_sitemap_index_file": bool(index_children),
                        "child_sitemaps": index_children,
                        "lastmod_count": len(present),
                        "lastmod_unique_count": len(set(present)),
                        "lastmod_span_seconds": span,
                        # Whether these dates carry real per-URL edit history. Testing for one
                        # IDENTICAL value missed the common case: a build-time generator stamps
                        # every URL as it writes them, so 222 pages come out with two timestamps
                        # a millisecond apart - not identical, and just as uninformative. What
                        # actually matters is that a site's pages were not all edited inside the
                        # same minute, so the span across every date is the real signal.
                        "lastmods_build_generated": (
                            len(present) > 5 and len(present) == len(locs)
                            and span is not None and span <= 120),
                        "all_lastmods_identical": bool(present)
                        and len(present) == len(locs) and len(set(present)) == 1}
        return {"url": candidates[0] if candidates else None, "reachable": False,
                "declared_in_robots": declared,
                "note": "Declared sitemap did not resolve" if declared else "No sitemap found"}

    @staticmethod
    def _dupes(values) -> list[str]:
        seen: dict[str, int] = {}
        for v in values:
            v = (v or "").strip()
            if v:
                seen[v] = seen.get(v, 0) + 1
        # The whole value, not a 90-character prefix.
        #
        # Pages store the description as served (up to 300 chars) and the report pairs a
        # duplicate to its pages by comparing the two. Truncating here meant any description
        # longer than 90 characters could never match one - and a meta description is
        # typically 150-160 - so every duplicate description was reported as "found across
        # sampled pages" with the site's own domain as the only location, and the two pages
        # that actually clash were never named. Truncation belongs at display, where it is
        # about line length rather than identity.
        return [v for v, n in seen.items() if n > 1]

    @staticmethod
    def _representative_urls(urls: list[str], limit: int) -> list[str]:
        """Sample ACROSS the site's sections, not merely the first N sitemap rows.

        Stepping evenly through the sitemap samples whatever the sitemap is mostly made of.
        Measured on a real 222-URL site whose sitemap is blog-heavy: 13 of 20 sampled pages
        were articles, /services appeared once and several sections not at all - so an
        audit of a marketing agency barely looked at its service pages, and every "N pages
        affected" count was really "N of the blog".

        Sections are the first path segment. Slots are dealt round-robin so each section is
        represented before any section gets a second page, and big sections still end up
        with proportionally more. Pages that are the only one in their segment (top-level
        articles, one-off landing pages) share a single pooled section so a site with 200
        of them cannot squeeze the real sections out.
        """
        if len(urls) <= limit:
            return urls

        groups: dict[str, list[str]] = {}
        for u in urls:
            parts = [p for p in urlparse(u).path.split("/") if p]
            groups.setdefault(parts[0].lower() if parts else "", []).append(u)

        # Sections proper vs the long tail of one-off pages, pooled together.
        sections = {k: v for k, v in groups.items() if len(v) > 1}
        pooled = [u for k, v in groups.items() if len(v) <= 1 for u in v]
        if pooled:
            sections.setdefault("_other", []).extend(pooled)
        if not sections:
            return urls[:limit]

        # Deal one page per section per pass, so every section is seen before any is
        # deepened. Within a section, step across it rather than taking a contiguous run.
        picked: list[str] = []
        cursors = {k: 0 for k in sections}
        order = sorted(sections, key=lambda k: -len(sections[k]))
        while len(picked) < limit and any(cursors[k] < len(sections[k]) for k in order):
            for k in order:
                if len(picked) >= limit:
                    break
                items = sections[k]
                i = cursors[k]
                if i >= len(items):
                    continue
                picked.append(items[i])
                # Spread within a large section instead of walking it front-to-back.
                cursors[k] = i + max(1, len(items) // max(1, limit // max(1, len(order))))
        # Stepping inside big sections can exhaust the cursors before the quota is filled
        # (80 blog posts stepped 13 at a time yield 7 picks, not 20), which would silently
        # audit fewer pages than asked for. Top up from whatever is still unused, in
        # sitemap order, so the count is always the quota when the site can supply it.
        if len(picked) < limit:
            seen = set(picked)
            for u in urls:
                if u not in seen:
                    picked.append(u)
                    seen.add(u)
                    if len(picked) >= limit:
                        break
        return picked[:limit]

    @staticmethod
    def _detect_tech(html: str, page: dict) -> str | None:
        blob = f"{html or ''} {page.get('url') or ''}"
        if "/_next/" in blob or "__NEXT_DATA__" in blob:
            return "Next.js"
        if "wp-content" in blob or "wordpress" in blob.lower():
            return "WordPress"
        if "cdn.shopify.com" in blob:
            return "Shopify"
        gen = re.search(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', html or "", re.I)
        if gen:
            return gen.group(1)[:60]
        return None

    @staticmethod
    def _detect_contact(html: str) -> dict:
        phone = None
        email = None
        m = re.search(r'tel:([+\d][\d\s\-()]{7,})', html or "", re.I)
        if m:
            phone = re.sub(r"\s+", " ", m.group(1)).strip()[:40]
        em = re.search(r'mailto:([A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,})', html or "", re.I)
        if not em:
            em = re.search(r'([A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,})', html or "", re.I)
        if em:
            email = em.group(1)[:80]
        # Loose address hint — street/sector/zip patterns, never invent a full NAP.
        # Read from the VISIBLE text. Against raw HTML the `[^<]` run happily crossed into
        # a JSON-LD block, which has no tags to stop it, and the report printed the raw
        # fragment at the reader: a","addressLocality":"Sahibzada Ajit Singh Nagar",...
        addr = None
        visible = _text(_NONTEXT.sub(" ", html or ""))
        # Anchored to a word boundary, so the capture cannot start mid-word: it was
        # reporting "licy Contact Info 1688 Sector 82..." - the tail of "Policy" from the
        # footer link above the address.
        am = re.search(
            r'(?:address|office|hq)?[^.]{0,40}?\b(\d{1,6}[^.]{15,90}\d{5,6})',
            visible, re.I,
        )
        if am:
            addr = re.sub(r"\s+", " ", am.group(1)).strip()[:120]
        return {"phone": phone, "email": email, "address_hint": addr}

    @staticmethod
    def _normalize(url: str) -> str:
        url = (url or "").strip()
        if not url:
            return ""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc}" if p.netloc else ""
 