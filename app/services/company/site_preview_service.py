"""What a visitor sees after typing their website on the homepage, before any signup.

The point is to show them their own business understood: what we read they sell, a few
checks on the site that are facts rather than opinions, and what four of the team would
start on this week. It runs for anyone on the internet, so it is deliberately small - one
page read, robots.txt and llms.txt, one cheap model call - and every fetch goes through
site_reader's public-only, redirect-checked GET.
"""

from __future__ import annotations

import time
from urllib.parse import urlparse

from app.core.logger import get_logger
from app.services.analytics import site_reader
from app.services.seo.ai_visibility_service import AI_CRAWLERS, root_blocked

log = get_logger(__name__)

#: The four people whose first week the preview shows - one per thing a visitor recognises.
PLAN_PEOPLE = [
    ("reese", "Reese", "SEO Specialist"),
    ("blake", "Blake", "Content Writer"),
    ("quinn", "Quinn", "Social Media Manager"),
    ("sales-casey", "Casey", "Outreach Specialist"),
]

# The engines a visitor has heard of, so a block reads as a consequence and not a bot name.
_ENGINE_OF = {"GPTBot": "ChatGPT", "OAI-SearchBot": "ChatGPT", "ClaudeBot": "Claude",
              "PerplexityBot": "Perplexity", "Google-Extended": "Gemini"}

_CACHE_SECONDS = 24 * 3600
_cache: dict[str, tuple[float, dict]] = {}


def site_host(website: str) -> str:
    w = (website or "").strip()
    if not w:
        return ""
    if "://" not in w:
        w = "https://" + w
    host = (urlparse(w).hostname or "").lower().removeprefix("www.")
    return host if "." in host else ""


def cached(host: str) -> dict | None:
    hit = _cache.get(host)
    return hit[1] if hit and time.time() - hit[0] < _CACHE_SECONDS else None


def _small_text(url: str) -> tuple[int, str]:
    try:
        r = site_reader.get_public(url, 300_000, timeout=10)
        return r.status_code, r.text
    except Exception:
        return 0, ""


def _checks(page: dict, base: str) -> list[dict]:
    title = (page.get("title") or "").strip()
    desc = (page.get("description") or "").strip()
    out = []

    if not title:
        out.append({"id": "title", "label": "Search title", "ok": False,
                    "note": "The homepage has no title, so Google makes one up."})
    elif len(title) > 65:
        out.append({"id": "title", "label": "Search title", "ok": False,
                    "note": f"The title is {len(title)} characters and Google cuts it at about 60."})
    else:
        out.append({"id": "title", "label": "Search title", "ok": True, "note": title})

    if not desc:
        out.append({"id": "description", "label": "Search description", "ok": False,
                    "note": "No meta description, so Google picks a random line from the page."})
    elif len(desc) < 50 or len(desc) > 165:
        out.append({"id": "description", "label": "Search description", "ok": False,
                    "note": f"The description is {len(desc)} characters; about 120 to 160 reads best."})
    else:
        out.append({"id": "description", "label": "Search description", "ok": True, "note": desc})

    status, robots = _small_text(base + "/robots.txt")
    robots = robots if status == 200 and "<html" not in robots[:500].lower() else ""
    blocked = [a for a, _ in AI_CRAWLERS if robots and root_blocked(robots, a)]
    engines = sorted({_ENGINE_OF[a] for a in blocked if a in _ENGINE_OF})
    if blocked:
        out.append({"id": "ai_crawlers", "label": "AI search can read the site", "ok": False,
                    "note": "robots.txt blocks " + (", ".join(engines) if engines else ", ".join(blocked[:3]))
                            + ", so those answers cannot recommend you."})
    else:
        out.append({"id": "ai_crawlers", "label": "AI search can read the site", "ok": True,
                    "note": "ChatGPT, Claude, Perplexity and Gemini are all allowed in."})

    status, llms = _small_text(base + "/llms.txt")
    has_llms = status == 200 and "<html" not in llms[:500].lower() and len(llms.strip()) > 20
    out.append({"id": "llms_txt", "label": "llms.txt", "ok": has_llms,
                "note": "There is a summary for AI engines." if has_llms
                        else "No llms.txt, so AI engines get no summary of what you do."})

    # read_site parses the HTML as served, without running scripts - which is what most AI
    # crawlers see too.
    words = sum(len(b.split()) for b in (page.get("text_blocks") or []))
    words += sum(len(h.split()) for h in (page.get("headings") or []))
    out.append({"id": "no_js", "label": "Readable without JavaScript", "ok": words >= 120,
                "note": f"About {words} words load before any script runs." if words >= 120
                        else "The homepage is almost empty until JavaScript runs, and most AI crawlers do not run it."})
    return out


