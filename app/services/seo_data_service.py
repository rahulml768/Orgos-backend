"""
SEO Data Service — real keyword and SERP data via DataForSEO.

This is what turns the SEO specialist from "educated guess" into "actual numbers":
real monthly search volume, competition and CPC per keyword, and live Google SERP
results. Pay-per-call, HTTP Basic auth (DATAFORSEO_LOGIN + DATAFORSEO_PASSWORD).

Every function returns {"success": False, "needs_setup": True, ...} when no credentials
are set, so the agent degrades to honest estimates instead of failing.
"""

from __future__ import annotations

import httpx

from app.core.config import DATAFORSEO_LOGIN, DATAFORSEO_PASSWORD
from app.core.logger import get_logger

log = get_logger(__name__)

_BASE = "https://api.dataforseo.com/v3"
_TIMEOUT = 45

_NEEDS_SETUP = {
    "success": False,
    "needs_setup": True,
    "error": (
        "DataForSEO isn't set up. Create an account at dataforseo.com and set "
        "DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD in the backend .env for real keyword "
        "volumes and live SERP data. (Until then, SEO work uses labelled estimates.)"
    ),
}


def is_configured() -> bool:
    return bool(DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD)


def _post(path: str, payload: list) -> tuple[dict | None, str | None]:
    if not is_configured():
        return None, "not_configured"
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.post(f"{_BASE}{path}", json=payload,
                               auth=(DATAFORSEO_LOGIN, DATAFORSEO_PASSWORD))
        if resp.status_code >= 400:
            return None, f"DataForSEO {resp.status_code}: {resp.text[:160]}"
        data = resp.json()
        if str(data.get("status_code")) != "20000":
            return None, f"DataForSEO error: {data.get('status_message')}"
        return data, None
    except Exception as e:
        return None, f"DataForSEO request failed: {e}"


def keyword_data(keywords: list[str], location: str = "United States",
                 language: str = "English") -> dict:
    """Real monthly search volume, competition and CPC for up to ~700 keywords."""
    kws = [k.strip() for k in (keywords or []) if k and k.strip()][:700]
    if not kws:
        return {"success": False, "error": "no keywords given"}
    payload = [{
        "keywords": kws,
        "location_name": location,
        "language_name": language,
    }]
    data, err = _post("/keywords_data/google_ads/search_volume/live", payload)
    if err == "not_configured":
        return dict(_NEEDS_SETUP)
    if err or not data:
        return {"success": False, "error": err or "no data"}
    rows = []
    try:
        for task in (data.get("tasks") or []):
            for item in (task.get("result") or []):
                rows.append({
                    "keyword": item.get("keyword"),
                    "volume": item.get("search_volume"),
                    "competition": item.get("competition"),         # LOW/MEDIUM/HIGH
                    "competition_index": item.get("competition_index"),
                    "cpc": item.get("cpc"),
                    "low_bid": item.get("low_top_of_page_bid"),
                    "high_bid": item.get("high_top_of_page_bid"),
                })
    except Exception as e:
        return {"success": False, "error": f"couldn't parse response: {e}"}
    rows = [r for r in rows if r.get("keyword")]
    rows.sort(key=lambda r: r.get("volume") or 0, reverse=True)
    return {"success": True, "location": location, "keywords": rows,
            "source": "DataForSEO (real search volume)"}


def keyword_ideas(seed: str, location: str = "United States",
                  language: str = "English", limit: int = 40) -> dict:
    """Related keyword ideas with real volume — for discovery from one seed term."""
    if not (seed or "").strip():
        return {"success": False, "error": "no seed keyword given"}
    payload = [{
        "keywords": [seed.strip()],
        "location_name": location,
        "language_name": language,
        "limit": min(int(limit or 40), 200),
        "order_by": ["keyword_info.search_volume,desc"],
    }]
    data, err = _post("/dataforseo_labs/google/keyword_ideas/live", payload)
    if err == "not_configured":
        return dict(_NEEDS_SETUP)
    if err or not data:
        return {"success": False, "error": err or "no data"}
    ideas = []
    try:
        for task in (data.get("tasks") or []):
            for res in (task.get("result") or []):
                for item in (res.get("items") or []):
                    info = item.get("keyword_info") or {}
                    ideas.append({
                        "keyword": item.get("keyword"),
                        "volume": info.get("search_volume"),
                        "competition": info.get("competition"),
                        "cpc": info.get("cpc"),
                    })
    except Exception as e:
        return {"success": False, "error": f"couldn't parse response: {e}"}
    ideas = [i for i in ideas if i.get("keyword")]
    return {"success": True, "seed": seed, "ideas": ideas[:limit],
            "source": "DataForSEO keyword ideas"}


def serp(query: str, location: str = "United States", language: str = "English",
         depth: int = 10) -> dict:
    """Live Google organic SERP — the real top results for a query (with domains/ranks)."""
    if not (query or "").strip():
        return {"success": False, "error": "no query given"}
    payload = [{
        "keyword": query.strip(),
        "location_name": location,
        "language_name": language,
        "depth": min(int(depth or 10), 100),
    }]
    data, err = _post("/serp/google/organic/live/advanced", payload)
    if err == "not_configured":
        return dict(_NEEDS_SETUP)
    if err or not data:
        return {"success": False, "error": err or "no data"}
    results = []
    try:
        for task in (data.get("tasks") or []):
            for res in (task.get("result") or []):
                for item in (res.get("items") or []):
                    if item.get("type") != "organic":
                        continue
                    results.append({
                        "rank": item.get("rank_group"),
                        "title": item.get("title"),
                        "url": item.get("url"),
                        "domain": item.get("domain"),
                        "snippet": (item.get("description") or "")[:200],
                    })
    except Exception as e:
        return {"success": False, "error": f"couldn't parse response: {e}"}
    return {"success": True, "query": query, "location": location,
            "results": results[:depth], "source": "DataForSEO live SERP"}


def domain_rank(query: str, domain: str, location: str = "United States") -> dict:
    """Where a specific domain ranks for a query, from the live SERP (or not in top 100)."""
    res = serp(query, location=location, depth=100)
    if not res.get("success"):
        return res
    d = (domain or "").lower().replace("https://", "").replace("http://", "").strip("/")
    for r in res.get("results", []):
        rd = (r.get("domain") or "").lower()
        if d and (rd == d or rd.endswith("." + d) or d.endswith(rd)):
            return {"success": True, "query": query, "domain": domain,
                    "rank": r.get("rank"), "url": r.get("url"),
                    "source": "DataForSEO live SERP"}
    return {"success": True, "query": query, "domain": domain, "rank": None,
            "note": "not found in the top 100 for this query",
            "source": "DataForSEO live SERP"}
