"""Slide decks built from layouts: real type, the company's own colours, a PDF and an editable PPTX.

WHAT THIS REPLACES. A deck was a set of pictures. Each slide was asked of an image model
with its copy pasted into the prompt - and an image model draws text, it does not set it,
so headlines came back misspelt and the slide could never be edited. When the model was
unavailable (always, in production: the host has no browser and no image budget), every
slide fell back to a social-post "announcement" template: the headline and all the bullets
crammed into the top right of a navy canvas, the left half empty, ten slides identical.
The navy and coral were hard-coded, so every customer's deck wore the same colours - not
even this company's own, which its site paints cream, ink and orange.

WHAT IT DOES INSTEAD. A deck is a list of slides, each with a layout chosen for what that
slide says - a title, a section break, points, two sides, numbers, steps in time, a quote,
a close. One layout engine turns each into shapes and text boxes, with every block of text
sized to fit its box. The same plan is drawn twice: to PNG (previews, and a PDF anyone can
open) and to PPTX, where every word is real text the founder can edit. Colours and the
typeface come from the identity read off the company's own site at signup.

Pure Python (Pillow + python-pptx): it runs on the production host, which has no browser.
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass

from PIL import Image, ImageDraw

from app.core.logger import get_logger
from app.services.content.brand_canvas import load_font
from app.services.content.colour import contrast_ratio, is_light, mix, readable_on

log = get_logger(__name__)

W, H = 1920, 1080
M = 120                      # outer margin
#: What each layout is for - shown to the planner, which picks one per slide.
LAYOUTS = {
    "title": "the opening slide: deck title and a one-line subtitle",
    "section": "a divider that opens a new part of the deck: a short title",
    "bullets": "a headline with 2-5 points",
    "two_column": "two sides compared or paired: left and right, each a heading with 2-4 points",
    "stats": "2-4 numbers taken from the evidence, each a value and what it measures - "
             "never an estimate",
    "timeline": "3-6 steps in order, each a short label and one line of detail",
    "quote": "one statement from the evidence worth a slide of its own, with who said or "
             "wrote it",
    "chart": "2-6 numbers taken from the evidence and measured in the same thing, compared "
             "as bars: each a label and its value as it should be shown - never an estimate",
    "picture": "a headline and 1-4 points beside ONE picture from the company's own site "
               "that shows what the slide is about",
    "gallery": "2-8 square or upright pictures of one kind from the company's own site, "
               "side by side - people, products, places - each with its name and one line",
    "closing": "the ask or next steps: a headline and up to 4 points",
}
#: Layouts that place the company's own pictures - offered only when its site has some.
PICTURE_LAYOUTS = ("picture", "gallery")


@dataclass
class Theme:
    ground: str
    ink: str
    muted: str
    accent: str
    accent2: str
    panel: str
    font: str


def theme_for(company_id: str) -> Theme:
    """The company's own palette and typeface, made legible; a neutral theme when unknown."""
    colors, font = [], "Inter"
    try:
        from app.agents.marketing.creative_designer import CreativeDesigner
        node = {"id": "deck", "role": "creative_designer", "name": "deck", "department_id": None,
                "system_prompt": "", "field": "slides"}
        ident = CreativeDesigner(company_id, node)._load_brand_identity() or {}
        colors = [c for c in ident.get("colors") or [] if isinstance(c, dict) and c.get("hex")]
        faces = [t.get("name") for t in ident.get("typography") or []
                 if isinstance(t, dict) and t.get("name")]
        font = faces[0] if faces else font
    except Exception as e:
        log.debug(f"deck theme: brand identity unavailable: {e}")
    return make_theme(colors, font)


def make_theme(colors: list[dict], font: str = "Inter") -> Theme:
    def first(use: str) -> str | None:
        return next((c["hex"] for c in colors if str(c.get("use") or "").lower() == use), None)

    ground = first("background") or "#ffffff"
    ink = first("text") or readable_on(ground)
    if contrast_ratio(ink, ground) < 7:
        ink = readable_on(ground)
    # An accent has to hold its own against the page: drop the ones too close to it or to
    # the ink, which a site's palette always contains.
    accents = [c["hex"] for c in colors if str(c.get("use") or "").lower() == "accent"
               and contrast_ratio(c["hex"], ground) >= 2.5 and contrast_ratio(c["hex"], ink) >= 1.6]
    accent = accents[0] if accents else ("#2563eb" if is_light(ground) else "#60a5fa")
    accent2 = next((a for a in accents[1:] if contrast_ratio(a, accent) >= 1.4), mix(accent, ink, 0.45))
    return Theme(ground=ground, ink=ink, muted=mix(ink, ground, 0.42), accent=accent,
                 accent2=accent2, panel=mix(ground, ink, 0.05 if is_light(ground) else 0.12),
                 font=font or "Inter")


