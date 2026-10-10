"""Turn a slide plan into a designed deck: an editable .pptx and one PNG per slide.

Slides used to be pictures. Each one was a prompt to an image model with the slide copy
pasted into it, and image models draw letters rather than set them: words came back
misspelt, bullets ran into each other, and no two slides shared a grid, so ten slides
read as ten unrelated posters. The local fallback was worse in a different way - every
slide was the same headline-on-navy card. And there was no PowerPoint at all, only a PDF
of images nobody could edit.

A deck is a layout problem, not an illustration problem. So the plan names a layout per
slide (title, bullets, two columns, numbers, a table, a timeline, a quote, a close), and
this module sets the actual copy into that layout twice: once as native PowerPoint
shapes, so the founder can open and change it, and once as HTML photographed by the
shared browser, so the preview and the PDF show exactly the same slide.

Nothing here writes copy. Every word placed comes from the plan, and a slide whose layout
fields are missing is downgraded to plain bullets rather than padded.
"""
from __future__ import annotations

import html
import io
import re
from dataclasses import dataclass

from app.core.logger import get_logger

log = get_logger(__name__)

LAYOUTS = ("title", "section", "bullets", "two_column", "stats", "comparison",
           "timeline", "quote", "closing")

#: Slide canvas the HTML is laid out on. Photographed at 1.5x, it is 1920x1080.
W, H = 1280, 720
PREVIEW_SCALE = 1.5

_MAX_SLIDES = 12


@dataclass(frozen=True)
class Theme:
    dark: str = "#1A1F36"
    accent: str = "#E8915A"
    light: str = "#F7F5F2"
    card: str = "#FFFFFF"
    ink: str = "#1A1F36"
    muted: str = "#5B6178"
    soft: str = "#AEB3C7"
    line: str = "#E4DFD8"


DEFAULT_THEME = Theme()


# ---------------------------------------------------------------- plan cleaning

