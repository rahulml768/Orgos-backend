"""Art directions, not layouts.

The difference is the whole point of this file. Five "layouts" shipped before this and the
feedback was that they all felt the same - which was correct, and not because the geometry
repeated. The geometry was different every time. What repeated was everything that decides
how a thing FEELS: the same near-black violet ground, the same white headline with one word
in accent, the logo made the hero of every frame, and nothing on the canvas that was not a
letter. Move the boxes around and you still get five versions of one poster.

So a direction here owns its whole visual world - ground, type scale, where the eye lands
first, how loud the mark is allowed to be, and the one decorative element it is permitted.
`editorial` is nearly white and sets its headline in black; `spotlight` gives a single
number two thirds of the frame and shrinks the logo to a footnote; `product` puts a real
screenshot in a device and lets the copy get out of its way.

One decorative element each, never three. A rule under a word, a row of nodes, a soft orb -
the moment two of them are in play the composition starts arguing with the headline, and
that argument is what "AI template" actually looks like.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)


def _px(img) -> list:
    """Pixel values. Pillow 14 drops getdata; older versions have no get_flattened_data."""
    fn = getattr(img, "get_flattened_data", None) or img.getdata
    return list(fn())

DIRECTIONS = ("editorial", "spotlight", "product", "quote", "grid", "photo")

#: The only two directions with somewhere to PUT a picture - `photo` bleeds it to
#: the edges, `product` clips it into a device. The other four are type on a
#: designed ground and drop `screenshot_path` on the floor, so fetching one for
#: them costs a browser launch, or an image model's fee, for a file nothing reads.
DIRECTIONS_WITH_PICTURE = ("photo", "product")

_FONT_LINK = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
    '<link href="https://fonts.googleapis.com/css2?'
    'family=Inter:wght@400;500;600;700;800;900&display=swap" rel="stylesheet">'
)


def _data_uri(path: str | None) -> str:
    """A file the page can show without a web server. Empty string when there is none."""
    if not path:
        return ""
    try:
        raw = Path(path).read_bytes()
        kind = "png" if Path(path).suffix.lower() == ".png" else "jpeg"
        return f"data:image/{kind};base64,{base64.b64encode(raw).decode()}"
    except Exception as e:
        log.debug(f"asset not embeddable ({path}): {e}")
        return ""


@dataclass(frozen=True)
class PhotoTreatment:
    """What `image_is_light` actually has to answer before type can leave the bottom edge.

    `is_light` is the original question (the lower band, for the veil). `focal_point` is
    where the picture is doing something, and `text_safe` is the quiet rectangle opposite
    it. Asymmetric photo layouts are only safe once both of those exist.
    """
    is_light: bool
    focal_x: float
    focal_y: float
    text_safe: tuple[float, float, float, float]  # x, y, w, h in 0-1
    text_anchor: str
    mean_luma: float = 0.0

    def __bool__(self) -> bool:
        return self.is_light

    @property
    def focal_point(self) -> tuple[float, float]:
        return (self.focal_x, self.focal_y)


_EMPTY_TREATMENT = PhotoTreatment(
    is_light=False, focal_x=0.5, focal_y=0.45,
    text_safe=(0.05, 0.58, 0.90, 0.36), text_anchor="bottom-left",
)


def analyze_photo(path: str | None, *, band: float = 0.45) -> PhotoTreatment:
    """Measure luminance, focal point, and a text-safe rectangle from the pixels."""
    if not path:
        return _EMPTY_TREATMENT
    try:
        from PIL import Image, ImageFilter, ImageStat
        img = Image.open(path).convert("L")
    except Exception as e:
        log.debug(f"luminance read failed for {path}: {e}")
        return _EMPTY_TREATMENT

    w, h = img.size
    if w < 8 or h < 8:
        return _EMPTY_TREATMENT

    # Original contract: only the bottom band decides the veil, because that is
    # where type used to sit. Keep measuring it even when type moves.
    strip = img.crop((0, int(h * (1 - band)), w, h)).resize((60, 24))
    band_px = _px(strip)
    band_mean = sum(band_px) / max(len(band_px), 1)
    is_light = band_mean > 118

    small = img.resize((60, 36))
    # High-pass-ish: detail = local variance. A face, a UI, a product - those are
    # the cells with edges. A sky, a wall, a gradient - those are safe for type.
    edges = small.filter(ImageFilter.FIND_EDGES)
    cols, rows = 6, 4
    cw, ch = 60 // cols, 36 // rows
    cells: list[tuple[float, float, float, float, float]] = []  # cx, cy, std, mean, edge
    pixels = _px(small)
    edge_px = _px(edges)

    def cell_stats(c: int, r: int) -> tuple[float, float, float]:
        xs, ys = c * cw, r * ch
        vals, eds = [], []
        for y in range(ys, ys + ch):
            for x in range(xs, xs + cw):
                i = y * 60 + x
                vals.append(pixels[i])
                eds.append(edge_px[i])
        n = max(len(vals), 1)
        mean = sum(vals) / n
        var = sum((v - mean) ** 2 for v in vals) / n
        return mean, var ** 0.5, sum(eds) / n

    best_i, best_score = 0, -1.0
    for r in range(rows):
        for c in range(cols):
            mean, std, edge = cell_stats(c, r)
            cx = (c + 0.5) / cols
            cy = (r + 0.5) / rows
            cells.append((cx, cy, std, mean, edge))
            score = std + edge * 0.4
            if score > best_score:
                best_score, best_i = score, len(cells) - 1
    fx, fy = cells[best_i][0], cells[best_i][1]

    # Text-safe: low detail, far from the focal cell, and either dark enough for
    # white type or light enough for dark type.
    best_safe, best_safe_score = cells[0], -1e9
    for cx, cy, std, mean, edge in cells:
        dist = ((cx - fx) ** 2 + (cy - fy) ** 2) ** 0.5
        contrast = 1.0 if (mean < 90 or mean > 165) else 0.35
        quiet = max(0.0, 40.0 - std) + max(0.0, 30.0 - edge)
        score = quiet * 1.4 + dist * 80 + contrast * 20
        if score > best_safe_score:
            best_safe_score, best_safe = score, (cx, cy, std, mean, edge)
    sx, sy = best_safe[0], best_safe[1]
    # Grow a box around the quiet cell, clamped inside the frame.
    box_w, box_h = 0.42, 0.38
    x0 = min(max(sx - box_w / 2, 0.04), 1.0 - box_w - 0.04)
    y0 = min(max(sy - box_h / 2, 0.08), 1.0 - box_h - 0.04)
    if sx >= 0.55 and sy >= 0.5:
        anchor = "bottom-right"
    elif sx >= 0.55:
        anchor = "right"
    elif sy >= 0.55:
        anchor = "bottom-left"
    else:
        anchor = "left"
    mean_luma = ImageStat.Stat(small).mean[0]
    return PhotoTreatment(
        is_light=is_light,
        focal_x=fx, focal_y=fy,
        text_safe=(x0, y0, box_w, box_h),
        text_anchor=anchor,
        mean_luma=mean_luma,
    )


def image_is_light(path: str | None, *, band: float = 0.45) -> PhotoTreatment:
    """Is the lower part of this picture light enough to swallow white type?

    Upgraded: still truthy/falsey for the original veil question, and now also
    carries focal-point + text-safe region so photo type can sit off-center.

    Not a detail. The photo direction assumed a dark photograph and laid white type over a
    fixed dark veil; handed a screenshot of a cream website it produced a headline that
    could not be read at all. Any site can be captured, so the veil cannot be decided in
    advance - it has to be decided from the pixels that are actually there.
    """
    return analyze_photo(path, band=band)


def _pal(palette: list[str] | None) -> tuple[str, str]:
    """Accent and its deeper partner, from the brand's own hexes."""
    hexes = [c for c in (palette or []) if isinstance(c, str) and c.startswith("#")]
    accent = hexes[0] if hexes else "#6f35b2"
    deep = hexes[1] if len(hexes) > 1 else accent
    return accent, deep