# ── text measurement ──────────────────────────────────────────────────────────

_fonts: dict = {}


def _font(theme: Theme, size: int, weight: int):
    key = (theme.font, size, weight)
    if key not in _fonts:
        _fonts[key] = load_font(size, family=theme.font, weight=weight)
    return _fonts[key]


def _wrap(text: str, font, width: float) -> list[str]:
    lines, line = [], ""
    for word in str(text or "").split():
        trial = f"{line} {word}".strip()
        if font.getlength(trial) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines or [""]


_glyphs: dict = {}


def _has_glyph(font, ch: str) -> bool:
    """Whether the font draws `ch`, judged by Pillow alone (the host has no fontTools): a
    character the font lacks renders as the font's .notdef box, the same box a private-use
    codepoint gets."""
    key = (id(font), ch)
    if key not in _glyphs:
        missing = font.getmask("\U0010fffd")
        mask = font.getmask(ch)
        _glyphs[key] = not (mask.size == missing.size and bytes(mask) == bytes(missing))
    return _glyphs[key]


def _drawable(text: str, theme: Theme, weight: int) -> str:
    """The text with every character the typeface cannot draw swapped for one it can.

    Models write typographic variants - a non-breaking hyphen, a narrow no-break space, a
    zero-width mark - that a web font often has no glyph for, and each one was drawn as an
    empty box in the middle of a word ("AI▯driven"). Each becomes its plain form: a space
    for a space, a hyphen for a dash, nothing for an invisible mark, a straight quote for a
    curly one, the compatibility form for the rest. A character with no drawable form at
    all is left out rather than drawn as a box."""
    if text.isascii():
        return text
    font = _font(theme, 40, weight)
    out = []
    for ch in text:
        if ch.isascii() or _has_glyph(font, ch):
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat == "Zs":
            out.append(" ")
        elif cat == "Pd":
            out.append("-")
        elif cat in ("Pi", "Pf"):
            out.append("'" if "SINGLE" in unicodedata.name(ch, "") else '"')
        elif cat not in ("Cf", "Mn", "Cc"):
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch)
                               if c.isascii() or _has_glyph(font, c)))
    return re.sub(r"[ ]{2,}", " ", "".join(out)).strip()


def _script_family(text: str, theme: Theme) -> str | None:
    """The typeface to set this deck in when the company's own cannot draw its letters.

    A brand's web font covers the script its site is written in. Asked for the deck in
    another - Hindi, Arabic, Japanese - every letter is one it has no glyph for, `_drawable`
    drops each of them, and the slides come out as headings made of punctuation. The Noto
    family is named after the script it draws, so the family follows from the first letter
    the brand's font lacks; a script Noto Sans itself covers needs no name after it."""
    if text.isascii():
        return None
    font = _font(theme, 40, 600)
    for ch in text:
        if ch.isascii() or not unicodedata.category(ch).startswith("L") or _has_glyph(font, ch):
            continue
        script = unicodedata.name(ch, "").split(" ")[0]
        if script in ("CJK", "IDEOGRAPHIC"):
            return "Noto Sans SC"
        if script in ("HIRAGANA", "KATAKANA"):
            return "Noto Sans JP"
        if script == "HANGUL":
            return "Noto Sans KR"
        if script in ("", "LATIN", "CYRILLIC", "GREEK"):
            return "Noto Sans"
        return f"Noto Sans {script.title()}"
    return None


_BULLET_INDENT = 46


def _height(paras: list[str], theme: Theme, size: int, weight: int, width: float,
            bullets: bool, spacing: float) -> float:
    font = _font(theme, size, weight)
    inner = width - (_BULLET_INDENT if bullets else 0)
    line_h = size * spacing
    gap = size * (0.55 if bullets else 0.25)
    return sum(len(_wrap(p, font, inner)) * line_h for p in paras) + gap * max(0, len(paras) - 1)


def fit(paras: list[str], theme: Theme, box: tuple, start: int, minimum: int, weight: int,
        *, bullets: bool = False, spacing: float = 1.22) -> int:
    """The largest size, from `start` down to `minimum`, at which the text fits its box."""
    _, _, w, h = box
    size = start
    while size > minimum and _height(paras, theme, size, weight, w, bullets, spacing) > h:
        size -= 2
    return size


def text(box, paras, theme: Theme, *, start: int, minimum: int, weight: int, fill: str,
         align: str = "left", bullets: bool = False, bullet_fill: str | None = None,
         spacing: float = 1.22, valign: str = "top") -> dict:
    paras = [_drawable(str(p).strip(), theme, weight) for p in paras if str(p or "").strip()]
    size = fit(paras, theme, box, start, minimum, weight, bullets=bullets, spacing=spacing)
    return {"kind": "text", "box": box, "paras": paras, "size": size, "weight": weight,
            "fill": fill, "align": align, "bullets": bullets, "bullet_fill": bullet_fill,
            "spacing": spacing, "valign": valign}


