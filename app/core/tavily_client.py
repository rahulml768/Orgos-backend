"""
Tavily web search client - uses httpx, no new packages needed.
Free tier: 1000 searches/month at tavily.com

Quality controls so agents don't act on junk:
  - search_depth "advanced" → more thorough, better sources
  - topic "news" + time_range → recent results for time-sensitive queries
  - relevance score filtering → drops low-confidence / off-topic hits
"""
import os
import re
import threading
import time

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from app.core.config import TAVILY_API_KEY
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_TAVILY_URL = "https://api.tavily.com/search"

# Low-quality / content-farm domains we never want agents citing.
_DEFAULT_EXCLUDE = ["pinterest.com", "quora.com"]

# ── Duplicate-query cache ─────────────────────────────────────────────────────
# One competitor dossier was measured firing 56 searches, because the same question
# gets asked from several directions at once: the research engine plans 5 angles x 3
# queries, a dossier runs a second whitelisted pass per query, the domain resolver
# searches too, and the agent's own web_search tool re-asks things the engine already
# looked up. Four separate searches for "Ahrefs revenue" in a single run is not
# thoroughness, it is the same API call four times - and it is what exhausts the plan
# quota mid-report, which then returns a report with no evidence in it at all.
#
# Dedup here rather than at any one caller, because this is the single choke point they
# all funnel through. Matching is deliberately CONSERVATIVE: two queries collide only if
# their normalised word SETS are identical (so "Ahrefs vs SEMrush" == "SEMrush vs
# Ahrefs", and spacing/punctuation/case never matter) AND every parameter that changes
# what the API returns is equal. No fuzzy similarity threshold - a near-miss heuristic
# that silently drops a genuinely different search would degrade reports the same way
# over-tuning the angle count did.
_CACHE_TTL = 900          # seconds; a research run is minutes, so this spans one job
_CACHE_MAX = 512
_cache: dict[tuple, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()
_WORD_RE = re.compile(r"[a-z0-9:.\-]+")


_SITE_TOKEN_RE = re.compile(r"\bsite:(\S+)", re.I)


def _rewrite_bare_site_query(query: str, include_domains):
    """A query that is ONLY a site: path filter - 'site:ahrefs.com/about',
    'site:linkedin.com/company/ahrefs' - has no search terms in it, and Tavily returns
    nothing at all for those. Measured on one dossier: 30 such calls, every one costing
    quota and returning zero, which is a large part of why sections came back with no
    evidence. The intent is obvious and recoverable, so instead of burning the call, turn
    the operator into what it actually means: the domain becomes the whitelist, and the
    path segments become the keywords ('company/ahrefs' -> 'company ahrefs').

    A query that pairs site: WITH real terms is left completely alone - that combination
    works fine and is often exactly what's wanted. Returns (query, include_domains)."""
    sites = _SITE_TOKEN_RE.findall(query or "")
    if not sites:
        return query, include_domains
    remainder = _SITE_TOKEN_RE.sub(" ", query).strip()
    if remainder:
        return query, include_domains          # has real terms too - leave as written
    target = sites[0].strip().strip("/")
    domain, _, path = target.partition("/")
    words = [w for w in re.split(r"[/\-_.]+", path) if w and not w.isdigit()]
    # Fall back to the domain's own name when the path carries nothing usable.
    if not words:
        words = [p for p in domain.split(".") if p not in ("com", "www", "org", "net", "io", "co")]
    return " ".join(words), (include_domains or [domain])


def _cache_key(query: str, max_results: int, depth: str, topic: str,
               time_range: str | None, exclude_domains, include_domains) -> tuple:
    words = frozenset(_WORD_RE.findall((query or "").lower()))
    return (
        words, max_results, depth, topic, time_range,
        tuple(sorted(exclude_domains or [])),
        tuple(sorted(include_domains or [])),
    )


def _cache_get(key: tuple) -> list[dict] | None:
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if not hit:
            return None
        ts, results = hit
        if now - ts > _CACHE_TTL:
            _cache.pop(key, None)
            return None
        return results


def _cache_put(key: tuple, results: list[dict]) -> None:
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            # Cheap eviction - drop the oldest quarter rather than tracking an LRU.
            for k in sorted(_cache, key=lambda k: _cache[k][0])[: _CACHE_MAX // 4]:
                _cache.pop(k, None)
        _cache[key] = (time.time(), results)


#: When the search provider last refused us for a reason that is about the ACCOUNT - out
#: of credit, over the plan limit, rate-limited - and not about the query. Every caller
#: gets [] back either way, and without this an empty result reads as "nothing exists":
#: onboarding logged "could not find an official website for 'Lindy'" for all seven named
#: competitors while the real reason was a used-up plan.
_ACCOUNT_BLOCKED = {401, 402, 403, 429, 432, 433}
_last_block: dict = {"at": 0.0, "status": 0}


#: Searches one workspace may make in a day on the shared key. The key is the platform's,
#: not the customer's: on 2026-10-10 its plan ran out and every workspace's Sales stopped at
#: once. One busy workspace must not be able to do that to the rest. In memory, per process
#: - a fairness guard, not billing - and searches served from the dedup cache are free.
DAILY_SEARCHES_PER_COMPANY = int(os.getenv("TAVILY_DAILY_SEARCHES_PER_COMPANY", "200") or 200)
_spent: dict[tuple[str, str], int] = {}
_spent_lock = threading.Lock()


def _current_company() -> str | None:
    try:
        from app.core.token_context import get_agent_ctx
        ctx = get_agent_ctx()
        return str(ctx.company_id) if ctx and ctx.company_id else None
    except Exception:
        return None


def _over_budget(company_id: str | None, *, spend: bool) -> bool:
    """True when this workspace has used today's allowance; with spend, count one search."""
    if not company_id:
        return False
    import time as _t
    key = (company_id, _t.strftime("%Y-%m-%d", _t.gmtime()))
    with _spent_lock:
        used = _spent.get(key, 0)
        if used >= DAILY_SEARCHES_PER_COMPANY:
            return True
        if spend:
            _spent[key] = used + 1
            if len(_spent) > 5000:                  # old days, many workspaces
                for k in [k for k in _spent if k[1] != key[1]]:
                    _spent.pop(k, None)
    return False


def unavailable_reason(within_s: float = 300) -> str:
    """A plain sentence when web search is currently blocked at the account level, else ''."""
    import time as _t
    if _over_budget(_current_company(), spend=False):
        return (f"Web search is paused for this workspace today - it has used its "
                f"{DAILY_SEARCHES_PER_COMPANY} searches for the day. This is not a sign that "
                f"nothing exists; searching resumes tomorrow (UTC).")
    if _last_block["status"] and _t.time() - _last_block["at"] < within_s:
        return (f"Web search is unavailable right now - the search provider refused the "
                f"account (HTTP {_last_block['status']}: usage limit or credit). This is not "
                f"a sign that nothing exists; it needs the search plan topped up.")
    return ""


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.6, min=0.6, max=4),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    reraise=True,
)
def _tavily_post(payload: dict) -> httpx.Response:
    """POST with retry/backoff on transient network errors and 5xx (pooled client)."""
    r = get_client().post(_TAVILY_URL, json=payload, timeout=20)
    if r.status_code >= 500:
        raise httpx.HTTPStatusError("tavily 5xx", request=r.request, response=r)
    return r


