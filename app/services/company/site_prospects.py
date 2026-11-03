"""Sample prospects for the homepage preview: real companies that look like the visitor's buyers.

Built on the preview already made for the site and goal (site_preview_service), so it is what
that plan's sales team would go after. Public and unauthenticated like the preview, so it is
company level only - a name, the company's own website, why it fits - never a person or an
address; those come after signup through the sales team's normal tools.

Precision over count: a list with a competitor in it costs more trust than no list. So a
company is shown only if it is one of the search results, the model calls it a buyer, a second
question does not call it a seller of the same thing, its website is its own domain and not a
directory, job board or network - and only when at least three survive all of that.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from app.core.logger import get_logger
from app.services.company.site_preview_service import cached, clean_focus, site_host

log = get_logger(__name__)

_CACHE_SECONDS = 24 * 3600
_MIN_SHOWN = 3

#: Never a prospect: places that list or talk about companies rather than being one.
NOT_PROSPECTS = [
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com",
    "tiktok.com", "pinterest.com", "reddit.com", "quora.com", "medium.com", "wikipedia.org",
    "amazon.com", "yelp.com", "tripadvisor.com", "trustpilot.com", "g2.com", "capterra.com",
    "clutch.co", "goodfirms.co", "designrush.com", "themanifest.com", "crunchbase.com",
    "glassdoor.com", "indeed.com", "upwork.com", "fiverr.com", "forbes.com", "bloomberg.com",
    "techcrunch.com", "producthunt.com", "github.com", "google.com", "apple.com",
    # Job boards and investors: they mention companies, they are not them.
    "builtin.com", "builtinsf.com", "builtinnyc.com", "startup.jobs", "wellfound.com",
    "angel.co", "ashbyhq.com", "greenhouse.io", "lever.co", "workable.com", "remotive.com",
    "remoteleaf.com", "weworkremotely.com", "ycombinator.com", "indexventures.com",
    "sequoiacap.com", "a16z.com", "shopee.com", "shopify.com", "etsy.com", "ebay.com",
    "amazon.jobs", "metacareers.com",
]
#: A careers or help subdomain is a page about the company, not the company's front door.
_NOT_FRONT_DOOR = re.compile(r"^(careers|jobs|apply|help|support|docs|blog|investors)\.")

_cache: dict[str, tuple[float, dict]] = {}


def _key(host: str, focus: str) -> str:
    return f"{host}|{focus.lower()}"


def _root(url: str) -> str:
    return (urlparse(url if "://" in url else "https://" + url).hostname or "").lower().removeprefix("www.")


def own_site(name: str, site: str) -> bool:
    """The website is the company's own: a word of its name is in the domain. 'Anthropic'
    found through builtinsf.com is not Anthropic's site, so it is not listed with it."""
    if _NOT_FRONT_DOOR.match(site):
        return False
    # The whole domain, not its second-to-last label: in bestpipes.co.uk that label is "co".
    label = site.replace("-", "")
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) >= 3]
    squashed = re.sub(r"[^a-z0-9]", "", name.lower())
    return any(w in label for w in words) or (len(squashed) >= 4 and squashed in label)


def _in_result(evidence: str, snippet: str) -> str:
    """The evidence as it appears in the result, or "" when it does not - compared the way
    quotes on a page are (marketing_setup._squash: dashes, quotes and case evened out)."""
    from app.services.departments.marketing_setup import _squash
    words = " ".join(evidence.split()).strip(" .\"'“”")
    if not 4 <= len(words.split()) <= 15:
        return ""
    return words if _squash(words) in _squash(snippet) else ""


def _listed(site: str) -> bool:
    return any(site == d or site.endswith("." + d) for d in NOT_PROSPECTS)


def cached_prospects(website: str, focus: str = "") -> dict | None:
    hit = _cache.get(_key(site_host(website), clean_focus(focus)))
    return hit[1] if hit and time.time() - hit[0] < _CACHE_SECONDS else None


def _queries(brief: str) -> list[str]:
    from app.services.departments.marketing_setup import ask_json
    data = ask_json(
        "Write TWO web search queries that find the websites of companies who would BUY from "
        "this business - two different kinds of buyer, each named the way such companies "
        "describe themselves (e.g. 'independent design agency', 'boutique hotel group'). Not "
        "hiring or job posts. Never queries that find businesses selling the same thing; those "
        "are competitors. If it sells only to individual shoppers, look for organisations that "
        "buy for many people (corporate gifting, teams, offices). Plain words, 5 to 10 each, "
        "the way a person types into Google - no site:, quotes or OR. Describe ONLY the buyer "
        "organisation, never the product: no 'software', 'platform', 'tool', 'app' or "
        "'solution' - those words find the sellers. "
        'Return JSON: {"queries": ["...", "..."]}\n\n' + brief, tokens=250) or {}
    out = []
    for q in data.get("queries") or []:
        # Operators the model adds anyway would pin the search to job boards and lists, and
        # product words ("project management platform") find competitors, not buyers.
        q = re.sub(r"\bsite:\S+|\bOR\b|[\"()]", " ", str(q))
        q = re.sub(_PRODUCT_WORDS, " ", q, flags=re.I)
        q = " ".join(q.split())[:160]
        if len(q.split()) >= 2 and q.lower() not in {o.lower() for o in out}:
            out.append(q)
    return out[:2]


_PRODUCT_WORDS = (r"\b(?:software|saas|platforms?|tools?|apps?|applications?|solutions?|systems?|"
                  r"looking for|seeking|need(?:s|ing)?|automation|project management|workflow|crm)\b")


