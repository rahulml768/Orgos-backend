"""Read a company's own website for what an ad needs: its pages, its words, its pictures.

Everything an ad points at has to exist. A sitelink to a page that is not there, a privacy
policy URL nobody wrote, a logo that is not theirs - each one is a campaign built on a guess.
So the agent drafts from what this reads, and the pictures it proposes are the site's own,
cropped to the shapes Google accepts and shown to the founder before anything uploads.
"""

from __future__ import annotations

import io
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

#: The shapes Google Ads takes pictures in: (width/height ratio, minimum width, minimum height).
SLOTS = {
    "landscape": (1.91, 600, 314),
    "square": (1.0, 300, 300),
    "logo": (1.0, 128, 128),
}
_MAX_BYTES = 5_000_000
_MAX_IMAGES = 14


def _public_http(url: str) -> bool:
    """Only public http(s) hosts - never localhost or a private network address."""
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return False
        addresses = socket.getaddrinfo(p.hostname, None)
        if not addresses:
            return False
        for info in addresses:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


def _get_public(url: str, limit: int, *, timeout=15, headers: dict | None = None):
    """Bound downloads and validate each redirect before contacting its destination."""
    import httpx
    current = url
    for _ in range(6):
        if not _public_http(current):
            raise ValueError("not a public http(s) URL")
        with get_client().stream("GET", current, timeout=timeout, follow_redirects=False,
                                 headers=headers or {"User-Agent": "Mozilla/5.0"}) as r:
            if r.status_code in (301, 302, 303, 307, 308):
                if not r.headers.get("location"):
                    raise ValueError("redirect has no destination")
                current = urljoin(current, r.headers["location"])
                continue
            data = bytearray()
            for chunk in r.iter_bytes():
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("download is too large")
            return httpx.Response(r.status_code, content=bytes(data), request=r.request,
                                  headers={"content-type": r.headers.get("content-type", "")})
    raise ValueError("too many redirects")


def is_public_http(url: str) -> bool:
    """Public name for the SSRF check, for callers outside this module."""
    return _public_http(url)


def get_public(url: str, limit: int, *, timeout=15, headers: dict | None = None):
    """Public name for the bounded, redirect-checked GET."""
    return _get_public(url, limit, timeout=timeout, headers=headers)


def load_image(url: str):
    """Public name for the bounded, SSRF-checked picture download. None when it cannot load."""
    return _load_image(url)


class _Page(HTMLParser):
    def __init__(self, base: str, max_blocks: int = 30):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.max_blocks = max_blocks
        self.title = ""
        self.meta: dict[str, str] = {}
        self.headings: list[str] = []
        self.links: list[dict] = []
        self.images: list[dict] = []
        self.text_blocks: list[str] = []
        self._body_depth = 0
        self._body_text: list[str] = []
        self._skip = 0
        self._in: str | None = None
        self._text: list[str] = []
        self._href: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("p", "li"):
            if not self._body_depth:
                self._body_text = []
            self._body_depth += 1
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self._in, self._text = "title", []
        elif tag in ("h1", "h2"):
            self._in, self._text = "h", []
        elif tag == "a" and a.get("href"):
            self._href, self._text = urljoin(self.base, a["href"]), []
            self._in = "a"
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.meta[key] = a["content"].strip()
        elif tag == "link" and a.get("href"):
            rel = a.get("rel", "").lower()
            if "icon" in rel:
                self.images.append({"url": urljoin(self.base, a["href"]), "source": "site icon"})
        elif tag == "img":
            src = a.get("src") or a.get("data-src") or ""
            if src and not src.startswith("data:"):
                self.images.append({"url": urljoin(self.base, src), "source": "page image",
                                    "alt": a.get("alt", "")[:80]})

    def handle_data(self, data):
        if self._skip:
            return
        if self._body_depth:
            self._body_text.append(data)
        if self._in:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if tag in ("p", "li") and self._body_depth:
            self._body_depth -= 1
            if not self._body_depth:
                block = " ".join("".join(self._body_text).split())
                if block and len(self.text_blocks) < self.max_blocks:
                    self.text_blocks.append(block[:500])
        text = " ".join("".join(self._text).split())
        if tag == "title" and self._in == "title":
            self.title, self._in = text, None
        elif tag in ("h1", "h2") and self._in == "h":
            if text:
                self.headings.append(text[:120])
            self._in = None
        elif tag == "a" and self._in == "a":
            if self._href:
                self.links.append({"text": text[:80], "url": self._href.split("#")[0]})
            self._in, self._href = None, None


_MAX_PAGE_BYTES = 8_000_000

#: Refusals a browser gets past: bot walls and rate limits, not a page that is not there.
_REFUSED = ("returned 401", "returned 403", "returned 406", "returned 429", "returned 503",
            "could not load")


def r_refusable(reason: str) -> bool:
    return any(code in (reason or "") for code in _REFUSED)


def _browser_html(url: str) -> str:
    """The page as a browser gets it, or "" when no browser can run here."""
    import os
    if os.getenv("SITE_READER_BROWSER", "1") == "0":
        return ""
    try:
        from app.core.page_render import render_page, renderer_available
        if not renderer_available():
            return ""
        return (render_page(url, wait_ms=4000) or {}).get("html") or ""
    except Exception as e:
        log.debug(f"browser read of {url} failed: {e}")
        return ""


