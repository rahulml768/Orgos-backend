"""
PageSpeed - real Core Web Vitals via Google PageSpeed Insights API (free).

No OAuth. Works keyless (rate-limited); set GOOGLE_PAGESPEED_API_KEY for higher
quota. Gives the SEO specialist REAL performance/CWV signals instead of guesses.
"""

import os
import re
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


def _lcp_element(audits: dict) -> dict | None:
    """The element Lighthouse measured as the Largest Contentful Paint.

    This is worth reading because the obvious assumption is usually wrong: the biggest
    paint is often a heading or a paragraph of hero copy, not the hero image behind it.
    Guessing "the first big image" and telling a founder to preload it is advice that
    cannot help - the paint it is meant to accelerate belongs to different markup.

    Lighthouse 13 moved this into `lcp-breakdown-insight`; older runs expose it as
    `largest-contentful-paint-element`. Both are read, and an unrecognised shape returns
    None so the caller falls back to saying nothing rather than to a guess.
    """
    for key in ("lcp-breakdown-insight", "largest-contentful-paint-element"):
        for item in ((audits.get(key) or {}).get("details") or {}).get("items") or []:
            node = item if item.get("type") == "node" else None
            if not node:
                # Older shape nests the node one level down inside a sub-table.
                for sub in (item.get("items") or []):
                    if isinstance(sub, dict) and (sub.get("node") or {}).get("selector"):
                        node = sub["node"]
                        break
            if not node or not node.get("selector"):
                continue
            snippet = node.get("snippet") or ""
            selector = node.get("selector") or ""
            return {
                "selector": selector,
                "snippet": snippet[:200],
                "node_label": (node.get("nodeLabel") or "")[:160],
                # Only an image LCP can be fixed by preloading an image.
                "is_image": bool(re.match(r"\s*<(img|picture|svg|video)\b", snippet, re.I))
                or bool(re.search(r"(^|[\s>])(img|picture|video)(\.|#|\[|$|\s)", selector, re.I)),
            }
    return None


def _unsized_images(audits: dict) -> int | None:
    """How many images Lighthouse says lack dimensions; None when it did not run."""
    a = audits.get("unsized-images")
    if not a or a.get("score") is None:
        return None
    return len(((a.get("details") or {}).get("items")) or [])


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

        # Field data (real users, CrUX) if available. Prefer the measurements for THIS
        # page; fall back to the origin's, which most pages of a small site share anyway.
        page_le = data.get("loadingExperience") or {}
        origin_le = data.get("originLoadingExperience") or {}
        le = page_le if (page_le.get("metrics") or {}) else origin_le
        crux = le.get("metrics") or {}
        field_source = ("page" if (page_le.get("metrics") or {})
                        else "origin" if crux else None)

        def crux_ms(metric):
            m = crux.get(metric) or {}
            return m.get("percentile")

        def crux_cat(metric):
            return (crux.get(metric) or {}).get("category")

        # CrUX reports CLS as an integer hundred times the score: 19 means 0.19. Read raw
        # it compares as 190x over the 0.1 threshold, so it is normalised at the source.
        _cls_pct = crux_ms("CUMULATIVE_LAYOUT_SHIFT_SCORE")
        field_cls = round(_cls_pct / 100, 3) if isinstance(_cls_pct, (int, float)) else None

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
            # What real Chrome users actually got over the trailing 28 days. The lab run
            # above is a single throttled load and swings hard between runs - the same site
            # measured 2.0s and 4.5s LCP twenty minutes apart - so a report built on it
            # tells the founder something different every time they ask. Field data is the
            # number Google ranks on and the one that does not move under them.
            "field_lcp_ms": crux_ms("LARGEST_CONTENTFUL_PAINT_MS"),
            "field_cls": field_cls,
            "field_inp_ms": crux_ms("INTERACTION_TO_NEXT_PAINT"),
            "field_fcp_ms": crux_ms("FIRST_CONTENTFUL_PAINT_MS"),
            "field_ttfb_ms": crux_ms("EXPERIMENTAL_TIME_TO_FIRST_BYTE"),
            "field_lcp_category": crux_cat("LARGEST_CONTENTFUL_PAINT_MS"),
            "field_cls_category": crux_cat("CUMULATIVE_LAYOUT_SHIFT_SCORE"),
            "field_inp_category": crux_cat("INTERACTION_TO_NEXT_PAINT"),
            "field_overall": le.get("overall_category"),
            "field_source": field_source,
            "top_opportunities": opportunities[:6],
            "lcp_element": _lcp_element(audits),
            # Lighthouse judges an image "unsized" by whether it actually causes layout to
            # move, not by whether the tag carries width/height attributes. A framework
            # that sets dimensions through CSS passes here while a raw-attribute count
            # reports every image as a fault, so this audit is the one worth trusting.
            "unsized_images": _unsized_images(audits),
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
