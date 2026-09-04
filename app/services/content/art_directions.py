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
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

DIRECTIONS = ("editorial", "spotlight", "product", "quote", "grid", "photo")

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


def image_is_light(path: str | None, *, band: float = 0.45) -> bool:
    """Is the lower part of this picture light enough to swallow white type?

    Not a detail. The photo direction assumed a dark photograph and laid white type over a
    fixed dark veil; handed a screenshot of a cream website it produced a headline that
    could not be read at all. Any site can be captured, so the veil cannot be decided in
    advance - it has to be decided from the pixels that are actually there.

    Only the bottom band is measured, because that is the only part the type sits on.
    """
    if not path:
        return False
    try:
        from PIL import Image
        img = Image.open(path).convert("L")
        w, h = img.size
        strip = img.crop((0, int(h * (1 - band)), w, h)).resize((60, 24))
        pixels = list(strip.getdata())
        return (sum(pixels) / max(len(pixels), 1)) > 118
    except Exception as e:
        log.debug(f"luminance read failed for {path}: {e}")
        return False


def _pal(palette: list[str] | None) -> tuple[str, str]:
    """Accent and its deeper partner, from the brand's own hexes."""
    hexes = [c for c in (palette or []) if isinstance(c, str) and c.startswith("#")]
    accent = hexes[0] if hexes else "#6f35b2"
    deep = hexes[1] if len(hexes) > 1 else accent
    return accent, deep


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
        nodes = ""
        digits = _re.sub(r"[^0-9]", "", big)
        if digits and 1 <= int(digits) <= 12:
            dots = "".join(f'<i style="--d:{n * 60}ms"></i>' for n in range(int(digits)))
            nodes = f'<div class="nodes">{dots}</div>'
        num_size = 340 if len(big) <= 2 else (250 if len(big) <= 4 else 170)
        # The figure is measured, not guessed: what is left after it is what the
        # words get, and the words are then set to fill it. Short copy comes out
        # large and long copy small, which is what keeps the frame full either way.
        _room = 1200 - 128 - (num_size * 0.60 * len(big)) - 34
        _longest = max((len(x) for x in rest), default=1)
        said_size = int(max(34, min(104, _room / max(_longest, 1) / 0.53)))
        return base + f"""<style>
          body{{background:radial-gradient(120% 90% at 78% 18%,{deep}55 0%,#0b0910 62%),#0b0910;
                color:#fff;padding:56px 64px;display:flex;flex-direction:column;
                justify-content:space-between}}
          .meta{{display:flex;justify-content:space-between;align-items:center;
                 font-size:13px;font-weight:600;letter-spacing:.16em;text-transform:uppercase;
                 color:#a49db4}}
          .hero{{display:flex;align-items:stretch;gap:38px;width:100%}}
          .wrapline{{display:block}}
          .num{{font-size:{num_size}px;font-weight:900;line-height:.78;letter-spacing:-.05em;
                white-space:nowrap;
                background:linear-gradient(180deg,#fff 34%,{accent} 100%);
                -webkit-background-clip:text;background-clip:text;color:transparent}}
          /* Wider and larger: the words used to sit in a 14ch column beside the
                 figure, which is how the hero ended up occupying the left forty percent
                 and the rest of the canvas ended up doing nothing. */
          /* Words and rule sit together at the foot of the numeral, as one block.
             Spreading them to the column's ends filled the right side but opened a
             300px hole between them, which is not an improvement on the hole it
             replaced - the space beside the top of the figure is meant to be empty. */
          .said{{flex:1;min-width:0;display:flex;flex-direction:column;
                justify-content:flex-end;gap:26px;padding-bottom:4px}}
          .said div{{font-size:{said_size}px;font-weight:800;line-height:1.06;letter-spacing:-.025em}}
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
          <!-- With no figure the empty .num still spent the flex gap, indenting the
               headline 38px off the kicker and the subline it is meant to align with. -->
          <div class="hero">{f'<div class="num">{big}</div>' if big else ''}
            <div class="said"><div class="words">{''.join(f'<div>{ln}</div>' for ln in rest)}</div>{nodes}</div></div>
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
        # A photograph carries the frame and the type gets out of its way: everything is
        # anchored bottom-left under a scrim, which is the only arrangement that stays
        # readable whatever the picture turns out to be.
        bg = (f'<img class="bg" src="{shot}">' if shot else
              f'<div class="bg none"></div>')
        # Measured, not assumed. A light picture needs a far heavier veil, and the type
        # under it stops being white.
        light = image_is_light(screenshot_path)
        veil = ("linear-gradient(0deg,#07060bFA 12%,#07060bE0 42%,#07060b70 72%,#07060b30 100%)"
                if light else
                "linear-gradient(0deg,#07060bF0 4%,#07060b90 34%,transparent 66%)")
        sub_col = "#d6cfe2" if light else "#cdc6d8"
        return base + f"""<style>
          body{{background:#0b0910;color:#fff;position:relative}}
          .bg{{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}}
          .bg.none{{background:linear-gradient(140deg,{deep} 0%,#0b0910 70%)}}
          .scrim{{position:absolute;inset:0;background:{veil}}}
          .copy{{position:absolute;left:62px;right:62px;bottom:56px}}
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
      .frame{{margin-left:auto;margin-top:52px;width:96%;height:calc(100% - 52px);
              border-radius:16px 0 0 0;
              border:1px solid #ffffff22;border-right:none;border-bottom:none;
              overflow:hidden;background:#16121f;box-shadow:-34px 24px 90px #00000085}}
      /* Contain, not cover. Cover was still slicing the UI after the taller capture
         whenever the live page's aspect missed the frame by a few percent. Empty
         band on a product shot is honest; a cut-off dashboard is not. */
      .frame img{{width:100%;height:100%;display:block;object-fit:contain;
                  object-position:left top}}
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