def rect(box, fill, radius=0) -> dict:
    return {"kind": "rect", "box": box, "fill": fill, "radius": radius}


def ellipse(box, fill) -> dict:
    return {"kind": "ellipse", "box": box, "fill": fill}


def picture(box, image, *, shape: str = "rounded", fit_to: str = "contain") -> dict:
    """A picture placed in `box`, already scaled, cropped and masked into PNG bytes.

    Done once here so both drawings place the identical picture: the PNG slide pastes
    these bytes and the PPTX embeds them, where the founder can move or swap it.
    `contain` keeps the whole picture and shrinks the box to it, centred; `cover` fills the
    box and crops the overflow. `shape` is rounded, circle or plain (a mark is left as is).
    """
    x, y, w, h = (int(v) for v in box)
    src = image.convert("RGBA")
    sw, sh = src.size
    if fit_to == "cover":
        scale = max(w / sw, h / sh)
        scaled = src.resize((max(1, round(sw * scale)), max(1, round(sh * scale))), Image.LANCZOS)
        left, top = (scaled.width - w) // 2, (scaled.height - h) // 2
        placed = scaled.crop((left, top, left + w, top + h))
    else:
        scale = min(w / sw, h / sh)
        placed = src.resize((max(1, round(sw * scale)), max(1, round(sh * scale))), Image.LANCZOS)
        x, y = x + (w - placed.width) // 2, y + (h - placed.height) // 2
        w, h = placed.size
    if shape != "plain":
        # Drawn at four times the size and scaled down: Pillow's shapes have hard edges.
        big = Image.new("L", (w * 4, h * 4), 0)
        d = ImageDraw.Draw(big)
        if shape == "circle":
            d.ellipse((0, 0, w * 4 - 1, h * 4 - 1), fill=255)
        else:
            d.rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius=min(w, h) * 4 // 14, fill=255)
        mask = big.resize((w, h), Image.LANCZOS)
        alpha = placed.getchannel("A")
        placed.putalpha(Image.composite(alpha, Image.new("L", (w, h), 0), mask))
    buf = io.BytesIO()
    placed.save(buf, format="PNG")
    return {"kind": "image", "box": (x, y, w, h), "png": buf.getvalue()}


def _number(value) -> float | None:
    """The number in a chart value as written ("1,240", "38%", "7 emails"), or None."""
    found = re.search(r"-?\d+(?:\.\d+)?", str(value if value is not None else "").replace(",", ""))
    return float(found.group(0)) if found else None


# ── the plan ──────────────────────────────────────────────────────────────────

def _lines(raw) -> list[str]:
    """A list of points, whether the planner sent a list or one string of lines."""
    if isinstance(raw, str):
        raw = raw.splitlines()
    if not isinstance(raw, list):
        return []
    return [str(x).strip().lstrip("-•*· ").strip() for x in raw if str(x or "").strip()]


def clean(slide: dict) -> dict:
    """A planned slide in the shape the layouts read: a known layout name, lists that are
    lists, text that is text. Anything the planner sent that no layout reads is dropped."""
    if not isinstance(slide, dict):
        return {"layout": "bullets", "headline": str(slide or "")}
    layout = str(slide.get("layout") or "").strip().lower().replace("-", "_").replace(" ", "_")
    out = {"layout": layout,
           "points": _lines(slide.get("points") or slide.get("bullets") or [])}
    for key in ("headline", "kicker", "subtitle", "quote", "attribution", "notes"):
        if str(slide.get(key) or "").strip():
            out[key] = str(slide[key]).strip()
    for side in ("left", "right"):
        sd = slide.get(side)
        if isinstance(sd, dict):
            out[side] = {"heading": str(sd.get("heading") or "").strip(),
                         "points": _lines(sd.get("points") or sd.get("bullets") or [])}
    out["stats"] = [{"value": str(x.get("value")).strip(), "label": str(x.get("label") or "").strip()}
                    for x in slide.get("stats") or []
                    if isinstance(x, dict) and str(x.get("value") or "").strip()]
    out["steps"] = [{"label": str(x.get("label")).strip(), "detail": str(x.get("detail") or "").strip()}
                    if isinstance(x, dict) else {"label": str(x).strip(), "detail": ""}
                    for x in slide.get("steps") or []
                    if (x.get("label") if isinstance(x, dict) else str(x or "").strip())]
    if str(slide.get("picture") or "").strip():
        out["picture"] = str(slide["picture"]).strip().lower()
    out["items"] = [{"picture": str(x.get("picture") or "").strip().lower(),
                     "name": str(x.get("name")).strip(), "detail": str(x.get("detail") or "").strip()}
                    for x in slide.get("items") or []
                    if isinstance(x, dict) and str(x.get("name") or "").strip()]
    out["bars"] = [{"label": str(x.get("label")).strip(), "value": str(x.get("value")).strip()}
                   for x in slide.get("bars") or []
                   if isinstance(x, dict) and str(x.get("label") or "").strip()
                   and _number(x.get("value")) is not None]
    return out