def _text(value, limit: int = 160) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    clean = re.sub(r"\s+", " ", str(value)).strip()
    clean = re.sub(r"^[•\-\*•]+\s*", "", clean)
    if len(clean) > limit:
        clean = clean[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return clean


def _list(value, *, limit: int = 6, chars: int = 160) -> list[str]:
    if isinstance(value, str):
        value = [v for v in value.split("\n")]
    if not isinstance(value, list):
        return []
    out = [_text(v, chars) for v in value]
    return [v for v in out if v][:limit]


def _column(value) -> dict:
    if not isinstance(value, dict):
        return {}
    heading = _text(value.get("heading") or value.get("title"), 60)
    bullets = _list(value.get("bullets") or value.get("points"), limit=5, chars=120)
    return {"heading": heading, "bullets": bullets} if heading and bullets else {}


def normalize_slide(raw: dict, num: int) -> dict:
    """One slide with only the fields its layout uses, or plain bullets when it lacks them."""
    raw = raw if isinstance(raw, dict) else {}
    layout = str(raw.get("layout") or "").strip().lower().replace("-", "_").replace(" ", "_")
    slide = {
        "num": num,
        "layout": layout if layout in LAYOUTS else "bullets",
        "headline": _text(raw.get("headline") or raw.get("title"), 90),
        "kicker": _text(raw.get("kicker"), 40),
        "subtitle": _text(raw.get("subtitle"), 160),
        "bullets": _list(raw.get("bullets") if raw.get("bullets") is not None
                         else raw.get("body")),
        "notes": _text(raw.get("notes") or raw.get("speaker_notes"), 1200),
    }
    lay = slide["layout"]
    if lay == "two_column":
        left, right = _column(raw.get("left")), _column(raw.get("right"))
        if left and right:
            slide.update(left=left, right=right)
        else:
            slide["layout"] = "bullets"
    elif lay == "stats":
        stats = []
        for s in raw.get("stats") or []:
            if isinstance(s, dict):
                value, label = _text(s.get("value"), 12), _text(s.get("label"), 70)
                if value and label:
                    stats.append({"value": value, "label": label})
        if 2 <= len(stats):
            slide["stats"] = stats[:4]
        else:
            slide["layout"] = "bullets"
    elif lay == "comparison":
        # A blank first header is normal (the row-label column), so blanks keep their place.
        columns = [_text(c, 32) for c in (raw.get("columns") or [])
                   if isinstance(raw.get("columns"), list)][:4]
        rows = []
        for row in raw.get("rows") or []:
            cells = [_text(c, 80) for c in row] if isinstance(row, list) else []
            if len(cells) == len(columns) and any(cells):
                rows.append(cells)
        if len(columns) >= 2 and sum(bool(c) for c in columns) >= 2 and rows:
            slide.update(columns=columns, rows=rows[:6])
        else:
            slide["layout"] = "bullets"
    elif lay == "timeline":
        steps = []
        for s in raw.get("steps") or []:
            if isinstance(s, dict):
                label, detail = _text(s.get("label"), 28), _text(s.get("detail"), 110)
                if label and detail:
                    steps.append({"label": label, "detail": detail})
        if len(steps) >= 2:
            slide["steps"] = steps[:5]
        else:
            slide["layout"] = "bullets"
    elif lay == "quote":
        quote = _text(raw.get("quote"), 240)
        if quote:
            slide.update(quote=quote, attribution=_text(raw.get("attribution"), 80))
        else:
            slide["layout"] = "bullets"
    if not slide["headline"]:
        slide["headline"] = f"Slide {num}"
    return slide


def slide_text(slide: dict) -> str:
    """The copy a slide carries besides its headline, as plain lines."""
    lines: list[str] = []
    if slide.get("subtitle"):
        lines.append(slide["subtitle"])
    lines += [f"• {b}" for b in slide.get("bullets") or []]
    for side in ("left", "right"):
        col = slide.get(side)
        if col:
            lines.append(col["heading"] + ":")
            lines += [f"• {b}" for b in col["bullets"]]
    lines += [f"{s['value']} - {s['label']}" for s in slide.get("stats") or []]
    if slide.get("columns"):
        lines.append(" | ".join(slide["columns"]))
        lines += [" | ".join(r) for r in slide.get("rows") or []]
    lines += [f"{s['label']}: {s['detail']}" for s in slide.get("steps") or []]
    if slide.get("quote"):
        lines.append(f"“{slide['quote']}”"
                     + (f" - {slide['attribution']}" if slide.get("attribution") else ""))
    return "\n".join(lines)


def has_body(slide: dict) -> bool:
    """A finished slide carries copy beyond its headline. A cover or divider may be
    just its headline; every other layout must say something underneath it."""
    if slide.get("layout") in ("title", "section") and slide.get("headline"):
        return True
    return bool(slide_text(slide).strip())


def normalize_deck(plan: dict, *, limit: int | None = None) -> dict:
    plan = plan if isinstance(plan, dict) else {}
    raw = [s for s in (plan.get("slides") or []) if isinstance(s, dict)]
    raw = raw[: min(limit or _MAX_SLIDES, _MAX_SLIDES)]
    slides = [normalize_slide(s, n) for n, s in enumerate(raw, start=1)]
    return {"title": _text(plan.get("title"), 90) or "Presentation",
            "subtitle": _text(plan.get("subtitle"), 160),
            "slides": slides}


# ---------------------------------------------------------------- HTML preview

_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:%(W)dpx;height:%(H)dpx;overflow:hidden}
body{font-family:Inter,"Segoe UI","Helvetica Neue",Arial,"Liberation Sans",sans-serif;
  -webkit-font-smoothing:antialiased;color:%(ink)s;background:%(light)s}
.s{position:relative;overflow:hidden;width:%(W)dpx;height:%(H)dpx;padding:64px 72px 70px;
  display:flex;flex-direction:column}