def _spotlight_params(params: dict | None) -> dict:
    p = params if isinstance(params, dict) else {}
    return {
        "figure_scale": str(p.get("figure_scale") or "auto").lower(),
        "figure_align": str(p.get("figure_align") or "left").lower(),
        "copy_place": str(p.get("copy_place") or "beside").lower(),
        "show_nodes": str(p.get("show_nodes") or "auto").lower(),
    }


def _photo_params(params: dict | None) -> dict:
    p = params if isinstance(params, dict) else {}
    return {
        "text_anchor": str(p.get("text_anchor") or "auto").lower(),
        "overlay": str(p.get("overlay") or "scrim").lower(),
        "crop": str(p.get("crop") or "cover").lower(),
    }


def _photo_veil(anchor: str, overlay: str, light: bool) -> str:
    """The veil faces the type, not a fixed bottom edge.

    A right-anchored headline under a bottom scrim is how the type ended up sitting on
    the brightest part of the photograph. Overlay and anchor have to agree.
    """
    if overlay == "none":
        return "transparent"
    heavy = bool(light)
    if overlay == "band":
        if anchor in ("right", "bottom-right"):
            return "linear-gradient(90deg,transparent 18%,#07060bEE 64%)"
        if anchor == "left":
            return "linear-gradient(270deg,transparent 18%,#07060bEE 64%)"
        return "linear-gradient(0deg,#07060bF2 0%,#07060bD8 52%,transparent 82%)"
    if anchor in ("right", "bottom-right"):
        return ("linear-gradient(90deg,transparent 16%,#07060bF0 100%)" if heavy else
                "linear-gradient(90deg,transparent 30%,#07060bC0 100%)")
    if anchor == "left":
        return ("linear-gradient(270deg,transparent 16%,#07060bF0 100%)" if heavy else
                "linear-gradient(270deg,transparent 30%,#07060bC0 100%)")
    return ("linear-gradient(0deg,#07060bFA 12%,#07060bE0 42%,#07060b70 72%,#07060b30 100%)"
            if heavy else
            "linear-gradient(0deg,#07060bF0 4%,#07060b90 34%,transparent 66%)")