def _read_business(page: dict, host: str, failing: list[str]) -> dict:
    from app.services.departments.marketing_setup import ask_json
    text = "\n".join(page.get("text_blocks") or [])[:3500]
    people = "\n".join(f'- "{slug}": {name}, {role}' for slug, name, role in PLAN_PEOPLE)
    prompt = (
        "You are reading a company's homepage for a short preview. Use ONLY what the page says. "
        "Never invent customers, numbers, results, prices or awards. If the page does not say "
        "something, leave that field empty.\n\n"
        f"Website: {host}\nTitle: {page.get('title') or ''}\n"
        f"Description: {page.get('description') or ''}\n"
        f"Headings: {' | '.join(page.get('headings') or [])[:800]}\nPage text:\n{text}\n\n"
        f"Problems found on the site: {'; '.join(failing) or 'none'}\n\n"
        "Return JSON:\n"
        '{"name": "the company name as the page writes it",\n'
        ' "sells": "one plain sentence, under 20 words: what they sell and what it does",\n'
        ' "audience": "who it is for, under 10 words, empty if the page does not say",\n'
        ' "plan": {"<slug>": "what this person starts on this week"}}\n\n'
        f"The plan has exactly these people:\n{people}\n"
        "Each task is one sentence under 18 words, specific to THIS business (name its product, "
        "its buyers or its topic), starting with a verb. No hype words, no exclamation marks.\n"
        "- reese: if a problem was found, fix the most important one, in plain words (e.g. "
        "'Shorten the homepage description so Google stops cutting it off'). Otherwise name a "
        "search phrase its buyers would type and the page that should rank for it.\n"
        "- blake: the title of one article its buyers would search for, in quotes.\n"
        "- quinn: one post idea and the channel that fits (LinkedIn for selling to businesses, "
        "Instagram for consumer products).\n"
        "- sales-casey: who to reach and why this product suits them. Never promise a discount, "
        "trial, listing or anything else the page does not offer. For a shop selling to the "
        "public, reach partners who could stock or feature it, not individual shoppers."
    )
    try:
        data = ask_json(prompt, tokens=900) or {}
    except Exception as e:
        log.warning(f"site preview: model call failed for {host}: {e}")
        data = {}
    plan_text = data.get("plan") if isinstance(data.get("plan"), dict) else {}
    plan = [{"slug": slug, "name": name, "role": role, "task": str(plan_text.get(slug) or "").strip()}
            for slug, name, role in PLAN_PEOPLE]
    return {
        "name": str(data.get("name") or "").strip()[:80],
        "sells": str(data.get("sells") or "").strip()[:220],
        "audience": str(data.get("audience") or "").strip()[:120],
        "plan": [p for p in plan if p["task"]],
    }


def _read(host: str) -> dict:
    """The homepage. A site that refuses the plain request gets one more, from a bot that says
    who it is - and if it refuses that too, we say so rather than dress up as a browser.
    A host that does not answer at all gets one try at www."""
    from app.services.content.web_content_service import _POLITE_UA
    page: dict = {}
    for url in ("https://" + host, "https://www." + host):
        for headers in (None, {"User-Agent": _POLITE_UA}):
            page = site_reader.read_site(url, max_blocks=40, headers=headers)
            if page.get("success"):
                return page
            if not any(f"returned {code}" in str(page.get("error")) for code in (401, 403, 429)):
                break
        if "could not load" not in str(page.get("error")):
            return page
    return page


def preview(website: str) -> dict:
    """{"domain", "name", "sells", "audience", "checks", "plan"} or {"error"}."""
    host = site_host(website)
    if not host:
        return {"error": "That does not look like a website address - try yourcompany.com"}
    hit = cached(host)
    if hit:
        return hit
    page = _read(host)
    if not page.get("success"):
        # Refused, too big, down or misspelled all leave the visitor with the same two moves.
        log.info(f"site preview: could not read {host}: {page.get('error')}")
        return {"error": f"We could not read {host} from here. Check the address, or sign up "
                         "and Alex will ask you about the business instead."}
    final = urlparse(page.get("url") or "https://" + host)
    base = f"{final.scheme}://{final.netloc}"
    checks = _checks(page, base)
    failing = [c["note"] for c in checks if not c["ok"]]
    business = _read_business(page, host, failing)
    result = {"domain": host, **business, "name": business["name"] or host, "checks": checks}
    # A failed model call leaves an empty plan - not worth keeping for a day.
    if result["plan"]:
        _cache[host] = (time.time(), result)
    return result
