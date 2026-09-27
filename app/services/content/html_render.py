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
from app.core.page_render import CHROMIUM_ARGS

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
    const cs = getComputedStyle(el);
    // A BOX THAT CLIPS NOTHING CANNOT OVERFLOW ITSELF. Tight leading is a deliberate
    // choice all through these directions - a figure at line-height .78, a headline at
    // 1.06 - and a glyph line box is taller than the content box it sits in whenever
    // leading is under about 1.2. Read as overflow, that shrank a 340px figure to 292
    // and a headline from 78px to 43px on a frame with 126px of clear space beside it
    // and 180px below, which is why spotlight cards kept coming back half empty. With
    // overflow visible nothing is hidden, so there is nothing to fix; what actually
    // matters - running off the frame, or past a sibling - is the width and page checks.
    const clips = cs.overflowY !== "visible";
    return (
      el.scrollWidth > el.clientWidth + 2 ||
      (clips && el.scrollHeight > el.clientHeight + 2) ||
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
  // GROW BEFORE SHRINKING, for the lines that asked to fill their box. The size they
  // arrive with is a Python estimate of what a font Python cannot see will measure; the
  // browser knows. Correcting only downward left a headline at half the width it had.
  //
  // A GROUP GROWS AS ONE. Sized line by line, the two halves of a single headline came
  // back at 202px and 160px - each correct on its own and wrong together, because a
  // headline is one type size.
  //
  // And the room is measured BEFORE anything moves. A content-sized box grows with the
  // text inside it, so a box measured after each step never says stop: the copy grew
  // until it made the row tall enough to push the figure beside it off the frame.
  const groups = new Map();
  document.querySelectorAll("[data-fill]").forEach((el) => {
    const box = el.closest("[data-fill-box]") || el.parentElement;
    if (!box) return;
    if (!groups.has(box)) groups.set(box, []);
    groups.get(box).push(el);
  });
  groups.forEach((els, box) => {
    const b = box.getBoundingClientRect();
    const availW = b.width, availH = b.height;
    let size = parseFloat(getComputedStyle(els[0]).fontSize);
    if (!size || !availW || !availH) return;
    const widest = () => Math.max.apply(null, els.map((e) => e.scrollWidth));
    const stack = () => els.reduce((h, e) => h + e.getBoundingClientRect().height, 0);
    const cap = size * 2.2;
    const setAll = (px) => els.forEach((e) => { e.style.fontSize = px + "px"; });
    for (const step of [8, 2]) {
      let guard = 60;
      while (size + step <= cap && guard-- > 0) {
        setAll(size + step);
        if (widest() > availW || stack() > availH) { setAll(size); break; }
        size += step;
      }
    }
  });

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
                browser = p.chromium.launch(args=CHROMIUM_ARGS)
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
            browser = p.chromium.launch(args=CHROMIUM_ARGS + ["--font-render-hinting=none"])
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
