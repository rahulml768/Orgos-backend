"""Render a creative from HTML/CSS instead of drawing it pixel by pixel.

PIL got the mark and the words in the right place, and that was as far as it could take
this. What it could not do is the thing that separates a designed asset from a template:
real typographic hierarchy, a rule that sits tight under a word, a number that bleeds off
the edge, a screenshot clipped into a device frame, an accent shape behind the type. Every
one of those is a line of CSS and a paragraph of PIL geometry, and the second option is how
you end up with five layouts that all feel the same.

So the creative is written as a web page and photographed. This is how Canva, Buffer and
every serious template tool actually work, and it is why their output does not read as
generated.

The cost is honest: chromium is ~150MB on disk and a render holds 200-300MB while it runs.
That was not worth paying for "logo plus headline", which is why this arrived only once the
brief became real design.
"""
from __future__ import annotations

from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

_available: bool | None = None

# Canva / Bannerbear / Adobe Express all do this before export: shrink type until
# it lives inside the frame. Playwright photographs whatever is on screen, and
# `overflow:hidden` then silently clips the rest — that is why headlines were
# getting cut and words were drifting after the switch to HTML render.
FIT_TYPE_JS = """
() => {
  const W = document.documentElement.clientWidth;
  const H = document.documentElement.clientHeight;
  const tooBig = (el) => {
    const r = el.getBoundingClientRect();
    return (
      el.scrollWidth > el.clientWidth + 2 ||
      el.scrollHeight > el.clientHeight + 2 ||
      r.right > W + 2 || r.bottom > H + 2 ||
      r.left < -2 || r.top < -2
    );
  };
  const shrink = (el) => {
    const cs = getComputedStyle(el);
    let size = parseFloat(cs.fontSize);
    if (!size || size < 8) return;
    let guard = 48;
    while (size > 16 && tooBig(el) && guard--) {
      size -= 1;
      el.style.fontSize = size + "px";
    }
  };
  document.querySelectorAll(
    "[data-fit], h1, h1 div, blockquote, blockquote div, .num, .said, .said div, .card .t, p, .aside"
  ).forEach(shrink);

  let maxR = 0, maxB = 0;
  document.body.querySelectorAll("*").forEach((el) => {
    const r = el.getBoundingClientRect();
    if (!r.width && !r.height) return;
    maxR = Math.max(maxR, r.right);
    maxB = Math.max(maxB, r.bottom);
  });
  const sx = W / Math.max(maxR, 1);
  const sy = H / Math.max(maxB, 1);
  const s = Math.min(1, sx, sy);
  if (s < 0.992) {
    document.body.style.transformOrigin = "top left";
    document.body.style.transform = "scale(" + s + ")";
  }
}
"""


def renderer_available() -> bool:
    """Whether a browser is installed. Asked before promising, never after failing."""
    global _available
    if _available is None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.launch()
                browser.close()
            _available = True
        except Exception as e:
            log.warning(f"html renderer unavailable: {e}")
            _available = False
    return _available


def render_html(
    html: str,
    out_path: str | Path,
    *,
    width: int = 1200,
    height: int = 628,
    scale: int = 2,
) -> dict:
    """Photograph one page at an exact size.

    `scale=2` renders at twice the pixel density and is not a luxury: text at 1x on a
    1200px canvas is soft the moment a feed resizes it, and soft type is the single
    clearest tell that something was machine-made.
    """
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--font-render-hinting=none"])
            page = browser.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=scale,
            )
            page.set_content(html, wait_until="networkidle")
            # Webfonts resolve after networkidle on a slow link; the page says when it is
            # actually ready to be photographed rather than us guessing at a sleep.
            try:
                page.evaluate("document.fonts.ready")
            except Exception:
                pass
            # Swap-in fonts change metrics. Fit after the face that will actually
            # be photographed, not the fallback that was there on first paint.
            try:
                page.wait_for_timeout(80)
                page.evaluate(FIT_TYPE_JS)
            except Exception as e:
                log.warning(f"type-fit before screenshot failed: {e}")
            try:
                page.screenshot(path=str(out), type="png", animations="disabled")
            except TypeError:
                page.screenshot(path=str(out), type="png")
            browser.close()
    except Exception as e:
        log.error(f"html render failed: {e}")
        return {"success": False, "error": f"render failed: {e}"}
    if not out.exists() or out.stat().st_size < 1000:
        return {"success": False, "error": "renderer produced no image"}
    return {"success": True, "file_path": str(out),
            "width": width * scale, "height": height * scale,
            "bytes": out.stat().st_size}
