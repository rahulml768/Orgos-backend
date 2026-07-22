"""
Tavily web search client - uses httpx, no new packages needed.
Free tier: 1000 searches/month at tavily.com

Quality controls so agents don't act on junk:
  - search_depth "advanced" → more thorough, better sources
  - topic "news" + time_range → recent results for time-sensitive queries
  - relevance score filtering → drops low-confidence / off-topic hits
"""
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from app.core.config import TAVILY_API_KEY
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_TAVILY_URL = "https://api.tavily.com/search"

# Low-quality / content-farm domains we never want agents citing.
_DEFAULT_EXCLUDE = ["pinterest.com", "quora.com"]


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
) -> list[dict]:
    """Search the web via Tavily. Returns [{title, url, content, score}]."""
    if not TAVILY_API_KEY:
        log.warning("TAVILY_API_KEY not set - web search disabled")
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

    try:
        res = _tavily_post(payload)
        if res.status_code >= 400:
            log.error(f"Tavily error {res.status_code}: {res.text[:200]}")
            return []
        data = res.json()
    except Exception as e:
        log.error(f"Tavily search error (after retries): {e}")
        return []

    results: list[dict] = []
    if data.get("answer"):
        results.append({"title": "Synthesised answer", "url": "", "content": data["answer"], "score": 1.0})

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

    log.info(f"Tavily '{query[:50]}' depth={depth} topic={topic} → kept {kept}, dropped {dropped} (min_score={min_score})")
    return results


def format_results(results: list[dict]) -> str:
    """Format Tavily results for the LLM, showing source + relevance so it can judge trust."""
    if not results:
        return "No relevant results found (try a more specific, contextual query)."
    lines = []
    for i, r in enumerate(results, 1):
        score = r.get("score")
        tag = f" [relevance {score}]" if isinstance(score, (int, float)) and r.get("url") else ""
        lines.append(f"{i}. {r['title']}{tag}")
        if r.get("url"):
            lines.append(f"   Source: {r['url']}")
        lines.append(f"   {r['content']}")
    return "\n".join(lines)
