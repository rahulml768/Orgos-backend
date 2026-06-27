"""
SERP rank lookup — where a domain ranks for a keyword.

Real positions via SerpApi when SERPAPI_KEY is set (free tier ~100/mo). Without a
key it degrades to a BEST-EFFORT check using our own web search: if the domain
shows up in the top results we approximate a position, otherwise None. Honest:
best-effort is an approximation, not Google's true ranking — flagged in `source`.
"""

import os
from urllib.parse import urlparse
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_SERPAPI_URL = "https://serpapi.com/search.json"


def _domain(url: str) -> str:
    try:
        net = urlparse(url if "://" in url else "https://" + url).netloc.lower()
        return net[4:] if net.startswith("www.") else net
    except Exception:
        return (url or "").lower()


class SerpRankService:

    def __init__(self):
        self._key = os.getenv("SERPAPI_KEY", "").strip()

    @property
    def has_real_source(self) -> bool:
        return bool(self._key)

    def lookup(self, keyword: str, target_domain: str, *, location: str = "",
               fallback_search=None) -> dict:
        """Return {position, url, source}. position=None if not found in range.
        fallback_search: optional callable(keyword)->list[{url|link,...}] used for the
        keyless best-effort path (the agent passes its company-scoped web search)."""
        keyword = (keyword or "").strip()
        target = _domain(target_domain)
        if not keyword or not target:
            return {"position": None, "url": None, "source": "invalid"}

        if self._key:
            real = self._serpapi(keyword, target, location)
            if real is not None:
                return real
        return self._best_effort(keyword, target, fallback_search)

    # ── Real (SerpApi) ─────────────────────────────────────────────────────────

    def _serpapi(self, keyword: str, target: str, location: str) -> dict | None:
        params = {"engine": "google", "q": keyword, "num": 30,
                  "api_key": self._key}
        if location:
            params["location"] = location
        try:
            res = get_client().get(_SERPAPI_URL, params=params, timeout=30)
            if res.status_code >= 400:
                log.warning(f"SerpApi HTTP {res.status_code} — falling back to best-effort")
                return None
            organic = res.json().get("organic_results") or []
        except Exception as e:
            log.warning(f"SerpApi failed: {e}")
            return None
        for r in organic:
            if _domain(r.get("link", "")) == target:
                return {"position": r.get("position"), "url": r.get("link"), "source": "serp_api"}
        return {"position": None, "url": None, "source": "serp_api"}

    # ── Best-effort (agent-provided web search) ───────────────────────────────

    def _best_effort(self, keyword: str, target: str, fallback_search) -> dict:
        if not callable(fallback_search):
            return {"position": None, "url": None, "source": "best_effort"}
        try:
            results = fallback_search(keyword) or []
        except Exception as e:
            log.warning(f"best-effort rank search failed: {e}")
            results = []
        for idx, r in enumerate(results, 1):
            link = (r.get("url") or r.get("link") or "") if isinstance(r, dict) else ""
            if link and _domain(link) == target:
                return {"position": idx, "url": link, "source": "best_effort"}
        return {"position": None, "url": None, "source": "best_effort"}
