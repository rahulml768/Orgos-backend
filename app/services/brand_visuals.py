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
# Prefer tokens that sites use to declare THEIR brand colour over incidental hex noise.
_CSS_BRAND_VAR_RE = re.compile(
    r'--(?:[a-z0-9_-]*(?:primary|accent|brand|main|violet|purple|indigo)[a-z0-9_-]*)'
    r'\s*:\s*(#[0-9a-fA-F]{3,6})\b',
    re.I,
)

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


def _normalize_hex(h: str) -> str:
    h = (h or "").strip().lower()
    if not h.startswith("#"):
        return ""
    body = h[1:]
    if len(body) == 3:
        body = "".join(c * 2 for c in body)
    if len(body) != 6:
        return ""
    return f"#{body}"


def _luminance(h: str) -> float:
    r, g, b = _hex_to_rgb(h)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255


def _saturation(h: str) -> float:
    r, g, b = _hex_to_rgb(h)
    mx, mn = max(r, g, b), min(r, g, b)
    if mx == 0:
        return 0.0
    return (mx - mn) / mx


def _is_neutral(h: str) -> bool:
    """Near-white, near-black, or low-saturation grey - not a usable accent."""
    r, g, b = _hex_to_rgb(h)
    lo, hi = min(r, g, b), max(r, g, b)
    if hi - lo < 18:            # grey: channels barely differ
        return True
    lum = _luminance(h)
    return lum > 0.94 or lum < 0.06


def _is_surface_color(h: str) -> bool:
    """Pale pastels and warm paper tones are backgrounds, not CTA accents."""
    lum = _luminance(h)
    sat = _saturation(h)
    # Cream/beige/lavender washes read as page surfaces even when not pure grey.
    return lum > 0.78 and sat < 0.55


def _accent_score(h: str, frequency: int = 1) -> float:
    """Prefer saturated mid-tone brand colours over frequent surface washes."""
    if _is_neutral(h) or _is_surface_color(h):
        return -1.0
    lum = _luminance(h)
    sat = _saturation(h)
    # Mid luminance + high saturation looks like a real brand/action colour.
    mid = 1.0 - abs(lum - 0.45) * 1.6
    return (sat * 3.0) + max(mid, 0) + min(frequency, 4) * 0.15


def _pick_accent(html: str, combined: str) -> str | None:
    # theme-color meta wins when it is a usable accent (a site that sets it is telling us).
    m = _THEME_COLOR_RE.search(html)
    if m:
        theme = _normalize_hex(m.group(1))
        if theme and not _is_neutral(theme) and not _is_surface_color(theme):
            return theme

    # Named CSS brand tokens beat incidental hex counts in hashed stylesheets.
    for raw in _CSS_BRAND_VAR_RE.findall(combined):
        token = _normalize_hex(raw)
        if token and _accent_score(token) > 0:
            return token

    counts: dict[str, int] = {}
    for h in _HEX_RE.findall(combined):
        hl = _normalize_hex(h)
        if not hl or _is_neutral(hl) or _is_surface_color(hl):
            continue
        counts[hl] = counts.get(hl, 0) + 1
    if not counts:
        return None
    return max(counts, key=lambda c: _accent_score(c, counts[c]))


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

    result["accent"] = _pick_accent(html, combined)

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