def _photo_copy_css(anchor: str, treatment=None) -> str:
    """Where the type sits. `auto` uses the treatment's text-safe box when present."""
    if anchor == "auto":
        box = getattr(treatment, "text_safe", None) if treatment is not None else None
        if box and len(box) == 4:
            x, y, w, h = (float(v) for v in box)
            x, y = max(0.04, x), max(0.04, y)
            w, h = max(0.32, w), max(0.22, h)
            # THE MARK OWNS THE TOP-LEFT AND DOES NOT MOVE. It is placed absolutely at
            # top:52px/left:62px, so a text-safe box measured into that same corner set
            # the headline straight through the logo - two of twenty real captures did
            # exactly that, and the kicker came out buried under the first word. The box
            # is advisory; the mark is fixed, so the copy is what gives way.
            if x < 0.34:
                y = max(y, 0.22)
            return (f"left:{x * 100:.1f}%;top:{y * 100:.1f}%;width:{w * 100:.1f}%;"
                    f"min-height:{h * 100:.1f}%;right:auto;bottom:auto")
        anchor = (getattr(treatment, "text_anchor", None) or "bottom-left") if treatment else "bottom-left"
    if anchor == "bottom-right":
        return "left:auto;right:62px;bottom:56px;top:auto;width:48%"
    if anchor == "right":
        return "left:auto;right:62px;top:18%;bottom:56px;width:42%"
    if anchor == "left":
        return "left:62px;right:auto;top:18%;bottom:56px;width:42%"
    return "left:62px;right:62px;bottom:56px;top:auto"


def _photo_object_position(treatment=None) -> str:
    if treatment is None:
        return "50% 50%"
    fx = getattr(treatment, "focal_x", None)
    fy = getattr(treatment, "focal_y", None)
    if fx is None or fy is None:
        pt = getattr(treatment, "focal_point", None)
        if pt and len(pt) == 2:
            fx, fy = pt
    if fx is None or fy is None:
        return "50% 50%"
    return f"{float(fx) * 100:.1f}% {float(fy) * 100:.1f}%"


