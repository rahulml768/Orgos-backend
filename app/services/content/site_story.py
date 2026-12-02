"""What the company's own site says about itself, in its own words, for the people who write.

The knowledge sheet (company_knowledge_service) is built for support replies and says so: no
marketing language, no positioning, 4,000 characters, the gaps marked NOT STATED. That is
right for answering "what does it cost" and thin for writing a post. Read for one company,
the sheet held 1,804 characters while its home page alone held 12,700: the lines the site
leads with, the team by name and job, how the work flows, what comes back, the offer. An
introduction written from the sheet came back as a category label - true, and nothing anyone
would stop for - and the designer, with portraits of the team in hand, could only guess who
did what.

So this reads the home page and the pages its own navigation leads to, once a week, and
keeps the site's sentences as the site wrote them. Illustrations are left out on purpose:
the sample business in a demo, the counts on a mock screen - a post that repeats those
presents an example as a result.
"""
from __future__ import annotations

import json
import os
import re
import time
from html import unescape
from urllib.parse import urljoin, urlparse

from app.core.logger import get_logger

log = get_logger(__name__)

#: Kept a week, like the site's look and pictures.
_TTL = 7 * 24 * 3600
#: Pages read besides the home page.
_MORE_PAGES = 3
#: What a page's text is cut to before the model reads it.
_PAGE_CHARS = 9000
#: The block as writers and judges see it.
BLOCK_CHARS = 6000
#: Navigation that is not about the product.
_NOT_PRODUCT = re.compile(r"log-?in|sign-?(in|up)|register|privacy|terms|cookie|legal|careers|"
                          r"jobs|deletion|status|help|support|contact|blog|news|press|changelog",
                          re.I)

_EXTRACT = """Below is the text of {company}'s own website ({pages}).

Copy out what the site says about {company}, in the site's EXACT words - quote, do not
paraphrase, do not add. Return JSON:
{{"idea": ["what the site is selling AT HEART and how it says it differs from the alternatives -
           the sentences that carry its core idea, exactly as written, at most 5"],
 "structure": [{{"name": "each part the site organises its product into (a team, department,
                 plan, product line...), as named", "status": "available / coming soon / as
                 written", "covers": "what the site says it covers, its words",
                 "lead": "who leads it, if the site says", "people": ["names the site puts in it"]}}],
 "lines": ["the headlines and taglines the site leads with, exactly as written - at most 12"],
 "team": [{{"name": "a person or AI employee the site names", "role": "their title as written",
            "does": "what the site says they do, its words, at most 20 words"}}],
 "how_it_works": ["each step as the site states it, at most 6"],
 "what_you_get": ["each thing the site says comes back to the customer, at most 14"],
 "offer": ["price, trial, plan or sign-up terms exactly as written - empty when none"]}}

Leave out every illustration: a sample or example business, demo conversations, numbers shown
on a mock screen, testimonials you cannot tell are real. Those show what
the product looks like; they are not facts about {company}.

TEXT:
{text}"""


def _text_of(html: str) -> str:
    body = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html or "", flags=re.S | re.I)
    lines = [ln.strip() for ln in unescape(re.sub(r"<[^>]+>", "\n", body)).split("\n")]
    out, seen = [], set()
    for ln in lines:
        ln = " ".join(ln.split())
        if ln and ln not in seen:      # nav and footers repeat; the first copy is enough
            seen.add(ln)
            out.append(ln)
    return "\n".join(out)