def web_search(
    query: str,
    max_results: int = 5,
    *,
    depth: str = "advanced",
    topic: str = "general",          # "general" | "news"
    time_range: str | None = None,   # "day" | "week" | "month" | "year"
    min_score: float = 0.0,          # drop results below this relevance score
    exclude_domains: list[str] | None = None,
    include_domains: list[str] | None = None,   # whitelist: search ONLY these domains
    country: str | None = None,      # boost results from this country ("india"); general topic only
) -> list[dict]:
    """Search the web via Tavily. Returns [{title, url, content, score}]."""
    if not TAVILY_API_KEY:
        log.warning("TAVILY_API_KEY not set - web search disabled")
        return []

    query, include_domains = _rewrite_bare_site_query(query, include_domains)

    key = _cache_key(query, max_results, depth, topic + (f"@{country}" if country else ""), time_range,
                     exclude_domains, include_domains)
    cached = _cache_get(key)
    if cached is not None:
        log.info(f"Tavily '{query[:50]}' → served from dedup cache ({len(cached)} results, 0 API calls)")
        return list(cached)

    company_id = _current_company()
    if _over_budget(company_id, spend=True):
        log.warning(f"Tavily: workspace {company_id[:8]} has used its "
                    f"{DAILY_SEARCHES_PER_COMPANY} searches today - '{query[:40]}' not sent")
        return []

    payload: dict = {
        "api_key": TAVILY_API_KEY,
        "query": query,
        "max_results": max(max_results, 5),  # over-fetch so score filtering still leaves enough
        "search_depth": depth,
        "topic": topic,
        "include_answer": True,
        "exclude_domains": (exclude_domains or []) + _DEFAULT_EXCLUDE,
    }
    if include_domains:
        # Trusted-source whitelist - restricts results to reputable domains only.
        payload["include_domains"] = include_domains
    if time_range:
        payload["time_range"] = time_range
    if country and topic == "general":
        payload["country"] = country.strip().lower()

    try:
        res = _tavily_post(payload)
        if res.status_code >= 400:
            log.error(f"Tavily error {res.status_code}: {res.text[:200]}")
            if res.status_code in _ACCOUNT_BLOCKED:
                import time as _t
                _last_block.update(at=_t.time(), status=res.status_code)
            return []
        _last_block.update(at=0.0, status=0)
        data = res.json()
    except Exception as e:
        log.error(f"Tavily search error (after retries): {e}")
        return []

    results: list[dict] = []
    kept, dropped = 0, 0
    for r in data.get("results", []):
        score = r.get("score", 0) or 0
        if score < min_score:
            dropped += 1
            continue
        results.append({
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "content": (r.get("content", "") or "")[:500],
            "score": round(score, 2),
        })
        kept += 1
        if kept >= max_results:
            break

    # Tavily's own AI summary of the query - NOT a search result. It carries no URL and can
    # be flatly wrong: asked for Ahrefs' founding year it answered 2018 (really 2010/2011).
    # It used to be inserted FIRST with score 1.0, so it outranked every real page, and the
    # research synthesis took it as the top fact and attached the NEXT result's URL to it -
    # manufacturing an official-looking citation for a guess. Kept because it is useful for
    # conversational answers, but ranked last and labelled so nothing can cite it.
    if data.get("answer"):
        results.append({
            "title": "Unsourced AI summary of the query",
            "url": "", "content": data["answer"], "score": 0.0, "unsourced": True,
        })

    # Only a successful call is cached. A quota/rate-limit failure returns [] from the
    # error paths above WITHOUT caching, so a transient 432 can't pin an empty result set
    # in place for the rest of the TTL and starve every later search in the run.
    _cache_put(key, results)
    log.info(f"Tavily '{query[:50]}' depth={depth} topic={topic} → kept {kept}, dropped {dropped} (min_score={min_score})")
    return results


def format_results(results: list[dict]) -> str:
    """Format Tavily results for the LLM, showing source + relevance so it can judge trust."""
    if not results:
        return unavailable_reason() or "No relevant results found (try a more specific, contextual query)."
    lines = []
    for i, r in enumerate(results, 1):
        # The unsourced AI summary must not read like a result. Presented plainly it was
        # taken as the top fact and cited with a neighbouring result's URL - a wrong founding
        # year arrived carrying an official-looking source. Say what it is, in line.
        if r.get("unsourced"):
            lines.append(f"{i}. {r['title']} - NO SOURCE, NOT EVIDENCE")
            lines.append("   This is an AI guess about the query, not a page that was read. "
                         "It has no URL, it can be wrong, and it must never be cited or "
                         "given another result's URL. Use it only as a hint of where to look.")
            lines.append(f"   {r['content']}")
            continue
        score = r.get("score")
        tag = f" [relevance {score}]" if isinstance(score, (int, float)) and r.get("url") else ""
        lines.append(f"{i}. {r['title']}{tag}")
        if r.get("url"):
            lines.append(f"   Source: {r['url']}")
        lines.append(f"   {r['content']}")
    return "\n".join(lines)
