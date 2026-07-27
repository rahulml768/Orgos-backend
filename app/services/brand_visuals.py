"""
Pulls real visual signals (accent colour, font, light/dark) off a company's OWN live
website - so a generated landing page looks like THEIR brand, not a fixed house style.
Lean by design (same philosophy as website_crawler): a couple of cheap HTTP fetches
and regex scans, no headless browser, no image/pixel analysis. When a site gives no
usable signal (common - most brand colour lives in a bundled/hashed CSS file we don't
fetch), every field comes back None and the caller falls back to a neutral default -
never an invented colour standing in for a real one.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import httpx

from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_THEME_COLOR_RE = re.compile(
    r'<meta[^>]+name=["\']theme-color["\'][^>]+content=["\'](#[0-9a-fA-F]{3,6})["\']', re.I)
_GFONT_LINK_RE = re.compile(
    r'fonts\.googleapis\.com/css2?\?family=([A-Za-z0-9+]+)', re.I)
_FONT_FAMILY_RE = re.compile(r'font-family\s*:\s*["\']?([A-Za-z][A-Za-z0-9 \-]{2,30})', re.I)
_STYLESHEET_LINK_RE = re.compile(
    r'<link[^>]+rel=["\']stylesheet["\'][^>]+href=["\']([^"\']+)["\']', re.I)
_BODY_BG_RE = re.compile(
    r'body\s*\{[^}]*background(?:-color)?\s*:\s*(#[0-9a-fA-F]{3,6})', re.I)

_GENERIC_FONTS = {
    "sans-serif", "serif", "monospace", "system-ui", "-apple-system",
    "blinkmacsystemfont", "segoe", "roboto", "helvetica", "arial", "inherit", "var",
}
_MAX_STYLESHEETS = 2
_FETCH_TIMEOUT = 6


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _luminance(h: str) -> float:
    r, g, b = _hex_to_rgb(h)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255


def _is_neutral(h: str) -> bool:
    """Near-white, near-black, or low-saturation grey - not a usable accent."""
    r, g, b = _hex_to_rgb(h)
    lo, hi = min(r, g, b), max(r, g, b)
    if hi - lo < 18:            # grey: channels barely differ
        return True
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    return lum > 0.94 or lum < 0.06


def _fetch(url: str) -> str | None:
    try:
        r = get_client().get(url, timeout=_FETCH_TIMEOUT,
                             headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-Brand/1.0)"})
        if r.status_code >= 400:
            return None
        return r.text
    except httpx.HTTPError:
        return None
    except Exception:
        return None


def extract_brand_visuals(url: str) -> dict:
    """Returns {"accent": "#rrggbb"|None, "font_family": str|None, "dark": bool|None}.
    `dark` is None (undetermined) when no real body-background signal was found -
    the caller should default to a light hero in that case, not assume dark."""
    result = {"accent": None, "font_family": None, "dark": None}
    url = (url or "").strip()
    if not url:
        return result
    if not re.match(r"^https?://", url):
        url = "https://" + url

    html = _fetch(url)
    if not html:
        return result

    blobs = [html]
    for href in _STYLESHEET_LINK_RE.findall(html)[:_MAX_STYLESHEETS]:
        full = urljoin(url, href)
        if urlparse(full).netloc != urlparse(url).netloc:
            continue  # same-origin only - a third-party CSS file tells us nothing about THEM
        css = _fetch(full)
        if css:
            blobs.append(css)
    combined = "\n".join(blobs)

    # Accent: theme-color meta wins outright (a site that sets it is telling us directly).
    m = _THEME_COLOR_RE.search(html)
    if m and not _is_neutral(m.group(1)):
        result["accent"] = m.group(1).lower()
    else:
        counts: dict[str, int] = {}
        for h in _HEX_RE.findall(combined):
            hl = h.lower()
            if _is_neutral(hl):
                continue
            counts[hl] = counts.get(hl, 0) + 1
        if counts:
            result["accent"] = max(counts, key=counts.get)

    # Font: an explicit Google Fonts include is a direct, reliable signal.
    # Bundled SPAs commonly import the real font from their CSS rather than linking it
    # in the HTML shell, so inspect the combined HTML + same-origin stylesheet text.
    m = _GFONT_LINK_RE.search(combined)
    if m:
        result["font_family"] = m.group(1).replace("+", " ")
    else:
        for fam in _FONT_FAMILY_RE.findall(combined):
            name = fam.strip()
            if name.lower() not in _GENERIC_FONTS:
                result["font_family"] = name
                break

    # Dark vs light: only claim dark when the page's OWN body background says so.
    m = _BODY_BG_RE.search(combined)
    if m:
        result["dark"] = _luminance(m.group(1)) < 0.4

    log.info(f"brand_visuals({url}): accent={result['accent']} font={result['font_family']} dark={result['dark']}")
    return result