def _nav_pages(home: str, html: str) -> list[str]:
    """The site's own navigation, in order: same host, one level deep, about the product."""
    host = urlparse(home).netloc.lower().removeprefix("www.")
    head = (html or "")[: max(4000, len(html or "") // 4)]     # the header carries the nav
    out: list[str] = []
    for href in re.findall(r'<a[^>]+href="([^"#?]+)"', head, re.I):
        url = urljoin(home, href)
        p = urlparse(url)
        path = p.path.rstrip("/")
        if (p.netloc.lower().removeprefix("www.") != host or not path or path.count("/") > 1
                or "." in path.rsplit("/", 1)[-1] or _NOT_PRODUCT.search(path)):
            continue
        if url not in out:
            out.append(url)
    return out[:_MORE_PAGES]


def _read(url: str) -> str:
    from app.core.page_render import render_page
    got = render_page(url, wait_ms=5000) or {}
    return got.get("html") or ""


def _ask(prompt: str) -> dict:
    from app.services.content.prose_model import COPY_PROVIDERS, prose_complete
    raw = prose_complete([{"role": "user", "content": prompt}], temperature=0.1,
                         max_tokens=6000, providers=COPY_PROVIDERS or None,
                         reasoning_effort="low")
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        out = json.loads(m.group(0)) if m else {}
    except ValueError:
        out = {}
    return out if isinstance(out, dict) else {}


def render(story: dict, site: str = "") -> str:
    """The story as one block a writer, a judge and a designer all read."""
    if not story:
        return ""
    parts = [f"THE SITE'S OWN WORDS ({site or 'own website'}, quoted):"]
    # The idea first: told only the deliverables, a post and a picture of a company that
    # sells an organisation came back as a list of tasks.
    if story.get("idea"):
        parts.append("What it sells, at heart:\n" + "\n".join(f"- {x}" for x in story["idea"]))
    parts_of = [s for s in story.get("structure") or [] if isinstance(s, dict) and s.get("name")]
    if parts_of:
        parts.append("How it is organised:\n" + "\n".join(
            f"- {s['name']}" + (f" ({s['status']})" if s.get("status") else "")
            + (f": {s['covers']}" if s.get("covers") else "")
            + (f" - led by {s['lead']}" if s.get("lead") else "")
            + (f" - {', '.join(map(str, s['people']))}" if s.get("people") else "")
            for s in parts_of))
    if story.get("lines"):
        parts.append("Lines it leads with:\n" + "\n".join(f"- {x}" for x in story["lines"]))
    team = [t for t in story.get("team") or [] if isinstance(t, dict) and t.get("name")]
    if team:
        parts.append("The team it names:\n" + "\n".join(
            f"- {t['name']}" + (f" - {t['role']}" if t.get("role") else "")
            + (f": {t['does']}" if t.get("does") else "") for t in team))
    for key, title in (("how_it_works", "How it works"), ("what_you_get", "What comes back"),
                       ("offer", "The offer")):
        if story.get(key):
            parts.append(f"{title}:\n" + "\n".join(f"- {x}" for x in story[key]))
    return "\n".join(parts)[:BLOCK_CHARS] if len(parts) > 1 else ""


def site_story(agent, *, fetch: bool = True) -> dict:
    """The site's own words, from a week-old read or a fresh one. {} when there is none.

    `fetch=False` answers from what is saved and never reads the site - for the checks that
    run on every post, which must not wait on a browser.
    """
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    cid = getattr(agent, "company_id", None)
    if not cid:
        return {}
    cache = _STORAGE_ROOT / str(cid) / "brand" / "site_story.json"
    try:
        if cache.exists() and (not fetch or time.time() - cache.stat().st_mtime < _TTL):
            return json.loads(cache.read_text(encoding="utf-8"))
    except Exception:
        pass
    if not fetch or os.getenv("SITE_STORY_FETCH", "1") == "0":
        return {}
    try:
        site = (agent._company_website() or "").strip()
    except Exception:
        site = ""
    if not site:
        return {}
    home = site if site.startswith("http") else "https://" + site
    try:
        home_html = _read(home)
        if not home_html:
            return {}
        pages = [(home, home_html)] + [(u, _read(u)) for u in _nav_pages(home, home_html)]
        text = "\n\n".join(f"=== {u}\n{_text_of(h)[:_PAGE_CHARS]}" for u, h in pages if h)
        company = ""
        try:
            company = agent._company_name() or ""
        except Exception:
            pass
        story = _ask(_EXTRACT.format(company=company or "the company",
                                     pages=", ".join(u for u, _ in pages), text=text))
    except Exception as e:
        log.info(f"site story unreadable: {e}")
        return {}
    story = {k: v for k, v in story.items() if k in ("idea", "structure", "lines", "team",
                                                     "how_it_works", "what_you_get", "offer") and v}
    if not story:
        return {}
    story["site"] = home
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(story, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return story


def story_block(agent, *, fetch: bool = True) -> str:
    story = site_story(agent, fetch=fetch)
    return render(story, story.get("site", "")) if story else ""
