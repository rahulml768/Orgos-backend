"""What is widely published about a well-known company and its rivals, as a labelled source.

For a big consumer brand the site's home page is a set of this week's banners. Read alone, it
produced a playbook aimed at the buyers of one promoted product, a business model of "Needs your
input", and - with search refused and the big rivals' sites refusing automated visits - a
competitor analysis that kept one rival, quoted from its store address. What any marketer already
knows about such a company is a source too, as long as it is marked as one: only long-established
facts, only when the model is sure it is this exact company, never a price, a figure or a recent
campaign, and every line it gives is shown to the reader as public knowledge rather than as the site.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from app.core.logger import get_logger

log = get_logger(__name__)

#: Shown beside every fact taken from here, so nobody mistakes it for something the site said.
LABEL = "public knowledge"

_RULES = (
    "Only facts that have been widely published for years and that you are certain of. Never a price, a "
    "number, a statistic, a date, a sale, a recent campaign, a launch or anything that changes from month "
    "to month. Never a claim about quality ('the best', 'the leading'). One plain line each.")


def _host(url: str) -> str:
    return (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower().removeprefix("www.")


def _clean(lines, limit: int) -> list[str]:
    out = []
    for line in lines or []:
        text = " ".join(str(line).split()).strip(" -•")
        # A figure or a year is what goes stale or gets invented first.
        if 8 <= len(text) <= 220 and not re.search(r"\d", text):
            out.append(text)
    return list(dict.fromkeys(out))[:limit]


def company_profile(name: str, website: str, market: str = "") -> dict:
    """{'known': True, 'facts': [...]} when the company is one the model is sure about; else {}."""
    from app.services.departments.marketing_setup import ask_json_knowing
    if not name or not website:
        return {}
    try:
        answer = ask_json_knowing(
            "Is this a well-known company that you know with certainty from widely published information - "
            "this exact company, at this exact website? If you are not certain, or it could be a smaller company "
            "with the same name, return {\"known\": false}. If you are certain, list what a marketer would rely "
            "on about it: how it sells (its own stores, website, apps, other retailers), its main product lines, "
            "its long-standing brand positioning and slogans, who it is for, any membership or loyalty programme "
            "and apps it runs, and the market it competes in. " + _RULES + " Return JSON {\"known\": true, "
            "\"facts\": [\"\", ...]} with at most twelve facts.\n"
            + json.dumps({"name": name, "website": website, "market": market}, ensure_ascii=False), 1500)
    except Exception as e:  # noqa: BLE001
        log.info(f"public knowledge not read for {name}: {type(e).__name__}")
        return {}
    facts = _clean((answer or {}).get("facts"), 12) if (answer or {}).get("known") is True else []
    return {"known": True, "facts": facts, "label": LABEL} if len(facts) >= 3 else {}


def _site_answers(host: str) -> str:
    """The host if it answers at all (a refused bot check is still a live site), else ''."""
    try:
        from app.core.http_client import get_client
        r = get_client().get(f"https://{host}", timeout=8, follow_redirects=True,
                             headers={"User-Agent": "Mozilla/5.0 (compatible; AgentraBot/1.0)"})
        return _host(str(r.url)) if r.status_code < 500 else ""
    except Exception:
        return ""


def rival_profiles(company: dict, have: set[str], market: str = "", limit: int = 6) -> list[dict]:
    """Major rivals the model is certain of, each with its live site and what is known about it.

    Used only for rivals that the page-based discovery did not confirm - big brands refuse automated
    visits - and each comes back marked as public knowledge, never as a page we read."""
    from app.services.departments.marketing_setup import ask_json_knowing
    from app.services.content.competitor_domain_resolver import probe_own_site
    name, website = str(company.get("name") or ""), str(company.get("website") or "")
    own = _host(website)
    try:
        answer = ask_json_knowing(
            "This is a well-known company. Name the major companies its buyers most often compare it with in "
            "its market - direct rivals selling the same kind of thing to the same kind of buyer - that you are "
            "certain of. For each, its main website for THIS company's market (the country site where one "
            "exists), and four facts: what they sell, who it is for, how they position themselves, and where "
            "they are closest to this company. Write facts that tell the rivals apart - what each is known for "
            "that the others are not (a signature line, technology, slogan, sport or programme) - never the "
            "same sentence with another name in it. " + _RULES + " Return JSON {\"rivals\": [{\"name\": \"\", "
            "\"domain\": \"\", \"facts\": [\"\", ...]}]} with at most eight rivals, closest first; [] when you "
            "are not certain.\n"
            + json.dumps({"name": name, "website": website, "market": market}, ensure_ascii=False), 3000)
    except Exception as e:  # noqa: BLE001
        log.info(f"public rivals not read for {name}: {type(e).__name__}")
        return []
    out: list[dict] = []
    seen = {h.lower() for h in have}
    for r in (answer or {}).get("rivals") or []:
        if not isinstance(r, dict) or not str(r.get("name") or "").strip():
            continue
        rival = str(r["name"]).strip()[:100]
        facts = _clean(r.get("facts"), 5)
        brand = re.sub(r"[^a-z0-9]", "", rival.lower())
        if len(facts) < 2 or any(brand and brand in h.replace(".", "") for h in seen):
            continue
        # The domain a model remembers is often wrong (a country site under another ending): it is
        # kept only if it answers, and otherwise the rival's own site is found by visiting <name>.<tld>.
        host = _site_answers(_host(str(r.get("domain") or ""))) if r.get("domain") else ""
        host = host or (probe_own_site(rival, json.dumps(facts)) or "")
        if not host or host == own or host.endswith("." + own) or host in seen:
            continue
        seen.add(host)
        out.append({"name": rival, "url": f"https://{host}", "quote": "", "facts": facts,
                    "reason": facts[0], "status": "proposed competitor", "source": LABEL})
        if len(out) == limit:
            break
    return out