def read_site(url: str, *, max_blocks: int = 30, headers: dict | None = None) -> dict:
    """The page's title, description, headings, same-site links and picture candidates.
    `max_blocks` paragraphs are kept: a site's menus alone can fill the default 30, so a
    reader that needs the article itself asks for more."""
    u = (url or "").strip()
    if u and not u.startswith(("http://", "https://")):
        u = "https://" + u
    if not _public_http(u):
        return {"success": False, "error": "not a public http(s) website"}
    html, final, refused = "", u, ""
    try:
        # Site builders ship big pages: a small Wix business site measured over 1.5 MB of
        # HTML, and at that cap it read as "download is too large" - no facts at all.
        r = _get_public(u, _MAX_PAGE_BYTES, headers=headers)
        if r.status_code >= 400:
            refused = f"{u} returned {r.status_code}"
        else:
            html, final = r.text, str(r.url)
    except Exception as e:
        refused = f"could not load {u} ({str(e)[:80]})"
    if refused:
        # A site that turns away a plain request still shows a browser its page: a large
        # retailer's home page answered 403 here and 830,000 characters to the browser, so
        # its logo, pictures and look were all "not on the site". The browser is the
        # fallback page_render exists for - asked only once the cheap read has failed.
        html = _browser_html(u) if r_refusable(refused) else ""
        if not html:
            return {"success": False, "error": refused}
    page = _Page(final, max_blocks)
    try:
        page.feed(html[:_MAX_PAGE_BYTES])
    except Exception as e:
        log.debug(f"site_reader parse stopped early: {e}")

    host = (urlparse(final).hostname or "").removeprefix("www.")
    seen, links = set(), []
    for link in page.links:
        lh = (urlparse(link["url"]).hostname or "").removeprefix("www.")
        key = link["url"].rstrip("/")
        if lh == host and key not in seen and link["url"].startswith("http"):
            seen.add(key)
            links.append(link)

    pictures = []
    for key in ("og:image", "twitter:image"):
        if page.meta.get(key):
            pictures.append({"url": urljoin(final, page.meta[key]), "source": key})
    seen_img = set()
    candidates = []
    for img in pictures + page.images:
        if img["url"] not in seen_img:
            seen_img.add(img["url"])
            candidates.append(img)
    return {
        "success": True,
        "url": final,
        "title": page.title,
        "description": page.meta.get("description") or page.meta.get("og:description") or "",
        "site_name": page.meta.get("og:site_name") or "",
        "theme_color": page.meta.get("theme-color") or "",
        "headings": page.headings[:20],
        "text_blocks": page.text_blocks,
        "links": links[:60],
        "image_candidates": candidates[:40],
    }


def _load_image(url: str):
    from PIL import Image
    if not _public_http(url):
        return None
    try:
        r = _get_public(url, _MAX_BYTES)
        if r.status_code >= 400 or len(r.content) > _MAX_BYTES:
            return None
        img = Image.open(io.BytesIO(r.content))
        img.load()
        return img
    except Exception:
        return None


def _fits(size: tuple[int, int], slot: str) -> bool:
    ratio, min_w, min_h = SLOTS[slot]
    w, h = size
    # After a centre crop to the ratio, is it still big enough?
    crop_w, crop_h = (min(w, h * ratio), min(h, w / ratio))
    return crop_w >= min_w and crop_h >= min_h


def propose_images(site: dict) -> dict:
    """The best picture from the site for each slot, or nothing for a slot it cannot fill.

    Largest usable image wins. The logo comes only from the site's icon or an image the
    site itself labels as its logo - a page photo is never passed off as a brand mark.
    """
    out: dict[str, dict | None] = {"landscape": None, "square": None, "logo": None}
    measured = []
    from concurrent.futures import ThreadPoolExecutor
    candidates = (site.get("image_candidates") or [])[:_MAX_IMAGES]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for cand, img in zip(candidates, pool.map(_load_image, [c["url"] for c in candidates])):
            if img is not None:
                measured.append((cand, img.size))
                img.close()
    for slot in ("landscape", "square"):
        best = None
        for cand, (w, h) in measured:
            if cand["source"] == "site icon":
                continue
            if _fits((w, h), slot) and (best is None or w * h > best[1][0] * best[1][1]):
                best = (cand, (w, h))
        if best:
            out[slot] = {"url": best[0]["url"], "source": best[0]["source"],
                         "width": best[1][0], "height": best[1][1]}
    logo = None
    for cand, (w, h) in measured:
        labelled = cand["source"] == "site icon" or "logo" in (cand.get("alt", "") + cand["url"]).lower()
        if labelled and _fits((w, h), "logo") and (logo is None or w * h > logo[1][0] * logo[1][1]):
            logo = (cand, (w, h))
    if logo:
        out["logo"] = {"url": logo[0]["url"], "source": logo[0]["source"],
                       "width": logo[1][0], "height": logo[1][1]}
    return out


def image_for_slot(url: str, slot: str) -> tuple[bytes, int, int] | None:
    """Download, centre-crop to the slot's shape and re-encode. None when it cannot fit.

    The crop is the same one the approval card previews (object-fit: cover, centred), so the
    picture the founder approved is the picture that uploads.
    """
    img = _load_image(url)
    if img is None or not _fits(img.size, slot):
        return None
    ratio, _, _ = SLOTS[slot]
    w, h = img.size
    cw, ch = int(min(w, h * ratio)), int(min(h, w / ratio))
    left, top = (w - cw) // 2, (h - ch) // 2
    img = img.crop((left, top, left + cw, top + ch))
    if max(img.size) > 1200:
        scale = 1200 / max(img.size)
        img = img.resize((int(img.size[0] * scale), int(img.size[1] * scale)))
    buf = io.BytesIO()
    if slot == "logo":
        img.convert("RGBA").save(buf, "PNG", optimize=True)
    else:
        img.convert("RGB").save(buf, "JPEG", quality=88, optimize=True)
    data = buf.getvalue()
    if len(data) > _MAX_BYTES:
        return None
    return data, img.size[0], img.size[1]
