"""
Web Content Service - fetch and extract readable text from a URL or a PDF.

Two jobs a research agent constantly needs and previously could not do first-class:
  - scrape_url:  pull the main readable content out of a web page (boilerplate removed)
  - read_pdf:    extract text from a PDF, by URL or from raw bytes

Both are read-only fetches. They refuse anything that isn't a public http(s) URL and
block private / loopback / cloud-metadata addresses - an agent following a link found on
the web must never be a way to reach this server's own internal network (SSRF).
"""

from __future__ import annotations

import io
import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from app.core.logger import get_logger

log = get_logger(__name__)

# A real browser UA - many sites return 403/empty to obvious bots.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
# A bare UA still trips some bot filters (Wikipedia, Cloudflare). The rest of a normal
# browser's header set is what makes the request look human enough to serve.
_BROWSER_HEADERS = {
    "User-Agent": _UA,
    "Accept-Language": "en-US,en;q=0.9",
    # No "br": httpx has no brotli decoder installed, so promising it means a server can
    # send brotli we can't read. Only advertise what we can actually decompress.
    "Accept-Encoding": "gzip, deflate",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}
# Some sites (Wikipedia, and other well-behaved hosts) reject a browser-mimicking UA and
# instead ask crawlers to identify themselves with contact info. When the browser UA is
# refused, retry once as an honest, named bot - the compliant thing to do, not a trick.
_POLITE_UA = (
    "AgentraResearchBot/1.0 (+https://agentra.live/bot; research assistant fetching a "
    "user-requested page)"
)
_MAX_BYTES = 12 * 1024 * 1024      # 12 MB - refuse to slurp a huge file into memory
_MAX_TEXT = 40_000                 # chars handed back to the LLM (≈10k tokens)
_MAX_PDF_PAGES = 50


def _is_public_url(url: str) -> tuple[bool, str]:
    """True only for an http(s) URL that resolves to a public address."""
    try:
        p = urlparse(url)
    except Exception:
        return False, "malformed URL"
    if p.scheme not in ("http", "https"):
        return False, "only http/https URLs are allowed"
    host = p.hostname
    if not host:
        return False, "no host in URL"
    # Resolve every address the host maps to and reject if ANY is private - a public
    # name pointed at 127.0.0.1 is the classic SSRF bypass.
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False, f"could not resolve host '{host}'"
    for info in infos:
        ip = info[4][0]
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_reserved or addr.is_multicast):
            return False, "URL points to a private/internal address"
    return True, ""


def _fetch(url: str, *, accept: str) -> tuple[bytes | None, str | None, str | None]:
    """Return (body, content_type, error). Streams so an over-large body is cut off."""
    ok, reason = _is_public_url(url)
    if not ok:
        return None, None, reason

    def _attempt(ua: str) -> tuple[bytes | None, str | None, str | None, int]:
        headers = {**_BROWSER_HEADERS, "User-Agent": ua, "Accept": accept}
        try:
            with httpx.Client(
                timeout=25, follow_redirects=True, headers=headers, max_redirects=5,
            ) as client:
                with client.stream("GET", url) as resp:
                    status = resp.status_code
                    if status >= 400:
                        return None, None, f"HTTP {status} fetching the page", status
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        total += len(chunk)
                        if total > _MAX_BYTES:
                            return None, None, "file is too large to read (over 12 MB)", status
                        chunks.append(chunk)
                    return b"".join(chunks), ctype, None, status
        except httpx.TimeoutException:
            return None, None, "the site took too long to respond (timeout)", 0
        except Exception as e:
            return None, None, f"could not fetch the page: {e}", 0

    body, ctype, err, status = _attempt(_UA)
    # 403/429 from the browser UA usually means "identify yourself" - retry as a named bot.
    if err and status in (403, 429):
        body, ctype, err, _ = _attempt(_POLITE_UA)
    return body, ctype, err


def scrape_url(url: str) -> dict:
    """Extract the main readable content of a web page.

    Returns {"success", "url", "title", "text", "truncated"} or {"success": False,
    "error"}. If the URL is actually a PDF, transparently reads it as one.
    """
    body, ctype, err = _fetch(url, accept="text/html,application/xhtml+xml")
    if err:
        return {"success": False, "error": err}
    if ctype == "application/pdf" or url.lower().split("?")[0].endswith(".pdf"):
        return _pdf_from_bytes(body or b"", source=url)

    import trafilatura

    html = None
    for enc in ("utf-8", "latin-1"):
        try:
            html = (body or b"").decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if html is None:
        return {"success": False, "error": "could not decode the page text"}

    extracted = trafilatura.extract(
        html, include_comments=False, include_tables=True, favor_recall=True,
    )
    if not extracted or not extracted.strip():
        return {
            "success": False,
            "error": "no readable article content on this page (may be JS-rendered, a "
                     "login wall, or an app shell)",
        }
    meta = trafilatura.extract_metadata(html)
    title = getattr(meta, "title", None) if meta else None
    text = extracted.strip()
    truncated = len(text) > _MAX_TEXT
    return {
        "success": True,
        "url": url,
        "title": (title or "").strip() or None,
        "text": text[:_MAX_TEXT],
        "truncated": truncated,
    }


def read_pdf(url: str) -> dict:
    """Extract text from a PDF at a public URL."""
    body, ctype, err = _fetch(url, accept="application/pdf,*/*")
    if err:
        return {"success": False, "error": err}
    return _pdf_from_bytes(body or b"", source=url)


def _pdf_from_bytes(data: bytes, *, source: str = "") -> dict:
    """Shared PDF extraction - used by read_pdf and by scrape_url when a link is a PDF."""
    if not data:
        return {"success": False, "error": "the PDF was empty"}
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
    except Exception as e:
        return {"success": False, "error": f"this doesn't look like a valid PDF: {e}"}

    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")  # many PDFs are "encrypted" with an empty owner password
        except Exception:
            return {"success": False, "error": "the PDF is password-protected"}

    total_pages = len(reader.pages)
    pages_out: list[str] = []
    chars = 0
    for i, page in enumerate(reader.pages[:_MAX_PDF_PAGES]):
        try:
            t = (page.extract_text() or "").strip()
        except Exception:
            t = ""
        if t:
            pages_out.append(f"[Page {i + 1}]\n{t}")
            chars += len(t)
        if chars > _MAX_TEXT:
            break
    text = "\n\n".join(pages_out).strip()
    if not text:
        return {
            "success": False,
            "error": "no extractable text - the PDF is likely scanned images (would need "
                     "OCR, not a text read)",
        }
    return {
        "success": True,
        "url": source or None,
        "pages": total_pages,
        "pages_read": min(total_pages, _MAX_PDF_PAGES),
        "text": text[:_MAX_TEXT],
        "truncated": len(text) > _MAX_TEXT or total_pages > _MAX_PDF_PAGES,
    }