def build(
    direction: str,
    *,
    width: int = 1200,
    height: int = 628,
    palette: list[str] | None = None,
    logo_path: str | None = None,
    screenshot_path: str | None = None,
    kicker: str = "",
    headline: str = "",
    subline: str = "",
    footer: str = "",
    eyebrow: str = "",
    composition_params: dict | None = None,
    photo_treatment: object | None = None,
) -> str:
    """The full HTML for one creative. Everything is embedded; nothing is fetched later."""
    accent, deep = _pal(palette)
    logo = _data_uri(logo_path)
    shot = _data_uri(screenshot_path)
    head_lines = [ln.strip() for ln in (headline or "").split("\n") if ln.strip()]
    # A HEADLINE MUST NOT BREAK INSIDE A WORD. CSS breaks after a hyphen by default, so
    # "170,000 calls served on-chain" came back set as "...on-" / "chain" - the compound
    # split down the middle of the only word carrying the news. Only hyphens BETWEEN
    # word characters are made non-breaking; a dash used as punctuation still breaks.
    head_lines = [re.sub(r"(?<=\w)-(?=\w)", "\u2011", ln) for ln in head_lines]
    sub_lines = [ln.strip() for ln in (subline or "").split("\n") if ln.strip()]
    direction = direction if direction in DIRECTIONS else "editorial"

    base = f"""<!doctype html><html><head><meta charset="utf-8">{_FONT_LINK}<style>
      *{{margin:0;padding:0;box-sizing:border-box}}
      html,body{{width:{width}px;height:{height}px;overflow:hidden;
                 font-family:Inter,"Segoe UI","Helvetica Neue",system-ui,sans-serif;
                 -webkit-font-smoothing:antialiased}}
      /* `anywhere` let the renderer break mid-word to avoid overflow, which is how a
         brand name could arrive split in half. Type is now fitted to the frame before
         the screenshot is taken, so nothing needs that licence: break at spaces, and
         break inside a word only when one word is genuinely wider than the line. */
      h1,h1 div,p,blockquote,blockquote div,.said div,.card .t,.aside{{
        overflow-wrap:break-word;word-break:normal;hyphens:none}}
    </style></head><body>"""

    if direction == "editorial":
        # Near-white, black type, one hairline rule. The point is that it shares nothing
        # with the dark-violet world - a feed with both in it does not look templated.
        head = "".join(
            f'<div class="l{i}">{ln}</div>' for i, ln in enumerate(head_lines))
        subs = "".join(f"<p>{ln}</p>" for ln in sub_lines)
        return base + f"""<style>
          body{{background:#f6f5f2;color:#14131a;padding:64px 72px;
                display:flex;flex-direction:column;justify-content:space-between}}
          .top{{display:flex;align-items:center;gap:14px}}
          .top img{{height:26px;opacity:.9}}
          .top span{{font-size:13px;font-weight:600;letter-spacing:.16em;
                     text-transform:uppercase;color:#6c6a76}}
          .eyebrow{{font-size:13px;font-weight:700;letter-spacing:.18em;
                    text-transform:uppercase;color:{accent};margin-bottom:20px}}
          h1{{font-size:{min(78, max(44, int(760 / max(len(max(head_lines, key=len, default='')), 1) * 1.9)))}px;
              font-weight:800;line-height:1.04;letter-spacing:-.035em;max-width:15ch}}
          h1 .l1{{color:#57545f}}
          .rule{{width:96px;height:3px;background:{accent};margin:26px 0 18px}}
          p{{font-size:19px;line-height:1.5;color:#4c4a55;max-width:46ch}}
          .foot{{font-size:14px;font-weight:600;color:#8a8792;letter-spacing:.02em}}
        </style>
        <div class="top">{f'<img src="{logo}">' if logo else ''}
          {f'<span>{kicker}</span>' if kicker else ''}</div>
        <div>
          {f'<div class="eyebrow">{eyebrow}</div>' if eyebrow else ''}
          <h1>{head}</h1><div class="rule"></div>{subs}
        </div>
        <div class="foot">{footer}</div></body></html>"""

    if direction == "spotlight":
        # One figure owns the frame. The logo is deliberately a footnote - a number this
        # size does not need a mark above it to say who is talking.
        # THE HERO IS THE FIGURE, NOT THE WHOLE LINE. This read head_lines[0] as a bare
        # number and set it at 290px. Handed "7 Agents" - which is what an agent naturally
        # writes - it rendered the entire phrase at that size, pushed the rest of the copy
        # off the right edge, and produced an unusable frame. So the number is taken out of
        # the line and whatever else was on it goes back to the copy where it belongs.
        import re as _re
        first = head_lines[0] if head_lines else ""
        rest = list(head_lines[1:])
        m = _re.match(r"\s*(\d{1,4}(?:[.,]\d+)?[%+x]?)\s*(.*)$", first)
        if m:
            big, tail = m.group(1), m.group(2).strip()
            if tail:
                rest.insert(0, tail)
        else:
            # No figure at all: this direction has no hero, so it must not pretend to one.
            big, rest = "", head_lines
        sp = _spotlight_params(composition_params)
        digits = _re.sub(r"[^0-9]", "", big)
        n = int(digits) if digits else 0
        # ONE DOT PER THING. The row is a tally, so it only reads when the figure is a
        # count small enough to draw. `yes` used to clamp anything into range, which put
        # twelve dots under "40%" - a tally of nothing, on the frame's only idea. `yes`
        # now means "draw them if they can be drawn", never "invent a number that fits",
        # and a figure carrying a unit (%, x, +) is not a count of anything.
        if sp["show_nodes"] == "no" or not big.strip().isdigit() or not (1 <= n <= 12):
            nodes = ""
        else:
            dots = "".join(f'<i style="--d:{i * 60}ms"></i>' for i in range(n))
            nodes = f'<div class="nodes">{dots}</div>'
        if sp["figure_scale"] == "hero":
            num_size = 340
        elif sp["figure_scale"] == "large":
            num_size = 250
        elif sp["figure_scale"] == "compact":
            num_size = 170
        else:
            num_size = 340 if len(big) <= 2 else (250 if len(big) <= 4 else 170)
        # The figure is measured, not guessed: what is left after it is what the
        # words get, and the words are then set to fill it. Short copy comes out
        # large and long copy small, which is what keeps the frame full either way.
        _room = 1200 - 128 - (num_size * 0.60 * max(len(big), 1)) - 34
        _longest = max((len(x) for x in rest), default=1)
        said_size = int(max(34, min(104, _room / max(_longest, 1) / 0.53)))
        hero_cls = "hero"
        if sp["figure_align"] == "center":
            hero_cls += " figure-center"
        if sp["copy_place"] == "below":
            hero_cls += " copy-below"
        return base + f"""<style>
          body{{background:radial-gradient(120% 90% at 78% 18%,{deep}55 0%,#0b0910 62%),#0b0910;
                color:#fff;padding:56px 64px;display:flex;flex-direction:column;
                justify-content:space-between}}
          .meta{{display:flex;justify-content:space-between;align-items:center;
                 font-size:13px;font-weight:600;letter-spacing:.16em;text-transform:uppercase;
                 color:#a49db4}}
          .hero{{display:flex;align-items:stretch;gap:38px;width:100%}}
          .hero.figure-center{{justify-content:center}}
          /* justify-content cannot move a child that is still allowed to grow. With
             .said on flex:1 the words ate every spare pixel, the figure stayed hard
             left, and `figure_align: center` rendered identically to `left` - a
             parameter the Director could set and never see honoured. */
          .hero.figure-center .said{{flex:0 1 auto}}
          .hero.copy-below{{flex-direction:column;align-items:flex-start;gap:18px}}
          .hero.figure-center.copy-below{{align-items:center;text-align:center}}
          .wrapline{{display:block}}
          .num{{font-size:{num_size}px;font-weight:900;line-height:.78;letter-spacing:-.05em;
                white-space:nowrap;
                background:linear-gradient(180deg,#fff 34%,{accent} 100%);
                -webkit-background-clip:text;background-clip:text;color:transparent}}
          .said{{flex:1;min-width:0;display:flex;flex-direction:column;
                justify-content:flex-end;gap:26px;padding-bottom:4px}}
          .said div{{font-size:{said_size}px;font-weight:800;line-height:1.06;letter-spacing:-.025em}}
          /* Sized to their own text so the fit pass can measure them. As full-width
             blocks every line reports the container's width and there is nothing to
             measure - which is how a headline sat at half the room it had. */
          .words>div{{width:max-content;max-width:100%}}
          .said div+div{{color:{accent}}}
          .nodes{{display:flex;gap:9px;margin:0}}
          .nodes i{{width:34px;height:5px;border-radius:99px;background:{accent};opacity:.85}}
          .bottom{{display:flex;justify-content:space-between;align-items:flex-end;
                   gap:50px}}
          .bottom p{{font-size:19px;color:#b9b2c6;max-width:46ch;line-height:1.45}}
          .tail{{display:flex;align-items:center;gap:14px;font-size:15px;font-weight:600;
                 color:#8f88a3;white-space:nowrap}}
          .tail img{{height:24px;opacity:.8}}
        </style>
        <div class="meta"><span>{kicker}</span><span>{eyebrow}</span></div>
        <div class="wrapline">
          <div class="{hero_cls}">{f'<div class="num">{big}</div>' if big else ''}
            <div class="said" data-fill-box><div class="words">{''.join(f'<div data-fill>{ln}</div>' for ln in rest)}</div>{nodes}</div></div>
        </div>
        <div class="bottom">
          <p>{' '.join(sub_lines)}</p>
          <div class="tail">{f'<span>{footer}</span>' if footer else ''}
            {f'<img src="{logo}">' if logo else ''}</div>
        </div>
        </body></html>"""

    if direction == "quote":
        # One sentence, and one decorative element: an oversized quotation mark set in the
        # accent at low opacity, bled off the top-left. Nothing else on the canvas. The
        # earlier quote layout was clean and, in the founder's words, too plain - because
        # "clean" with no identity element is just centred text.
        said = "".join(f"<div>{ln}</div>" for ln in head_lines)
        who = sub_lines[0] if sub_lines else kicker
        return base + f"""<style>
          body{{background:linear-gradient(155deg,#faf8f5 0%,#f0ebe4 100%);color:#17151d;
                padding:70px 78px;display:flex;flex-direction:column;
                justify-content:center;position:relative}}
          .mark{{position:absolute;top:-58px;left:44px;font-size:340px;font-weight:900;
                 color:{accent};opacity:.14;line-height:1}}
          /* Lines are already broken by the caller, so they must NOT wrap again: a ch-based
             max-width folded a three-line quote into eight lines down a narrow column and
             left two thirds of the frame empty - the same unfinished look this direction
             was written to avoid. Size comes from the longest line and the width it has. */
          blockquote{{position:relative;width:{int(width * 0.80)}px}}
          blockquote div{{font-size:{min(70, max(30, int((width * 0.80) / max(len(max(head_lines, key=len, default='x')), 1) * 1.78)))}px;
                          font-weight:800;line-height:1.16;letter-spacing:-.03em}}
          .who{{margin-top:30px;display:flex;align-items:center;gap:12px;
                font-size:17px;font-weight:600;color:#5d5866}}
          .who .dash{{width:26px;height:2px;background:{accent}}}
          .foot{{position:absolute;right:70px;bottom:56px;display:flex;align-items:center;
                 gap:10px;font-size:13px;font-weight:600;letter-spacing:.14em;
                 text-transform:uppercase;color:#8b8694}}
          .foot img{{height:24px;opacity:.85}}
        </style>
        <div class="mark">&ldquo;</div>
        <blockquote>{said}
          <div class="who"><span class="dash"></span>{who}</div>
        </blockquote>
        <div class="foot">{f'<img src="{logo}">' if logo else ''}{footer}</div>
        </body></html>"""

    if direction == "grid":
        # A set, not a statement. For "meet the agents", a feature list, a roster - the one
        # shape none of the other directions can hold, because every one of them is built
        # around a single focal point.
        items = sub_lines or head_lines[1:]
        cards = "".join(
            f'<div class="card"><span class="n">{str(i + 1).zfill(2)}</span>'
            f'<span class="t">{it}</span></div>'
            for i, it in enumerate(items[:8]))
        return base + f"""<style>
          body{{background:#0e0c14;color:#fff;padding:52px 60px;
                display:flex;flex-direction:column;gap:26px}}
          .head{{display:flex;justify-content:space-between;align-items:baseline}}
          h1{{font-size:44px;font-weight:800;letter-spacing:-.028em;max-width:18ch}}
          h1 span{{color:{accent}}}
          .head .k{{font-size:12px;font-weight:700;letter-spacing:.18em;
                    text-transform:uppercase;color:#8f88a3}}
          .grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;flex:1}}
          .card{{background:#16121f;border:1px solid #ffffff14;border-radius:12px;
                 padding:18px;display:flex;flex-direction:column;justify-content:space-between}}
          .card .n{{font-size:12px;font-weight:800;letter-spacing:.1em;color:{accent}}}
          .card .t{{font-size:17px;font-weight:600;line-height:1.3;color:#e6e2ee}}
          .foot{{display:flex;justify-content:space-between;align-items:center;
                 font-size:14px;font-weight:600;color:#8f88a3}}
          .foot img{{height:22px;opacity:.8}}
        </style>
        <div class="head"><h1>{head_lines[0] if head_lines else ''}
          {f'<span>{head_lines[1]}</span>' if len(head_lines) > 1 else ''}</h1>
          <div class="k">{eyebrow or kicker}</div></div>
        <div class="grid">{cards}</div>
        <div class="foot"><span>{footer}</span>{f'<img src="{logo}">' if logo else ''}</div>
        </body></html>"""

    if direction == "photo":
        # A photograph carries the frame. Type sits where composition_params say, not
        # always bottom-left - but only once a treatment has named a quiet region.
        # Without one, auto falls back to the old bottom-left scrim, which is the only
        # arrangement that stays readable on an unmeasured picture.
        pp = _photo_params(composition_params)
        bg = (f'<img class="bg" src="{shot}">' if shot else
              f'<div class="bg none"></div>')
        light = bool(image_is_light(screenshot_path))
        if photo_treatment is not None:
            light = bool(photo_treatment)
        anchor = pp["text_anchor"]
        if anchor == "auto" and photo_treatment is not None:
            anchor = getattr(photo_treatment, "text_anchor", None) or "auto"
        veil = _photo_veil(anchor if anchor != "auto" else "bottom-left",
                           pp["overlay"], light)
        copy_css = _photo_copy_css(pp["text_anchor"], photo_treatment)
        fit = "contain" if pp["crop"] == "contain" else "cover"
        pos = _photo_object_position(photo_treatment)
        sub_col = "#d6cfe2" if light else "#cdc6d8"
        type_col = "#14131a" if light and pp["overlay"] == "none" else "#fff"
        return base + f"""<style>
          body{{background:#0b0910;color:{type_col};position:relative}}
          .bg{{position:absolute;inset:0;width:100%;height:100%;
               object-fit:{fit};object-position:{pos}}}
          .bg.none{{background:linear-gradient(140deg,{deep} 0%,#0b0910 70%)}}
          .scrim{{position:absolute;inset:0;background:{veil}}}
          .copy{{position:absolute;{copy_css}}}
          .k{{font-size:12px;font-weight:800;letter-spacing:.2em;text-transform:uppercase;
              color:{accent};margin-bottom:14px}}
          h1{{font-size:56px;font-weight:800;line-height:1.06;letter-spacing:-.03em;
              max-width:17ch}}
          h1 .l1{{color:{accent}}}
          p{{margin-top:14px;font-size:18px;color:{sub_col};max-width:44ch;line-height:1.45}}
          .topveil{{position:absolute;top:0;left:0;right:0;height:190px;
                    background:linear-gradient(180deg,#07060bC0 0%,transparent 100%)}}
          .mark{{position:absolute;top:52px;left:62px;display:flex;align-items:center;gap:11px}}
          .mark img{{height:24px}}
          .mark span{{font-size:12px;font-weight:700;letter-spacing:.18em;
                      text-transform:uppercase;color:#ffffffcc}}
        </style>
        {bg}<div class="scrim"></div><div class="topveil"></div>
        <div class="mark">{f'<img src="{logo}">' if logo else ''}
          {f'<span>{kicker}</span>' if kicker else ''}</div>
        <div class="copy">
          {f'<div class="k">{eyebrow}</div>' if eyebrow else ''}
          <h1>{''.join(f'<div class="l{i}">{ln}</div>' for i, ln in enumerate(head_lines))}</h1>
          {''.join(f'<p>{ln}</p>' for ln in sub_lines)}
        </div></body></html>"""

    # product: a real screenshot in a frame, copy stepping back to let it lead
    shot_block = (
        f'<div class="frame"><img src="{shot}"></div>' if shot else
        f'<div class="frame empty"><span>product screenshot</span></div>')

    # THE FRAME IS MEASURED TO THE PICTURE. Left at a fixed height, a 16:9 capture fitted
    # by width and left a dark band beneath it - and switching to `cover` would have
    # cropped the right-hand third off the page instead. The image's real proportions are
    # on disk, so neither guess is necessary.
    frame_top = 52
    # The shot column of the 1fr / 1.12fr grid, inside the body's 64px left padding, at
    # the frame's own 96%. Measured off the actual rule rather than the page width - the
    # padding left out of it made the frame 26px taller than its picture, which is a thin
    # dark strip along the bottom of the device.
    frame_w = (width - 64) * (1.12 / 2.12) * 0.96
    frame_h = height - frame_top
    if screenshot_path:
        try:
            from PIL import Image as _Image
            with _Image.open(screenshot_path) as _im:
                sw, sh = _im.size
            if sw and sh:
                natural = frame_w * sh / sw
                # Shorter than the space: end where it ends. Taller: keep the full
                # height and let it run off the bottom edge.
                frame_h = min(frame_h, natural) if natural < frame_h else frame_h
        except Exception as e:
            log.debug(f"could not measure the product shot: {e}")
    frame_h = max(int(frame_h), 160)
    # WHERE THE SLACK GOES. A frame the full height of the canvas bleeds off the bottom
    # and reads as "there is more of this". A frame measured shorter than the canvas
    # cannot, and pinned to the top it puts every spare pixel in one dark strip along the
    # bottom - the "we ran out" reading, arriving from the other side. So a short frame
    # is centred and closes its left corners: a deliberate panel rather than a cut-off one.
    short = frame_h < (height - frame_top) - 12
    frame_place = "center" if short else "start"
    frame_radius = "16px 0 0 16px" if short else "16px 0 0 0"
    frame_margin = "0" if short else f"{frame_top}px"
    return base + f"""<style>
      body{{background:linear-gradient(160deg,#131019 0%,#0a0810 100%);color:#fff;
            display:grid;grid-template-columns:1fr 1.12fr;align-items:center;
            padding:0 0 0 64px;overflow:hidden}}
      .left{{padding-bottom:8px}}
      .left{{padding-right:34px}}
      .badge{{display:inline-block;font-size:12px;font-weight:800;letter-spacing:.18em;
              text-transform:uppercase;color:#0b0810;background:{accent};
              padding:6px 11px;border-radius:5px;margin-bottom:20px}}
      h1{{font-size:56px;font-weight:800;line-height:1.06;letter-spacing:-.03em;max-width:13ch}}
      h1 .l1{{color:{accent}}}
      .rule{{width:70px;height:3px;background:{accent};margin:22px 0 18px}}
      p{{font-size:17px;line-height:1.5;color:#b6afc4;max-width:38ch}}
      .url{{margin-top:30px;font-size:15px;font-weight:600;color:#8f88a0}}
      /* The frame is anchored to the top and runs off the bottom, rather than floating
         in the middle at 78% height. Centred, it left an empty band above and below and
         the composition read as unfinished - the same complaint the earlier layouts drew.
         Bleeding off two edges says "there is more of this" instead of "we ran out". */
      .frame{{margin-left:auto;margin-top:{frame_margin};width:96%;height:{frame_h}px;
              align-self:{frame_place};
              border-radius:{frame_radius};
              border:1px solid #ffffff22;border-right:none;border-bottom:none;
              overflow:hidden;background:#16121f;box-shadow:-34px 24px 90px #00000085}}
      /* Full width, natural height, anchored top-left. The frame above was measured to
         this image, so nothing is letterboxed and nothing is cropped sideways - a page
         taller than the frame simply continues past the bottom edge, which is the
         reading the frame was designed for. */
      .frame img{{width:100%;height:auto;display:block;object-position:left top}}
      .frame.empty{{display:grid;place-items:center;color:#5b5470;font-size:14px;
                    font-weight:600;letter-spacing:.14em;text-transform:uppercase}}
    </style>
    <div class="left">
      {f'<div class="badge">{eyebrow or kicker}</div>' if (eyebrow or kicker) else ''}
      <h1>{''.join(f'<div class="l{i}">{ln}</div>' for i, ln in enumerate(head_lines))}</h1>
      <div class="rule"></div>
      {''.join(f'<p>{ln}</p>' for ln in sub_lines)}
      <div class="url">{footer}</div>
    </div>
    {shot_block}</body></html>"""