def _search(queries: list[str], host: str) -> list[dict]:
    """Both searches at once, results merged by site, the first result per site kept."""
    from app.core.tavily_client import web_search

    def one(q: str) -> list[dict]:
        try:
            return web_search(q, max_results=8, depth="basic", exclude_domains=NOT_PROSPECTS + [host]) or []
        except Exception as e:
            log.warning(f"prospects: search failed for {q!r}: {e}")
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        batches = list(pool.map(one, queries))
    merged: dict[str, dict] = {}
    for batch in batches:
        for r in batch:
            site = _root(r.get("url", ""))
            if site and site != host and not _listed(site) and site not in merged:
                merged[site] = r
    return list(merged.values())[:16]


def _sellers_of_the_same(candidates: list[dict], business: str, sells: str) -> set[str]:
    """A separate question - could a customer use this company INSTEAD of the business? Asked
    on its own, about each company's own search snippet, because folded into the picking step
    (and asked about a model-written summary) it still let Wrike through as a buyer of Linear."""
    from app.services.departments.marketing_setup import ask_json
    if not candidates or not sells:
        return set()
    lines = "\n".join(f'- "{c["website"]}": {c["name"]}. Sells: {c["sells"] or "?"}. '
                      f'From its page: {c["snippet"]}' for c in candidates)
    data = ask_json(
        f"{business} sells: {sells}\n\nFor each company below: could a customer buy what this "
        f"company sells INSTEAD of {business}'s product - same category, an alternative, or a "
        "tool in the same space (e.g. one project management tool and another)? When unsure, "
        'count it as an alternative. Return JSON: {"alternatives": ["<website>", ...]}\n\n' + lines,
        tokens=400) or {}
    return {str(s).strip().lower().removeprefix("www.") for s in data.get("alternatives") or []}


def prospects(website: str, focus: str = "") -> dict:
    """{"prospects": [{name, website, why, source}], "queries": [...]} - up to five, or none
    when fewer than three are clearly buyers - or {"error"} without a preview to build on."""
    from app.services.departments.marketing_setup import ask_json
    host, focus = site_host(website), clean_focus(focus)
    plan = cached(host, focus) if host else None
    if not plan:
        return {"error": "Open the preview for this site first."}
    hit = cached_prospects(host, focus)
    if hit:
        return hit

    sales = {a["slug"]: a["task"] for a in plan.get("also") or []}
    casey = next((p["task"] for p in plan.get("plan") or [] if p["slug"] == "sales-casey"), "")
    brief = (f"Company: {plan.get('name')} ({host})\nSells: {plan.get('sells')}\n"
             f"For: {plan.get('audience') or 'not stated'}\nGoal: {plan.get('goal') or ''}\n"
             f"Sales director: {sales.get('sales-dana', '')}\nOutreach: {casey}")
    queries = _queries(brief)
    results = _search(queries, host) if queries else []
    data = {"prospects": [], "queries": queries}
    if results:
        by_site = {_root(r.get("url", "")): r for r in results}
        listing = "\n".join(f"- {r.get('title', '')} | {r.get('url', '')} | {str(r.get('content', ''))[:280]}"
                            for r in results)
        picked = ask_json(
            "From these search results, pick up to 6 COMPANIES that could buy from the business "
            "below. A company qualifies only if the result is its own site or clearly about it. "
            "Leave out: competitors selling the same thing, directories, lists of companies, "
            "news articles, blogs and the business itself. Use only what the result says. "
            'Return JSON: {"prospects": [{"name": "...", "url": "the result url it came from", '
            '"relation": "buyer | competitor | supplier | listing - what it is to the business", '
            '"sells": "what the company itself sells, under 8 words", '
            '"why": "why it fits, under 16 words, from the result", '
            '"fit": "high | medium - how closely it matches the buyer described", '
            '"evidence": "the words in its result that show the fit, copied exactly, 4 to 15 words"}]}\n\n'
            f"{brief}\n\nResults:\n{listing}", tokens=1000) or {}
        candidates, seen = [], set()
        for p in picked.get("prospects") or []:
            if not isinstance(p, dict) or str(p.get("relation") or "").strip().lower() != "buyer":
                continue
            site = _root(str(p.get("url") or ""))
            result = by_site.get(site)
            name = " ".join(str(p.get("name") or "").split())[:60]
            why = " ".join(str(p.get("why") or "").split())[:140]
            fit = str(p.get("fit") or "").strip().lower()
            if not (result and name and why) or fit not in ("high", "medium") or site in seen \
                    or site == host or _listed(site) or not own_site(name, site):
                continue
            snippet = " ".join(f"{result.get('title', '')} {result.get('content', '')}".split())
            # The fit has to be shown in the company's own words: evidence that is not in its
            # search result is the model's opinion, and the company is not listed on it.
            evidence = _in_result(str(p.get("evidence") or ""), snippet)
            if not evidence:
                continue
            seen.add(site)
            candidates.append({"name": name, "website": site, "why": why, "source": result.get("url"),
                               "fit": fit, "evidence": evidence,
                               "sells": " ".join(str(p.get("sells") or "").split())[:80],
                               "snippet": snippet[:240]})
        same = _sellers_of_the_same(candidates, plan.get("name") or host, plan.get("sells") or "")
        kept = [{k: c[k] for k in ("name", "website", "why", "source", "fit", "evidence")}
                for c in candidates if c["website"] not in same]
        kept.sort(key=lambda c: c["fit"] != "high")
        # Two leads read as a search that did not work; below three none are shown.
        data["prospects"] = kept[:5] if len(kept) >= _MIN_SHOWN else []
    _cache[_key(host, focus)] = (time.time(), data)
    return data
