"""Fetch a page the way a visitor gets it - after its JavaScript has run.

There is exactly one browser fetch in this codebase and this is it. The content path
already had one (Jordan reads a founder's own site to learn their words), the crawler had
none, and the crawler is the one every onboarding depends on. Two copies of a headless
browser launch would drift; one is a fact about how a page is read.

This is a FALLBACK, never the first move. `httpx` answers in a few hundred milliseconds
and most marketing sites are server-rendered because they want to be found. A browser
costs seconds and a few hundred MB, so it is worth paying only once the cheap read has
come back with nothing - which is precisely when the alternative is telling a founder
their company has no website content.
"""
from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: Long enough for an app to ask its API and paint the answer. Measured on a live SPA:
#: at 5s the page still showed loading skeletons where the copy belongs, and a skeleton
#: reads as "this site says nothing" to everything downstream.
DEFAULT_WAIT_MS = 9000

#: Every Chromium launch in the codebase takes these. In a container /dev/shm is 64 MB and
#: Chromium keeps its shared memory there by default; a full-size creative exhausts it and
#: the renderer dies mid-shot. `--disable-dev-shm-usage` moves that to /tmp, and the other
#: two drop work a headless screenshot never needs.
CHROMIUM_ARGS = ["--disable-dev-shm-usage", "--disable-gpu", "--no-zygote"]

_available: bool | None = None


def renderer_available() -> bool:
    """Whether a browser can be launched at all. Asked before promising, never after."""
    global _available
    if _available is None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                p.chromium.launch(args=CHROMIUM_ARGS).close()
            _available = True
        except Exception as e:
            log.info(f"page renderer unavailable, HTTP-only reads: {e}")
            _available = False
    return _available


#: What the page paints, asked of the live DOM. Counting computed styles across every
#: element answers "what colour is this site" the way a visitor would answer it, which a
#: stylesheet cannot: a hex can appear a hundred times in CSS and never reach a pixel.
_SURFACE_JS = """() => {
  const tally = {};
  const bump = (k, v) => { if (!v) return;
    tally[k] = tally[k] || {}; tally[k][v] = (tally[k][v] || 0) + 1; };
  for (const el of document.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    bump('bg', cs.backgroundColor);
    bump('fg', cs.color);
    bump('font', cs.fontFamily.split(',')[0].replace(/["']/g, '').trim());
  }
  const rank = (o) => Object.entries(o || {}).sort((a, b) => b[1] - a[1]).map(e => e[0]);
  return {
    root: getComputedStyle(document.documentElement).backgroundColor,
    body: getComputedStyle(document.body).backgroundColor,
    bg: rank(tally.bg).slice(0, 6),
    fg: rank(tally.fg).slice(0, 6),
    font: rank(tally.font).slice(0, 3),
  };
}"""


def render_page(url: str, *, wait_ms: int = DEFAULT_WAIT_MS,
                timeout_ms: int = 60000, surface: bool = False) -> dict | None:
    """The page after its scripts have run: its HTML, and optionally its real colours.

    One launch answers both questions, which is why they are one function. None still
    means the page could not be read at all - no browser, a refusal, a page that never
    finishes - and callers must handle it.
    """
    if not url:
        return None
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=CHROMIUM_ARGS)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            # `domcontentloaded`, not `networkidle`: a page holding a socket or a wallet
            # connection never goes idle, and waiting for idle times out on a page that
            # has in fact finished drawing.
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(wait_ms)
            out = {"html": page.content() or None, "surface": None}
            if surface:
                try:
                    out["surface"] = page.evaluate(_SURFACE_JS)
                except Exception as e:
                    log.debug(f"surface read failed for {url}: {e}")
            browser.close()
        return out
    except Exception as e:
        log.debug(f"render failed for {url}: {e}")
        return None


def render_page_html(url: str, *, wait_ms: int = DEFAULT_WAIT_MS,
                     timeout_ms: int = 60000) -> str | None:
    """The page's HTML after its scripts have run, or None if it could not be rendered.

    None is a real answer and callers must handle it: no browser installed, a site that
    refuses, a page that never finishes. Returning the shell instead would be worse than
    returning nothing, because the shell parses cleanly into an empty site.
    """
    got = render_page(url, wait_ms=wait_ms, timeout_ms=timeout_ms)
    return (got or {}).get("html")
