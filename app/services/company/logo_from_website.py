"""A company's logo, taken from its own website.

White-label means the workspace wears the company's mark, and nobody should have to hunt
for a file to get that. The logo comes from the site the company registered: an image the
page itself labels as its logo, or its site icon - never a page photo passed off as a brand
mark (the same rule the post-image picker keeps).

Everything fetched goes through the site reader's public-address checks (no localhost, no
private networks, bounded downloads, redirects re-checked), and only the company's own
stored address is ever read - the caller cannot name a URL.
"""

from __future__ import annotations

import base64
import io

from app.core.logger import get_logger

log = get_logger(__name__)

# A mark smaller than this is a favicon that would be blurry in the sidebar.
_MIN_SIDE = 64
_MAX_SIDE = 320
# A wide wordmark and a tall one are both logos; a banner or a sliver is not.
_ASPECT = (0.25, 6.0)
_MAX_CHARS = 280_000
_POLITE_UA = "AgentraResearchBot/1.0 (+https://agentra.live/bot; research assistant fetching a user-requested page)"


def _read(website: str) -> dict:
    from app.services.analytics.site_reader import read_site
    site = read_site(website)
    if not site.get("success"):
        # Some hosts refuse an anonymous client but welcome one that says who it is.
        site = read_site(website, headers={"User-Agent": _POLITE_UA})
    return site


def _pick(candidates: list[dict]):
    """The best logo among the page's images: a labelled logo beats a site icon; larger wins."""
    from app.services.analytics.site_reader import load_image
    best, best_key = None, None
    for cand in candidates[:14]:
        text = (cand.get("alt", "") + " " + cand.get("url", "")).lower()
        is_icon = cand.get("source") == "site icon"
        labelled = "logo" in text
        if not (is_icon or labelled):
            continue
        img = load_image(cand["url"])
        if img is None:
            continue
        w, h = img.size
        if min(w, h) < _MIN_SIDE or not (_ASPECT[0] <= w / h <= _ASPECT[1]):
            img.close()
            continue
        key = (labelled, w * h)
        if best_key is None or key > best_key:
            if best is not None:
                best.close()
            best, best_key = img, key
        else:
            img.close()
    return best


def _luma(img) -> float:
    """Average brightness (0-1) of the visible pixels."""
    small = img.convert("RGBA").resize((32, 32))
    total, count = 0.0, 0
    for r, g, b, a in small.getdata():
        if a > 40:
            total += (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
            count += 1
    return total / count if count else 1.0


def to_data_url(img) -> str | None:
    """The image as a small PNG data URL. A dark logo is set on white so it shows on the
    dark sidebar; one that is already light keeps its transparency."""
    from PIL import Image
    rgba = img.convert("RGBA")
    if _luma(rgba) < 0.4:
        plate = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        plate.alpha_composite(rgba)
        rgba = plate
    side = _MAX_SIDE
    while side >= 96:
        copy = rgba.copy()
        copy.thumbnail((side, side))
        buf = io.BytesIO()
        copy.save(buf, "PNG", optimize=True)
        data = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        if len(data) <= _MAX_CHARS:
            return data
        side = int(side * 0.75)
    return None


def find_logo(website: str | None) -> str | None:
    """A data URL of the site's logo, or None when the site has nothing usable."""
    site_url = (website or "").strip()
    if not site_url:
        return None
    try:
        site = _read(site_url)
        if not site.get("success"):
            return None
        img = _pick(site.get("image_candidates") or [])
        if img is None:
            # A site that never declares an icon still usually serves one here.
            from urllib.parse import urljoin
            from app.services.analytics.site_reader import load_image
            fallback = load_image(urljoin(site.get("url") or site_url, "/favicon.ico"))
            img = fallback if fallback is not None and min(fallback.size) >= _MIN_SIDE else None
        return to_data_url(img) if img is not None else None
    except Exception as e:  # noqa: BLE001 - a logo is a nicety, never a reason to fail
        log.info(f"logo from website failed for {site_url}: {type(e).__name__}")
        return None


def set_from_website(company_id: str, *, force: bool = False) -> dict:
    """Save the company's website logo. {"logo_url", "found"}; never replaces an uploaded
    logo unless asked to."""
    from uuid import UUID
    from app.repositories.company_repository import CompanyRepository
    repo = CompanyRepository()
    company = repo.get_by_id(UUID(company_id)) or {}
    if company.get("logo_url") and not force:
        return {"logo_url": company["logo_url"], "found": True, "kept": True}
    logo = find_logo(company.get("website"))
    if not logo:
        return {"logo_url": company.get("logo_url"), "found": False}
    try:
        repo.update(UUID(company_id), {"logo_url": logo})
    except Exception as e:  # the column does not exist until migration 139 has run
        log.warning(f"website logo not saved for {company_id}: {e}")
        return {"logo_url": company.get("logo_url"), "found": False}
    return {"logo_url": logo, "found": True}
