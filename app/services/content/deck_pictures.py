"""The company's own pictures, read off its own site, for a slide deck to place.

A deck with no pictures in it reads as a memo. The obvious fix - ask an image model for
one - is the thing slide_deck.py exists to stop: a generated picture of "the team" is a
picture of nobody, and of a product it is a product that does not exist. What a company
can honestly put on a slide is what it already shows the world: its mark, its people, its
product, as published on its own website.

So this reads the site (no browser - the production host has none) and returns the mark
and the pictures large enough to place, each with the only name there is evidence for:
its alt text, or failing that its file name. The planner is shown those names and decides
which slide, if any, each picture belongs on. A site with nothing usable yields nothing,
and the deck is set in type alone - never a stock or generated stand-in.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from app.core.logger import get_logger

log = get_logger(__name__)

#: Pictures offered to the planner, and how many are downloaded to find them.
MAX_PICTURES = 18
_MAX_DOWNLOADS = 28
#: Smaller than this on its short side and it is an icon or a tracking pixel, not a picture.
_MIN_SIDE = 160
#: A mark is drawn small, so it may be small - but not a 16px favicon scaled up.
_MIN_LOGO = 64


@dataclass
class Picture:
    id: str
    name: str
    source: str
    width: int
    height: int
    image: object            # PIL.Image, RGBA

    def listing(self) -> str:
        """One line for the planner: what it may call this picture and what is known of it."""
        shape = ("square" if 0.9 <= self.width / self.height <= 1.1
                 else "wide" if self.width > self.height else "tall")
        return f"{self.id}: \"{self.name}\" ({shape}, {self.width}x{self.height}, {self.source})"


def _original(candidate_url: str) -> tuple[str, str]:
    """(what the picture is, where to fetch it at full size).

    Sites serve one picture at many widths through an image optimiser
    (`/_next/image?url=%2Fteam%2Fana.webp&w=64`), so a page lists the same face six times,
    all thumbnails. The optimiser's `url` parameter names the picture itself: that is both
    its identity and the full-size file.
    """
    parsed = urlparse(candidate_url)
    inner = (parse_qs(parsed.query).get("url") or [""])[0]
    if inner and re.search(r"\.(?:png|jpe?g|webp|gif|avif)(?:$|\?)", inner, re.I):
        full = urljoin(candidate_url, unquote(inner))
        return urlparse(full).path, full
    return parsed.path or candidate_url, candidate_url


def _name(candidate: dict, identity: str) -> str:
    alt = " ".join(str(candidate.get("alt") or "").split())
    if alt:
        return alt[:60]
    if candidate.get("source") in ("og:image", "twitter:image"):
        return "the site's share banner"
    stem = identity.rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return re.sub(r"[-_]+", " ", stem).strip()[:60] or "picture"


def site_pictures(website: str) -> dict:
    """{"logo": Picture | None, "pictures": [Picture, ...]} from the company's own site.

    Never raises: a site that cannot be read is a deck without pictures, not a failed deck.
    """
    empty = {"logo": None, "pictures": []}
    if not (website or "").strip():
        return empty
    try:
        from app.services.analytics.site_reader import load_image, read_site
        site = read_site(website)
        if not site.get("success"):
            return empty
        # One entry per picture, not per size it is served at; first mention wins.
        unique: dict[str, tuple[dict, str]] = {}
        for cand in site.get("image_candidates") or []:
            identity, full = _original(cand["url"])
            unique.setdefault(identity, (cand, full))
        chosen = list(unique.items())[:_MAX_DOWNLOADS]
        with ThreadPoolExecutor(max_workers=8) as pool:
            loaded = list(pool.map(load_image, [full for _, (_, full) in chosen]))
    except Exception as e:
        log.warning(f"deck pictures unavailable for {website}: {e}")
        return empty

    logo, pictures = None, []
    for (identity, (cand, _)), img in zip(chosen, loaded):
        if img is None:
            continue
        try:
            rgba = img.convert("RGBA")
        except Exception:
            continue
        w, h = rgba.size
        marked = cand.get("source") == "site icon" or "logo" in (
            str(cand.get("alt") or "") + identity).lower()
        if marked:
            # The mark the site itself labels as its mark. One with a transparent ground
            # sits on any slide colour, so it beats a larger one in a white box.
            if min(w, h) >= _MIN_LOGO:
                clear = rgba.getextrema()[3][0] < 250
                rank = (clear, w * h)
                if logo is None or rank > logo[0]:
                    logo = (rank, Picture("logo", "logo", cand["source"], w, h, rgba))
            continue
        if min(w, h) >= _MIN_SIDE and len(pictures) < MAX_PICTURES:
            pictures.append(Picture(f"p{len(pictures) + 1}", _name(cand, identity),
                                    cand.get("source") or "page image", w, h, rgba))
    return {"logo": logo[1] if logo else None, "pictures": pictures}