def _sits_in_gallery(picture_id, pictures) -> bool:
    """A gallery sets each picture in a circle, which a face or a product fills and a wide
    banner does not: one was once cropped to a disc and captioned beside the team as if it
    were a colleague. Known ids with no image to measure (a bare list of ids) pass."""
    if picture_id not in pictures:
        return False
    size = getattr(pictures[picture_id] if isinstance(pictures, dict) else None, "size", None)
    return not size or 0.7 <= size[0] / max(1, size[1]) <= 1.45


def problems(slide: dict, pictures=()) -> list[str]:
    """What a cleaned slide lacks for the layout it chose. Empty when it can be drawn.

    A layout drawn without its content is a slide with an empty card or a lone dash on it,
    so the planner is told what is missing and asked again rather than the gap printed.
    `pictures` are the ids of the company's own pictures that exist to be placed: a slide
    asking for any other picture is asking for one nobody has."""
    kind = slide.get("layout")
    if kind not in LAYOUTS:
        return [f"layout '{kind}' is not one of {', '.join(LAYOUTS)}"]
    found = []
    if not slide.get("headline") and kind != "quote":      # a quote can stand alone
        found.append("no headline")
    if kind == "bullets" and len(slide.get("points") or []) < 2:
        found.append("a bullets slide needs at least 2 points")
    elif kind == "two_column":
        for side in ("left", "right"):
            sd = slide.get(side) or {}
            if not (sd.get("heading") and sd.get("points")):
                found.append(f"the {side} column needs a heading and at least one point")
    elif kind == "stats":
        if len([x for x in slide.get("stats") or [] if x.get("label")]) < 2:
            found.append("a stats slide needs at least 2 numbers, each with what it measures")
    elif kind == "timeline" and len(slide.get("steps") or []) < 3:
        found.append("a timeline needs at least 3 steps")
    elif kind == "quote" and not slide.get("quote"):
        found.append("a quote slide needs the quote")
    elif kind == "chart" and len(slide.get("bars") or []) < 2:
        found.append("a chart needs at least 2 bars, each a label and a number")
    elif kind == "picture":
        if slide.get("picture") not in pictures:
            found.append(f"picture '{slide.get('picture') or ''}' is not one of the listed "
                         "picture ids")
        if not slide.get("points"):
            found.append("a picture slide needs at least 1 point beside the picture")
    elif kind == "gallery":
        items = slide.get("items") or []
        placed = [x for x in items if _sits_in_gallery(x.get("picture"), pictures)]
        if len(placed) < 2:
            found.append("a gallery needs at least 2 items, each with a listed picture id "
                         "and a name")
        elif len(placed) < len(items):
            wide = [x["picture"] for x in items if x.get("picture") in pictures
                    and not _sits_in_gallery(x["picture"], pictures)]
            found.append("every gallery item needs a listed picture id"
                         + (f"; {', '.join(wide)} is a wide banner, which cannot sit in a "
                            "gallery of faces or products" if wide else ""))
    return found


def settle(slide: dict, pictures=()) -> dict | None:
    """The slide as it can honestly be drawn when a re-plan did not fix it: its words as
    points on a bullets slide, or None when it has nothing to say."""
    if not problems(slide, pictures):
        return slide
    if slide.get("layout") == "gallery" and slide.get("headline"):
        # The items that can be placed are the gallery; one bad id does not cost the rest.
        placed = [x for x in slide.get("items") or [] if _sits_in_gallery(x.get("picture"), pictures)]
        if len(placed) >= 2:
            return {**slide, "items": placed}
    points = list(slide.get("points") or [])
    for side in ("left", "right"):
        sd = slide.get(side) or {}
        points += [f"{sd['heading']}: {p}" if sd.get("heading") else p
                   for p in sd.get("points") or []]
    points += [f"{x['value']} {x['label']}".strip() for x in slide.get("stats") or []]
    points += [f"{x['label']}: {x['detail']}" if x.get("detail") else x["label"]
               for x in slide.get("steps") or []]
    if slide.get("quote"):
        points.append(slide["quote"])
    points += [f"{x['name']}: {x['detail']}" if x.get("detail") else x["name"]
               for x in slide.get("items") or []]
    points += [f"{x['label']}: {x['value']}" for x in slide.get("bars") or []]
    headline = slide.get("headline") or (points.pop(0) if points else "")
    if not headline:
        return None
    if slide.get("layout") in ("title", "section", "closing"):
        return {**slide, "headline": headline}
    if not points:
        return {**slide, "layout": "section", "headline": headline}
    return {**slide, "layout": "bullets", "headline": headline, "points": points[:5]}


