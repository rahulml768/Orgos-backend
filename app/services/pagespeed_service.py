"""
PageSpeed - real Core Web Vitals via Google PageSpeed Insights API (free).

No OAuth. Works keyless (rate-limited); set GOOGLE_PAGESPEED_API_KEY for higher
quota. Gives the SEO specialist REAL performance/CWV signals instead of guesses.
"""

import os
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_PSI_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


def _normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _ms(audits: dict, key: str):
    a = audits.get(key) or {}
    return a.get("displayValue") or (a.get("numericValue") and round(a["numericValue"])) or None


class PageSpeedService:

    def __init__(self):
        self._key = os.getenv("GOOGLE_PAGESPEED_API_KEY", "").strip()

    def analyze(self, url: str, strategy: str = "mobile") -> dict:
        """Return real performance score + Core Web Vitals, or {error} (graceful)."""
        target = _normalize_url(url)
        if not target:
            return {"error": "url required"}
        # Request all four Lighthouse categories, not just performance - so the report
        # scorecard gets REAL Accessibility / SEO / Best-Practices scores too, not guesses.
        params = {"url": target, "strategy": strategy,
                  "category": ["performance", "accessibility", "best-practices", "seo"]}
        if self._key:
            params["key"] = self._key
        try:
            res = get_client().get(_PSI_URL, params=params, timeout=40)
            if res.status_code >= 400:
                return {"error": f"PageSpeed HTTP {res.status_code}", "url": target}
            data = res.json()
        except Exception as e:
            log.warning(f"PageSpeed failed for {target}: {e}")
            return {"error": str(e), "url": target}

        lh = data.get("lighthouseResult") or {}
        audits = lh.get("audits") or {}
        cats = lh.get("categories") or {}

        def _cat(name: str):
            s = (cats.get(name) or {}).get("score")
            return round(s * 100) if isinstance(s, (int, float)) else None

        perf_score = _cat("performance")

        # Field data (real users, CrUX) if available.
        crux = (data.get("loadingExperience") or {}).get("metrics") or {}

        def crux_ms(metric):
            m = crux.get(metric) or {}
            return m.get("percentile")

        opportunities = []
        for k, a in audits.items():
            details = a.get("details") or {}
            saving = details.get("overallSavingsMs")
            if a.get("score") is not None and a["score"] < 0.9 and saving and saving > 100:
                opportunities.append({"issue": a.get("title"),
                                      "savings_ms": round(saving),
                                      "detail": (a.get("description") or "")[:160]})
        opportunities.sort(key=lambda o: o["savings_ms"], reverse=True)

        return {
            "url": target,
            "strategy": strategy,
            "performance_score": perf_score,        # 0-100
            "accessibility_score": _cat("accessibility"),
            "seo_score": _cat("seo"),
            "best_practices_score": _cat("best-practices"),
            "lcp": _ms(audits, "largest-contentful-paint"),
            "fcp": _ms(audits, "first-contentful-paint"),
            "cls": _ms(audits, "cumulative-layout-shift"),
            "tbt": _ms(audits, "total-blocking-time"),
            "ttfb": _ms(audits, "server-response-time"),
            "inp": _ms(audits, "interaction-to-next-paint"),
            "speed_index": _ms(audits, "speed-index"),
            "field_lcp_ms": crux_ms("LARGEST_CONTENTFUL_PAINT_MS"),
            "field_cls": crux_ms("CUMULATIVE_LAYOUT_SHIFT_SCORE"),
            "field_inp_ms": crux_ms("INTERACTION_TO_NEXT_PAINT"),
            "top_opportunities": opportunities[:6],
            "keyless": not bool(self._key),
        }

    def analyze_both(self, url: str) -> dict:
        """Mobile + desktop PSI. Desktop nested under `desktop` — never fabricated."""
        mobile = self.analyze(url, strategy="mobile")
        if mobile.get("error"):
            return mobile
        desktop = self.analyze(url, strategy="desktop")
        if not desktop.get("error"):
            mobile["desktop"] = {
                "strategy": "desktop",
                "performance_score": desktop.get("performance_score"),
                "lcp": desktop.get("lcp"),
                "fcp": desktop.get("fcp"),
                "cls": desktop.get("cls"),
                "tbt": desktop.get("tbt"),
                "ttfb": desktop.get("ttfb"),
                "inp": desktop.get("inp") or (
                    f"{int(desktop['field_inp_ms'])} ms" if desktop.get("field_inp_ms") else None
                ),
                "field_lcp_ms": desktop.get("field_lcp_ms"),
                "field_cls": desktop.get("field_cls"),
                "field_inp_ms": desktop.get("field_inp_ms"),
            }
        return mobile