.dark{background:%(dark)s;color:#fff}
.k{font-size:15px;font-weight:700;letter-spacing:.16em;text-transform:uppercase;
  color:%(accent)s;margin-bottom:14px}
h1{font-size:44px;line-height:1.15;font-weight:800;letter-spacing:-.01em;max-width:1080px}
.rule{width:56px;height:5px;border-radius:3px;background:%(accent)s;margin:20px 0 28px}
.body{flex:1;min-height:0;display:flex;flex-direction:column;justify-content:center}
ul.b{list-style:none;display:flex;flex-direction:column;gap:18px}
ul.b li{position:relative;padding-left:34px;font-size:27px;line-height:1.38;color:%(ink)s}
ul.b li:before{content:"";position:absolute;left:0;top:13px;width:13px;height:13px;
  border-radius:3px;background:%(accent)s}
.dark ul.b li{color:#E9EAF1}
.cards{display:grid;gap:22px}
.card{background:%(card)s;border:1px solid %(line)s;border-radius:16px;padding:28px 28px;
  box-shadow:0 1px 2px rgba(26,31,54,.05)}
.card .n{font-size:15px;font-weight:800;color:%(accent)s;letter-spacing:.1em;margin-bottom:12px}
.card p{font-size:25px;line-height:1.4}
.card h3{font-size:27px;font-weight:800;margin-bottom:16px;padding-bottom:14px;
  border-bottom:3px solid %(accent)s;display:inline-block}
.card ul.b{gap:14px}.card ul.b li{font-size:23px;padding-left:28px}
.card ul.b li:before{top:11px;width:11px;height:11px}
.stat .v{font-size:66px;font-weight:800;color:%(accent)s;line-height:1;margin-bottom:16px;
  letter-spacing:-.02em}
.stat .l{font-size:22px;line-height:1.35;color:%(muted)s}
table{width:100%%;border-collapse:separate;border-spacing:0;font-size:21px;
  background:%(card)s;border-radius:14px;overflow:hidden;border:1px solid %(line)s}
th{background:%(dark)s;color:#fff;text-align:left;padding:16px 20px;font-weight:700}
td{padding:14px 20px;border-top:1px solid %(line)s;line-height:1.35;vertical-align:top}
tr:nth-child(even) td{background:#FBFAF8}
td:first-child{font-weight:700}
.tl{display:flex;gap:20px;position:relative;padding-top:8px}
.tl:before{content:"";position:absolute;left:30px;right:30px;top:37px;height:3px;
  background:%(line)s}
.step{flex:1;position:relative}
.dot{width:58px;height:58px;border-radius:50%%;background:%(dark)s;color:#fff;
  font-weight:800;font-size:20px;display:flex;align-items:center;justify-content:center;
  border:5px solid %(light)s;position:relative;margin-bottom:18px}
.step:first-child .dot{background:%(accent)s}
.step h4{font-size:24px;font-weight:800;margin-bottom:8px}
.step p{font-size:20px;line-height:1.4;color:%(muted)s}
.foot{position:absolute;left:72px;right:72px;bottom:26px;display:flex;
  justify-content:space-between;font-size:13px;color:%(muted)s;letter-spacing:.04em}
.dark .foot{color:%(soft)s}
.orb{position:absolute;border-radius:50%%}
"""


def _e(value: str) -> str:
    return html.escape(value or "", quote=True)


def _bullets(items: list[str]) -> str:
    return '<ul class="b">' + "".join(f"<li>{_e(b)}</li>" for b in items) + "</ul>"


def _head(slide: dict, *, size: int | None = None) -> str:
    kicker = f'<div class="k">{_e(slide["kicker"])}</div>' if slide.get("kicker") else ""
    style = f' style="font-size:{size}px"' if size else ""
    return f'{kicker}<h1 data-fit{style}>{_e(slide["headline"])}</h1><div class="rule"></div>'


def _orbs(theme: Theme) -> str:
    return (f'<div class="orb" style="width:520px;height:520px;right:-170px;top:-190px;'
            f'background:{theme.accent};opacity:.16"></div>'
            f'<div class="orb" style="width:300px;height:300px;right:120px;bottom:-170px;'
            f'border:2px solid {theme.accent};opacity:.35"></div>')


def slide_html(slide: dict, deck: dict, theme: Theme = DEFAULT_THEME) -> str:
    total = len(deck.get("slides") or []) or 1
    lay = slide["layout"]
    dark = lay in ("title", "section", "quote", "closing")
    foot = (f'<div class="foot"><span>{_e(deck.get("title", ""))}</span>'
            f'<span>{slide["num"]:02d} / {total:02d}</span></div>')
    if lay == "title":
        sub = slide.get("subtitle") or (" · ".join(slide.get("bullets") or [])[:160])
        inner = (_orbs(theme) +
                 '<div class="body" style="justify-content:center;max-width:900px">'
                 + (f'<div class="k">{_e(slide["kicker"])}</div>' if slide.get("kicker") else "")
                 + f'<h1 data-fit style="font-size:64px;line-height:1.08">{_e(slide["headline"])}</h1>'
                 '<div class="rule" style="margin:30px 0"></div>'
                 + (f'<p data-fit style="font-size:26px;line-height:1.45;color:{theme.soft}">'
                    f'{_e(sub)}</p>' if sub else "")
                 + "</div>")
        foot = ""
    elif lay == "section":
        inner = (_orbs(theme) + '<div class="body" style="max-width:960px">'
                 f'<div style="font-size:120px;font-weight:800;color:{theme.accent};'
                 f'line-height:1;margin-bottom:24px">{slide["num"]:02d}</div>'
                 f'<h1 data-fit style="font-size:54px">{_e(slide["headline"])}</h1>'
                 + (f'<p style="font-size:24px;line-height:1.45;color:{theme.soft};margin-top:22px">'
                    f'{_e(slide.get("subtitle") or " · ".join(slide.get("bullets") or []))}</p>')
                 + "</div>")
    elif lay == "quote":
        inner = ('<div class="body" style="max-width:1000px">'
                 f'<div style="font-size:150px;line-height:.8;color:{theme.accent};'
                 f'font-family:Georgia,serif;height:90px">“</div>'
                 f'<blockquote data-fit style="font-size:40px;line-height:1.3;font-weight:700">'
                 f'{_e(slide["quote"])}</blockquote>'
                 + (f'<div style="margin-top:28px;font-size:20px;color:{theme.soft}">'
                    f'— {_e(slide.get("attribution", ""))}</div>' if slide.get("attribution") else "")
                 + (f'<div style="margin-top:34px;font-size:18px;color:{theme.soft}">'
                    f'{_e(slide["headline"])}</div>')
                 + "</div>")
    elif lay == "closing":
        inner = (_orbs(theme) + '<div class="body" style="max-width:940px">'
                 + (f'<div class="k">{_e(slide["kicker"])}</div>' if slide.get("kicker") else "")
                 + f'<h1 data-fit style="font-size:54px">{_e(slide["headline"])}</h1>'
                 '<div class="rule"></div>'
                 + (_bullets(slide["bullets"]) if slide.get("bullets") else
                    f'<p style="font-size:26px;color:{theme.soft}">{_e(slide.get("subtitle", ""))}</p>')
                 + "</div>")
    elif lay == "two_column":
        cols = "".join(
            f'<div class="card"><h3>{_e(slide[s]["heading"])}</h3>'
            f'{_bullets(slide[s]["bullets"])}</div>' for s in ("left", "right"))
        inner = (_head(slide) + '<div class="body"><div class="cards" '
                 f'style="grid-template-columns:1fr 1fr">{cols}</div></div>')
    elif lay == "stats":
        stats = slide["stats"]
        cards = "".join(f'<div class="card stat"><div class="v">{_e(s["value"])}</div>'
                        f'<div class="l">{_e(s["label"])}</div></div>' for s in stats)
        note = (f'<p style="font-size:20px;color:{theme.muted};margin-top:26px">'
                f'{_e(slide["bullets"][0])}</p>' if slide.get("bullets") else "")
        inner = (_head(slide) + '<div class="body"><div class="cards" '
                 f'style="grid-template-columns:repeat({len(stats)},1fr)">{cards}</div>'
                 f'{note}</div>')
    elif lay == "comparison":
        head = "".join(f"<th>{_e(c)}</th>" for c in slide["columns"])
        rows = "".join("<tr>" + "".join(f"<td>{_e(c)}</td>" for c in r) + "</tr>"
                       for r in slide["rows"])
        inner = (_head(slide) + f'<div class="body"><table><thead><tr>{head}</tr></thead>'
                 f"<tbody>{rows}</tbody></table></div>")
    elif lay == "timeline":
        steps = "".join(f'<div class="step"><div class="dot">{i}</div>'
                        f'<h4>{_e(s["label"])}</h4><p>{_e(s["detail"])}</p></div>'
                        for i, s in enumerate(slide["steps"], start=1))
        inner = _head(slide) + f'<div class="body"><div class="tl">{steps}</div></div>'
    else:  # bullets
        items = slide.get("bullets") or [slide.get("subtitle") or ""]
        if 2 <= len(items) <= 3 and all(len(b) <= 140 for b in items):
            cards = "".join(f'<div class="card"><div class="n">{i:02d}</div><p>{_e(b)}</p></div>'
                            for i, b in enumerate(items, start=1))
            body = (f'<div class="cards" style="grid-template-columns:repeat({len(items)},1fr)">'
                    f"{cards}</div>")
        else:
            body = _bullets(items)
        inner = _head(slide) + f'<div class="body">{body}</div>'
    css = _CSS % {"W": W, "H": H, **theme.__dict__}
    return (f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head>'
            f'<body><div class="s{" dark" if dark else ""}">{inner}{foot}</div></body></html>')


#: Shrink copy until every slide fits its frame. The creative fitter scales the whole page
#: when anything sits past the edge, and a deck's decorative circles always do.
FIT_JS = """
() => {
  const shrink = (els, factor) => els.forEach((el) => {
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs > 13) el.style.fontSize = (fs * factor) + "px";
  });
  document.querySelectorAll("h1[data-fit], blockquote[data-fit]").forEach((h) => {
    const lh = parseFloat(getComputedStyle(h).lineHeight) || 50;
    let guard = 30;
    while (h.getBoundingClientRect().height > lh * 3.2 && guard--) shrink([h], 0.94);
  });
  const body = document.querySelector(".body");
  if (!body) return;
  const over = () => body.scrollHeight > body.clientHeight + 2 ||
                     body.scrollWidth > body.clientWidth + 2;
  let guard = 40;
  while (over() && guard--) shrink([...body.querySelectorAll("*")], 0.95);
}
"""


def render_previews(deck: dict, theme: Theme = DEFAULT_THEME) -> list[bytes] | None:
    """PNG bytes for every slide in order, or None when no browser can render them.

    One browser for the whole deck: the shared slot allows a single Chromium per process,
    and a launch per slide would hold it ten times as long.
    """
    from app.services.content.html_render import renderer_available

    slides = deck.get("slides") or []
    if not slides or not renderer_available():
        return None
    try:
        from app.core.page_render import browser

        shots: list[bytes] = []
        with browser(extra_args=("--font-render-hinting=none",)) as b:
            page = b.new_page(viewport={"width": W, "height": H},
                              device_scale_factor=PREVIEW_SCALE)
            for slide in slides:
                page.set_content(slide_html(slide, deck, theme), wait_until="load")
                try:
                    page.evaluate(FIT_JS)
                except Exception as exc:
                    log.debug("deck type-fit skipped: %s", exc)
                shots.append(page.screenshot(type="png"))
        return shots if len(shots) == len(slides) else None
    except Exception as exc:
        log.warning("deck preview render failed: %s", exc)
        return None


# ---------------------------------------------------------------- PowerPoint

def build_pptx(deck: dict, theme: Theme = DEFAULT_THEME) -> bytes:
    """A native, editable 16:9 PowerPoint of the same slides, with speaker notes."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    blank = prs.slide_layouts[6]
    # The HTML canvas is 1280x720; one unit there is this many EMU here.
    u = 12192000 / W

    def rgb(hexv: str) -> RGBColor:
        return RGBColor.from_string(hexv.lstrip("#").upper())

    def px(v: float) -> Emu:
        return Emu(int(v * u))

    def box(s, x, y, w, h, fill=None, line=None, shape=MSO_SHAPE.RECTANGLE, radius=None):
        shp = s.shapes.add_shape(shape, px(x), px(y), px(w), px(h))
        if fill:
            shp.fill.solid()
            shp.fill.fore_color.rgb = rgb(fill)
        else:
            shp.fill.background()
        if line:
            shp.line.color.rgb = rgb(line)
            shp.line.width = Pt(0.75)
        else:
            shp.line.fill.background()
        if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
            shp.adjustments[0] = radius
        shp.shadow.inherit = False
        return shp

    def text(s, x, y, w, h, value, size, color, *, bold=False, align=PP_ALIGN.LEFT,
             anchor=MSO_ANCHOR.TOP, spacing=1.15, font="Calibri"):
        tb = s.shapes.add_textbox(px(x), px(y), px(w), px(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        lines = value if isinstance(value, list) else [value]
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            p.line_spacing = spacing
            run = p.add_run()
            run.text = line
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.name = font
            run.font.color.rgb = rgb(color)
        return tb

    def bullets(s, x, y, w, h, items, size, color, gap=14):
        tb = s.shapes.add_textbox(px(x), px(y), px(w), px(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        for i, item in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.line_spacing = 1.2
            p.space_after = Pt(gap)
            mark = p.add_run()
            mark.text = "■  "
            mark.font.size = Pt(size * 0.7)
            mark.font.color.rgb = rgb(theme.accent)
            run = p.add_run()
            run.text = item
            run.font.size = Pt(size)
            run.font.name = "Calibri"
            run.font.color.rgb = rgb(color)
        return tb

    def fit(value: str, base: int, room: int) -> int:
        """A point size the copy can live at - python-pptx cannot measure type."""
        n = len(value or "")
        return base if n <= room else max(int(base * (room / n) ** 0.5), int(base * 0.6))

    def header(s, slide, y=64):
        if slide.get("kicker"):
            text(s, 72, y, 1000, 24, slide["kicker"].upper(), 12, theme.accent, bold=True)
            y += 34
        size = fit(slide["headline"], 32, 60)
        text(s, 72, y, 1100, 100, slide["headline"], size, theme.ink, bold=True, spacing=1.05)
        lines = 1 if len(slide["headline"]) * size < 2000 else 2
        y += 44 * lines + (8 if lines == 2 else 0)
        box(s, 72, y + 14, 56, 5, fill=theme.accent, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
        return y + 48

    def footer(s, slide, total, dark=False):
        color = theme.soft if dark else theme.muted
        text(s, 72, 686, 700, 18, deck.get("title", ""), 9, color)
        text(s, 1008, 686, 200, 18, f"{slide['num']:02d} / {total:02d}", 9, color,
             align=PP_ALIGN.RIGHT)

    def orbs(s):
        o = box(s, 930, -190, 520, 520, fill=theme.accent, shape=MSO_SHAPE.OVAL)
        _alpha(o, 16)
        ring = box(s, 860, 590, 300, 300, line=theme.accent, shape=MSO_SHAPE.OVAL)
        ring.line.width = Pt(1.5)

    slides = deck.get("slides") or []
    total = len(slides) or 1
    for slide in slides:
        s = prs.slides.add_slide(blank)
        lay = slide["layout"]
        dark = lay in ("title", "section", "quote", "closing")
        box(s, 0, 0, W, H, fill=theme.dark if dark else theme.light)
        if lay == "title":
            orbs(s)
            y = 220
            if slide.get("kicker"):
                text(s, 72, y - 40, 800, 24, slide["kicker"].upper(), 12, theme.accent, bold=True)
            text(s, 72, y, 880, 190, slide["headline"], fit(slide["headline"], 46, 50),
                 "#FFFFFF", bold=True, spacing=1.0, anchor=MSO_ANCHOR.BOTTOM)
            box(s, 72, y + 214, 56, 5, fill=theme.accent, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
            sub = slide.get("subtitle") or " · ".join(slide.get("bullets") or [])
            if sub:
                text(s, 72, y + 244, 860, 120, sub, 18, theme.soft, spacing=1.3)
        elif lay == "section":
            orbs(s)
            text(s, 72, 170, 400, 130, f"{slide['num']:02d}", 80, theme.accent, bold=True)
            text(s, 72, 310, 960, 150, slide["headline"], fit(slide["headline"], 40, 60),
                 "#FFFFFF", bold=True, spacing=1.05)
            sub = slide.get("subtitle") or " · ".join(slide.get("bullets") or [])
            if sub:
                text(s, 72, 470, 960, 100, sub, 17, theme.soft, spacing=1.3)
            footer(s, slide, total, dark=True)
        elif lay == "quote":
            text(s, 72, 110, 200, 120, "“", 110, theme.accent, font="Georgia")
            text(s, 72, 230, 1000, 240, slide["quote"], fit(slide["quote"], 30, 140),
                 "#FFFFFF", bold=True, spacing=1.2)
            if slide.get("attribution"):
                text(s, 72, 490, 900, 30, f"— {slide['attribution']}", 15, theme.soft)
            text(s, 72, 540, 900, 30, slide["headline"], 13, theme.soft)
            footer(s, slide, total, dark=True)
        elif lay == "closing":
            orbs(s)
            y = 150
            if slide.get("kicker"):
                text(s, 72, y, 800, 24, slide["kicker"].upper(), 12, theme.accent, bold=True)
                y += 36
            text(s, 72, y, 940, 140, slide["headline"], fit(slide["headline"], 40, 60),
                 "#FFFFFF", bold=True, spacing=1.05)
            box(s, 72, y + 150, 56, 5, fill=theme.accent, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
            if slide.get("bullets"):
                bullets(s, 72, y + 186, 940, 300, slide["bullets"], 18, "#E9EAF1")
            elif slide.get("subtitle"):
                text(s, 72, y + 186, 940, 120, slide["subtitle"], 18, theme.soft)
            footer(s, slide, total, dark=True)
        else:
            top = header(s, slide)
            room = 650 - top
            if lay == "two_column":
                for i, side in enumerate(("left", "right")):
                    x = 72 + i * 578
                    longest = max(len(slide[k]["bullets"]) for k in ("left", "right"))
                    ch = min(room, 130 + longest * 52)
                    box(s, x, top, 558, ch, fill=theme.card, line=theme.line,
                        shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
                    text(s, x + 28, top + 26, 500, 34, slide[side]["heading"], 20, theme.ink,
                         bold=True)
                    box(s, x + 28, top + 68, 80, 3, fill=theme.accent)
                    bullets(s, x + 28, top + 92, 500, ch - 110, slide[side]["bullets"],
                            17, theme.ink, gap=8)
            elif lay == "stats":
                stats = slide["stats"]
                gap = 22
                cw = (1136 - gap * (len(stats) - 1)) / len(stats)
                ch = min(room - (50 if slide.get("bullets") else 0), 220)
                for i, st in enumerate(stats):
                    x = 72 + i * (cw + gap)
                    box(s, x, top, cw, ch, fill=theme.card, line=theme.line,
                        shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
                    text(s, x + 28, top + 30, cw - 56, 80, st["value"],
                         fit(st["value"], 46, 6), theme.accent, bold=True)
                    text(s, x + 28, top + 118, cw - 56, ch - 130, st["label"], 16, theme.muted,
                         spacing=1.25)
                if slide.get("bullets"):
                    text(s, 72, top + ch + 22, 1136, 40, slide["bullets"][0], 14, theme.muted)
            elif lay == "comparison":
                cols, rows = slide["columns"], slide["rows"]
                rh = min(56, room / (len(rows) + 1))
                shape = s.shapes.add_table(len(rows) + 1, len(cols), px(72), px(top),
                                           px(1136), px(rh * (len(rows) + 1)))
                table = shape.table
                for c, name in enumerate(cols):
                    cell = table.cell(0, c)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = rgb(theme.dark)
                    _cell(cell, name, 15, "#FFFFFF", bold=True)
                for r, row in enumerate(rows, start=1):
                    for c, value in enumerate(row):
                        cell = table.cell(r, c)
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = rgb(theme.card if r % 2 else "#FBFAF8")
                        _cell(cell, value, 14, theme.ink, bold=c == 0)
            elif lay == "timeline":
                steps = slide["steps"]
                sw = 1136 / len(steps)
                box(s, 72 + 29, top + 37, 1136 - sw + 0, 3, fill=theme.line)
                for i, st in enumerate(steps):
                    x = 72 + i * sw
                    dot = box(s, x, top + 8, 60, 60,
                              fill=theme.accent if i == 0 else theme.dark, shape=MSO_SHAPE.OVAL)
                    dot.line.color.rgb = rgb(theme.light)
                    dot.line.width = Pt(4)
                    text(s, x, top + 8, 60, 60, str(i + 1), 16, "#FFFFFF", bold=True,
                         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
                    text(s, x, top + 88, sw - 24, 34, st["label"], 18, theme.ink, bold=True)
                    text(s, x, top + 126, sw - 24, room - 130, st["detail"], 15, theme.muted,
                         spacing=1.25)
            else:
                items = slide.get("bullets") or [slide.get("subtitle") or ""]
                if 2 <= len(items) <= 3 and all(len(b) <= 140 for b in items):
                    gap = 22
                    cw = (1136 - gap * (len(items) - 1)) / len(items)
                    ch = min(room, 250)
                    for i, item in enumerate(items):
                        x = 72 + i * (cw + gap)
                        box(s, x, top, cw, ch, fill=theme.card, line=theme.line,
                            shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
                        text(s, x + 28, top + 28, 80, 24, f"{i + 1:02d}", 12, theme.accent,
                             bold=True)
                        text(s, x + 28, top + 64, cw - 56, ch - 90, item, 19, theme.ink,
                             spacing=1.3)
                else:
                    longest = max((len(b) for b in items), default=0)
                    size = 20 if len(items) <= 4 and longest <= 110 else 17
                    bullets(s, 72, top + 6, 1100, room, items, size, theme.ink)
            footer(s, slide, total)
        notes = slide.get("notes") or slide_text(slide)
        if notes:
            s.notes_slide.notes_text_frame.text = notes

    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def _cell(cell, value: str, size: int, color: str, *, bold: bool = False) -> None:
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    tf = cell.text_frame
    tf.word_wrap = True
    cell.margin_left = cell.margin_right = Pt(10)
    cell.margin_top = cell.margin_bottom = Pt(6)
    p = tf.paragraphs[0]
    run = p.add_run()
    run.text = value
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = "Calibri"
    run.font.color.rgb = RGBColor.from_string(color.lstrip("#").upper())


def _alpha(shape, percent: int) -> None:
    """Set a solid fill's opacity; python-pptx has no API for it."""
    from pptx.oxml.ns import qn

    fill = shape.fill._xPr.find(qn("a:solidFill"))
    if fill is None or not len(fill):
        return
    colour = fill[0]
    for old in colour.findall(qn("a:alpha")):
        colour.remove(old)
    alpha = colour.makeelement(qn("a:alpha"), {"val": str(percent * 1000)})
    colour.append(alpha)