# ── layouts ───────────────────────────────────────────────────────────────────

def _items(slide: dict, key: str = "points", limit: int = 5) -> list[str]:
    raw = slide.get(key) or slide.get("bullets") or []
    return [str(x).strip() for x in raw if str(x or "").strip()][:limit]


def _header(slide: dict, t: Theme) -> list[dict]:
    return [rect((M, 112, 72, 10), t.accent),
            text((M, 140, W - 2 * M, 170), [slide.get("headline") or ""], t,
                 start=72, minimum=44, weight=800, fill=t.ink, spacing=1.12)]


def _footer(t: Theme, deck_title: str, n: int, total: int, logo=None) -> list[dict]:
    ops, x = [], M
    if logo is not None:
        mark = picture((M, H - 100, 120, 44), logo, shape="plain")
        mark["box"] = (M, mark["box"][1], mark["box"][2], mark["box"][3])     # flush left
        ops.append(mark)
        x = M + mark["box"][2] + 18
    return ops + [text((x, H - 92, 1100, 40), [deck_title], t, start=24, minimum=18, weight=600,
                       fill=t.muted),
                  text((W - M - 300, H - 92, 300, 40), [f"{n} / {total}"], t, start=24,
                       minimum=18, weight=600, fill=t.muted, align="right")]


def layout_ops(slide: dict, t: Theme, *, n: int, total: int, deck_title: str,
               pictures: dict | None = None, logo=None) -> list[dict]:
    """One slide as shapes, text and pictures. `pictures` maps a picture id to its image;
    `logo` is the company's own mark, set on the title slide and in every footer."""
    pictures = pictures or {}
    kind = slide.get("layout") if slide.get("layout") in LAYOUTS else "bullets"
    ops = [rect((0, 0, W, H), t.ground)]
    headline = slide.get("headline") or ""

    if kind == "title":
        ops += [rect((0, 0, 28, H), t.accent),
                rect((W - 520, 0, 520, H), t.panel),
                ellipse((W - 430, 300, 340, 340), t.accent2),
                ellipse((W - 330, 520, 240, 240), t.accent),
                text((M, 250, 1220, 120), [slide.get("kicker") or ""], t, start=30, minimum=22,
                     weight=700, fill=t.accent),
                text((M, 330, 1220, 420), [headline], t, start=128, minimum=60, weight=800,
                     fill=t.ink, spacing=1.06),
                text((M, 780, 1180, 170), [slide.get("subtitle") or ""], t, start=42,
                     minimum=26, weight=600, fill=t.muted)]
        if logo is not None:
            mark = picture((M, 110, 320, 96), logo, shape="plain")
            mark["box"] = (M, mark["box"][1], mark["box"][2], mark["box"][3])
            ops.append(mark)
        return ops

    if kind == "section":
        on = readable_on(t.ink)
        ops = [rect((0, 0, W, H), t.ink), rect((M, 430, 120, 12), t.accent),
               text((M, 300, 600, 120), [slide.get("kicker") or f"{n:02d}"], t, start=96,
                    minimum=48, weight=800, fill=t.accent),
               text((M, 470, W - 2 * M, 330), [headline], t, start=110, minimum=56,
                    weight=800, fill=on, spacing=1.08)]
        return ops

    if kind == "closing":
        on = readable_on(t.accent)
        ops = [rect((0, 0, W, H), t.accent),
               text((M, 220, W - 2 * M, 300), [headline], t, start=104, minimum=52, weight=800,
                    fill=on, spacing=1.08),
               text((M, 560, W - 2 * M, 380), _items(slide, limit=4), t, start=42, minimum=26,
                    weight=600, fill=on, bullets=True, bullet_fill=on)]
        # No mark here: this slide is the accent colour, and a mark drawn on it loses
        # whatever part of it is that colour.
        return ops + _footer(Theme(**{**t.__dict__, "muted": mix(on, t.accent, 0.3)}),
                             deck_title, n, total)

    ops += _header(slide, t)
    body_top, body_h = 350, H - 350 - 140

    if kind == "two_column":
        gap, col_w = 60, (W - 2 * M - 60) // 2
        for i, side in enumerate((slide.get("left") or {}, slide.get("right") or {})):
            x = M + i * (col_w + gap)
            color = t.accent if i == 0 else t.accent2
            ops += [rect((x, body_top, col_w, body_h), t.panel, radius=28),
                    rect((x, body_top, col_w, 14), color, radius=7),
                    text((x + 50, body_top + 60, col_w - 100, 90), [side.get("heading") or ""], t,
                         start=46, minimum=30, weight=800, fill=color),
                    text((x + 50, body_top + 170, col_w - 100, body_h - 210),
                         _items(side, limit=4), t, start=36, minimum=24, weight=600, fill=t.ink,
                         bullets=True, bullet_fill=color)]
    elif kind == "stats":
        stats = [s for s in slide.get("stats") or [] if isinstance(s, dict) and s.get("value")][:4] \
            or [{"value": "-", "label": headline}]
        gap = 48
        card_w = (W - 2 * M - gap * (len(stats) - 1)) // len(stats)
        for i, stat in enumerate(stats):
            x = M + i * (card_w + gap)
            color = t.accent if i % 2 == 0 else t.accent2
            ops += [rect((x, body_top, card_w, body_h), t.panel, radius=28),
                    text((x + 44, body_top + 70, card_w - 88, 200), [str(stat.get("value"))], t,
                         start=150, minimum=60, weight=800, fill=color, spacing=1.0),
                    text((x + 44, body_top + 300, card_w - 88, body_h - 340),
                         [str(stat.get("label") or "")], t, start=38, minimum=24, weight=600,
                         fill=t.ink)]
    elif kind == "timeline":
        steps = [s for s in slide.get("steps") or [] if isinstance(s, dict) and s.get("label")][:6] \
            or [{"label": p, "detail": ""} for p in _items(slide, limit=6)]
        count = max(1, len(steps))
        col_w = (W - 2 * M) // count
        line_y = body_top + 90
        ops.append(rect((M, line_y - 4, W - 2 * M, 8), t.panel, radius=4))
        # Every label at one size, and every detail starting below the tallest label: a
        # label that wraps to two lines otherwise runs into its own detail text.
        label_w = col_w - 30
        labels = [text((0, 0, label_w, 130), [str(s.get("label"))], t, start=40, minimum=26,
                       weight=800, fill=t.ink, spacing=1.1) for s in steps]
        label_size = min(op["size"] for op in labels)
        label_h = max(_height(op["paras"], t, label_size, 800, label_w, False, 1.1)
                      for op in labels)
        detail_y = int(line_y + 70 + label_h + 18)
        for i, (step, label) in enumerate(zip(steps, labels)):
            cx = M + i * col_w + 40
            color = t.accent if i % 2 == 0 else t.accent2
            ops += [ellipse((cx - 26, line_y - 26, 52, 52), color),
                    {**label, "box": (cx - 26, line_y + 70, label_w, int(label_h) + 6),
                     "size": label_size},
                    text((cx - 26, detail_y, label_w, body_top + body_h - detail_y),
                         [str(step.get("detail") or "")], t, start=30, minimum=20, weight=600,
                         fill=t.muted)]
    elif kind == "quote":
        ops += [text((M, body_top - 40, 240, 240), ["“"], t, start=260, minimum=160,
                     weight=800, fill=t.accent, spacing=1.0),
                text((M + 40, body_top + 120, W - 2 * M - 80, 360), [slide.get("quote") or headline],
                     t, start=64, minimum=34, weight=600, fill=t.ink, spacing=1.25),
                text((M + 40, body_top + 500, W - 2 * M - 80, 60),
                     [f"— {slide['attribution']}" if slide.get("attribution") else ""], t,
                     start=32, minimum=22, weight=700, fill=t.muted)]
    elif kind == "chart":
        bars = [(b, max(0.0, _number(b.get("value")) or 0.0)) for b in slide.get("bars") or []][:6]
        top = max((v for _, v in bars), default=0) or 1.0
        row_h = min(120, body_h // max(1, len(bars)))
        label_w, bar_x = 520, M + 560
        bar_w = W - M - 280 - bar_x                      # the value sits past the track
        labels = [text((0, 0, label_w, row_h), [b["label"]], t, start=36, minimum=22,
                       weight=600, fill=t.ink, spacing=1.12) for b, _ in bars]
        label_size = min((op["size"] for op in labels), default=36)
        for i, ((bar, value), label) in enumerate(zip(bars, labels)):
            y = body_top + i * row_h
            color = t.accent if i % 2 == 0 else t.accent2
            lh = _height(label["paras"], t, label_size, 600, label_w, False, 1.12)
            thick = int(row_h * 0.46)
            by = y + (row_h - thick) // 2
            ops += [{**label, "box": (M, int(y + (row_h - lh) / 2), label_w, int(lh) + 6),
                     "size": label_size},
                    rect((bar_x, by, bar_w, thick), t.panel, radius=thick // 2)]
            if value > 0:                 # a zero is an empty track, not a stub of a bar
                ops.append(rect((bar_x, by, max(thick, int(bar_w * value / top)), thick), color,
                                radius=thick // 2))
            ops.append(text((bar_x + bar_w + 28, int(y + (row_h - 46) / 2), 250, 60),
                            [bar["value"]], t, start=40, minimum=22, weight=800, fill=color,
                            spacing=1.0))
    elif kind == "picture" and slide.get("picture") in pictures:
        ops += [text((M, body_top, 860, body_h), _items(slide, limit=4), t, start=44,
                     minimum=26, weight=600, fill=t.ink, bullets=True, bullet_fill=t.accent,
                     spacing=1.28),
                picture((M + 940, body_top - 30, W - 2 * M - 940, body_h + 30),
                        pictures[slide["picture"]])]
    elif kind == "gallery":
        shown = [x for x in slide.get("items") or []
                 if _sits_in_gallery(x.get("picture"), pictures)][:8]
        col_w = (W - 2 * M) // max(1, len(shown))
        size = min(col_w - 40, 300)
        text_w = col_w - 24
        names = [text((0, 0, text_w, 90), [x["name"]], t, start=38, minimum=22, weight=800,
                      fill=t.ink, align="center", spacing=1.1) for x in shown]
        name_size = min((op["size"] for op in names), default=38)
        name_h = max((_height(op["paras"], t, name_size, 800, text_w, False, 1.1)
                      for op in names), default=0)
        name_y = body_top + size + 34
        detail_y = int(name_y + name_h + 12)
        for i, (item, name) in enumerate(zip(shown, names)):
            x = M + i * col_w
            ops += [picture((x + (col_w - size) // 2, body_top, size, size),
                            pictures[item["picture"]], shape="circle", fit_to="cover"),
                    {**name, "box": (x + 12, name_y, text_w, int(name_h) + 6), "size": name_size},
                    text((x + 12, detail_y, text_w, body_top + body_h - detail_y),
                         [item.get("detail") or ""], t, start=28, minimum=18, weight=600,
                         fill=t.muted, align="center")]
    else:                                                   # bullets
        ops.append(text((M, body_top, W - 2 * M - 160, body_h), _items(slide), t, start=46,
                        minimum=26, weight=600, fill=t.ink, bullets=True,
                        bullet_fill=t.accent, spacing=1.28))
    return ops + _footer(t, deck_title, n, total, logo)


# ── drawing: PNG ──────────────────────────────────────────────────────────────

def render_png(ops: list[dict], theme: Theme) -> bytes:
    img = Image.new("RGB", (W, H), theme.ground)
    d = ImageDraw.Draw(img)
    for op in ops:
        x, y, w, h = op["box"]
        if op["kind"] == "rect":
            if op.get("radius"):
                d.rounded_rectangle((x, y, x + w, y + h), radius=op["radius"], fill=op["fill"])
            else:
                d.rectangle((x, y, x + w, y + h), fill=op["fill"])
        elif op["kind"] == "ellipse":
            d.ellipse((x, y, x + w, y + h), fill=op["fill"])
        elif op["kind"] == "text" and op["paras"]:
            _draw_text(d, op, theme)
        elif op["kind"] == "image":
            with Image.open(io.BytesIO(op["png"])) as pic:
                pic = pic.convert("RGBA")
                img.paste(pic, (x, y), pic)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _draw_text(d: ImageDraw.ImageDraw, op: dict, theme: Theme) -> None:
    x, y, w, h = op["box"]
    size, weight = op["size"], op["weight"]
    font = _font(theme, size, weight)
    indent = _BULLET_INDENT if op["bullets"] else 0
    line_h = size * op["spacing"]
    gap = size * (0.55 if op["bullets"] else 0.25)
    cy = y
    for i, para in enumerate(op["paras"]):
        lines = _wrap(para, font, w - indent)
        if op["bullets"]:
            dot = max(10, int(size * 0.28))
            top = cy + (line_h - dot) / 2 + size * 0.05
            d.rounded_rectangle((x, top, x + dot, top + dot), radius=dot // 4,
                                fill=op.get("bullet_fill") or op["fill"])
        for line in lines:
            lw = font.getlength(line)
            lx = x + indent if op["align"] == "left" else (
                x + w - lw if op["align"] == "right" else x + (w - lw) / 2)
            d.text((lx, cy), line, font=font, fill=op["fill"])
            cy += line_h
        if i < len(op["paras"]) - 1:
            cy += gap


# ── drawing: PPTX ─────────────────────────────────────────────────────────────

def render_pptx(slides_ops: list[list[dict]], theme: Theme, notes: list[str] | None = None) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Pt

    emu = 12192000 / W                    # 13.333 in wide at 914400 EMU per inch

    def E(v):
        return Emu(int(v * emu))

    def rgb(hex_value):
        h = hex_value.lstrip("#")
        return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    blank = prs.slide_layouts[6]
    for idx, ops in enumerate(slides_ops):
        s = prs.slides.add_slide(blank)
        for op in ops:
            x, y, w, h = op["box"]
            if op["kind"] in ("rect", "ellipse"):
                shape_type = (MSO_SHAPE.OVAL if op["kind"] == "ellipse" else
                              MSO_SHAPE.ROUNDED_RECTANGLE if op.get("radius") else MSO_SHAPE.RECTANGLE)
                shp = s.shapes.add_shape(shape_type, E(x), E(y), E(w), E(h))
                shp.fill.solid()
                shp.fill.fore_color.rgb = rgb(op["fill"])
                shp.line.fill.background()
                shp.shadow.inherit = False
                if op.get("radius") and shape_type == MSO_SHAPE.ROUNDED_RECTANGLE:
                    shp.adjustments[0] = min(0.5, op["radius"] / max(1, min(w, h)))
            elif op["kind"] == "image":
                s.shapes.add_picture(io.BytesIO(op["png"]), E(x), E(y), E(w), E(h))
            elif op["kind"] == "text" and op["paras"]:
                box = s.shapes.add_textbox(E(x), E(y), E(w), E(h))
                tf = box.text_frame
                tf.word_wrap = True
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                tf.vertical_anchor = MSO_ANCHOR.TOP
                for i, para in enumerate(op["paras"]):
                    p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    p.alignment = {"right": PP_ALIGN.RIGHT, "center": PP_ALIGN.CENTER}.get(
                        op["align"], PP_ALIGN.LEFT)
                    p.line_spacing = op["spacing"] * 0.9
                    if op["bullets"]:
                        p.space_before = Pt(op["size"] * 0.5 * 0.5) if i else Pt(0)
                        mark = p.add_run()
                        mark.text = "■  "
                        mark.font.size = Pt(op["size"] * 0.5 * 0.6)
                        mark.font.color.rgb = rgb(op.get("bullet_fill") or op["fill"])
                    run = p.add_run()
                    run.text = para
                    run.font.name = theme.font
                    run.font.size = Pt(op["size"] * 0.5)        # 1080 px tall = 540 pt
                    run.font.bold = op["weight"] >= 700
                    run.font.color.rgb = rgb(op["fill"])
        if notes and idx < len(notes) and notes[idx]:
            s.notes_slide.notes_text_frame.text = notes[idx]
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ── the deck ──────────────────────────────────────────────────────────────────

def slide_caption(slide: dict) -> str:
    """The slide's words as plain text - for the captions file and the chat preview."""
    parts = [slide.get("headline") or "", slide.get("subtitle") or "", slide.get("quote") or ""]
    parts += _items(slide, limit=6)
    for side in ("left", "right"):
        sd = slide.get(side) or {}
        if sd:
            parts.append(f"{sd.get('heading') or ''}: " + "; ".join(_items(sd, limit=4)))
    parts += [f"{s.get('value')} - {s.get('label')}" for s in slide.get("stats") or []
              if isinstance(s, dict)]
    parts += [f"{s.get('label')}: {s.get('detail') or ''}" for s in slide.get("steps") or []
              if isinstance(s, dict)]
    parts += [f"{x.get('name')}: {x.get('detail') or ''}".rstrip(": ")
              for x in slide.get("items") or [] if isinstance(x, dict)]
    parts += [f"{b.get('label')}: {b.get('value')}" for b in slide.get("bars") or []
              if isinstance(b, dict)]
    return "\n".join(p for p in parts if str(p).strip())


def build_deck(company_id: str, slides: list[dict], *, title: str,
               theme: Theme | None = None, pictures: dict | None = None, logo=None) -> dict:
    """Every slide as PNG bytes, plus the whole deck as PPTX bytes.

    `pictures` (id -> image) and `logo` are the company's own, read off its site by
    deck_pictures; without them the deck is set in type alone."""
    theme = theme or theme_for(company_id)
    words = title + " " + " ".join(slide_caption(s) for s in slides)
    family = _script_family(words, theme)
    if family and family != theme.font:
        other = Theme(**{**theme.__dict__, "font": family})
        # Only when it really is better: offline, the family cannot be fetched and the
        # host's fallback font draws no more of the script than the brand's did.
        if _script_family(words, other) is None:
            log.info(f"deck set in {family}: {theme.font} cannot draw this deck's script")
            theme = other
    total = len(slides)
    all_ops = [layout_ops(s, theme, n=i, total=total, deck_title=title,
                          pictures=pictures, logo=logo)
               for i, s in enumerate(slides, start=1)]
    return {"theme": theme, "pngs": [render_png(ops, theme) for ops in all_ops],
            "pptx": render_pptx(all_ops, theme, [str(s.get("notes") or "") for s in slides]),
            "captions": [slide_caption(s) for s in slides]}
