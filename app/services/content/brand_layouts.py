"""Five ways to lay out a branded post, so every one does not look like the last.

`compose_branded_image` had exactly one arrangement: mark, kicker, headline, subline, all
down the right third. It is a good arrangement, and after four posts it is the reason a
feed looks templated - which is the same complaint as "these all look AI generated", from
the other direction.

Each layout here answers a different kind of post, because that is what varies in real
feeds: an announcement is not a quote is not a number. Type is MEASURED against the box it
has to live in and stepped down until it fits; the first hand-made version of this
hard-coded 52px and ran the headline off the edge of the frame. A model cannot measure its
own output, which is exactly why this is code.
"""
from __future__ import annotations

from app.services.content.colour import is_light
from PIL import Image, ImageDraw

from app.core.logger import get_logger
from app.services.content.brand_canvas import load_font, scrim

log = get_logger(__name__)

LAYOUTS = ("announcement", "quote", "stat", "split", "photo")

#: Where each arrangement puts its type, phrased for whoever generates the picture
#: underneath it. This module draws the words, so this module is what knows - a
#: background generator that guesses puts its subject exactly where the headline lands,
#: which is how a launch card came back with "SEVEN AGENTS ARE LIVE" printed across a
#: sculpture.
TEXT_ZONE = {
    "announcement": ("the right half", "the left third"),
    "split": ("the right half", "the left third"),
    "quote": ("the middle band", "the edges"),
    "stat": ("the middle band", "the edges"),
    "photo": ("the lower third", "the upper two thirds"),
}


def clear_zone_note(layout: str = "announcement") -> str:
    """What to tell an image model so the type has somewhere to sit."""
    busy, free = TEXT_ZONE.get(layout if layout in LAYOUTS else "announcement",
                               TEXT_ZONE["announcement"])
    return (f"COMPOSITION: {busy} of the frame must stay quiet and almost empty - "
            f"gradient and light only, no subject, no detail, no bright highlight there, "
            f"because type will be placed over it. Put the subject in {free}, and keep it "
            f"clear of the quiet area entirely.")

#: The type colours for a dark card - the only kind this composer used to receive.
_INK = (255, 255, 255, 255)
_MUTED = (214, 200, 238, 236)





def _ink_pair(ink_hex: str, ground_hex: str = "") -> tuple:
    """Headline ink and its muted partner, for the ground this will sit on.

    The brand's own text colour when it is on file and it actually reads against the
    ground; otherwise black or white, whichever the ground can carry. Never the stored
    ink blindly - a company with white body text on a dark site would get white type on
    the cream card this same capture produces.
    """
    h = (ink_hex or "").strip().lstrip("#")
    ground = None
    g = (ground_hex or "").strip().lstrip("#")
    if len(g) == 6:
        try:
            ground = tuple(int(g[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            ground = None
    if ground is None:
        return _INK, _MUTED

    ink = None
    if len(h) == 6:
        try:
            ink = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            ink = None
    if ink is None or is_light(ink) == is_light(ground):
        ink = (24, 20, 30) if is_light(ground) else (255, 255, 255)

    # The muted line is the ink relaxed toward the ground, which keeps the pair related
    # instead of introducing a third colour.
    muted = tuple(int(ink[i] + (ground[i] - ink[i]) * 0.38) for i in range(3))
    return (*ink, 255), (*muted, 236)


def _rgba(hex_value: str, fallback=(255, 255, 255)) -> tuple:
    h = (hex_value or "").strip().lstrip("#")
    if len(h) != 6:
        return (*fallback, 255)
    try:
        return (*(int(h[i:i + 2], 16) for i in (0, 2, 4)), 255)
    except ValueError:
        return (*fallback, 255)


def _fitted(draw, text: str, box_w: int, *, weight: int, start: int, floor: int = 18):
    """The largest size at which `text` still fits the column. Measured, never guessed."""
    for size in range(start, floor, -2):
        font = load_font(size, weight=weight)
        if draw.textbbox((0, 0), text, font=font)[2] <= box_w:
            return font, size
    return load_font(floor, weight=weight), floor


def _paragraph(draw, x: int, y: int, text: str, box_w: int, fill, *,
               start: int = 26, floor: int = 21, leading: float = 1.42) -> int:
    """Draw `text` inside `box_w`, wrapping where it has to. Returns the new y.

    Shrinks first, because one tidy line beats two, but stops at a size that is still
    comfortable rather than shrinking to nothing - past that point the answer is a second
    line, not smaller type.
    """
    for line in _lines(text):
        font, size = _fitted(draw, line, box_w, weight=600, start=start, floor=floor)
        words, row = line.split(), ""
        rows: list[str] = []
        for word in words:
            trial = f"{row} {word}".strip()
            if not row or draw.textbbox((0, 0), trial, font=font)[2] <= box_w:
                row = trial
            else:
                rows.append(row)
                row = word
        if row:
            rows.append(row)
        for r in rows:
            draw.text((x, y), r, font=font, fill=fill)
            y += int(size * leading)
        y += int(size * 0.18)
    return y


def _lines(value: str) -> list[str]:
    return [ln.strip() for ln in (value or "").split("\n") if ln.strip()]


def compose(
    canvas: Image.Image,
    *,
    layout: str = "announcement",
    logo: Image.Image | None = None,
    kicker: str = "",
    headline: str = "",
    subline: str = "",
    accent_hex: str = "#ffffff",
    ink_hex: str = "",
    ground_hex: str = "",
) -> Image.Image:
    """Place the mark and the words on `canvas` in the named arrangement."""
    layout = layout if layout in LAYOUTS else "announcement"
    img = canvas.convert("RGBA")
    W, H = img.size
    accent = _rgba(accent_hex)
    _INK, _MUTED = _ink_pair(ink_hex, ground_hex)
    light = bool(ground_hex) and is_light(_rgba(ground_hex)[:3])

    # The scrim exists to darken a busy background so WHITE type can sit on it. On a
    # light card the type is already dark and the veil only muddies the ground.
    if not light:
        if layout in ("announcement", "split"):
            img = Image.alpha_composite(img, scrim((W, H), side="right"))
        elif layout == "photo":
            img = Image.alpha_composite(img, scrim((W, H), side="bottom", strength=205))

    d = ImageDraw.Draw(img)

    if layout == "split":
        # A solid panel rather than a veil: the type side stops competing entirely.
        panel_rgb = (_rgba(ground_hex)[:3] if light else (14, 12, 18))
        panel = Image.new("RGBA", (W - int(W * 0.44), H), (*panel_rgb, 246))
        img.alpha_composite(panel, (int(W * 0.44), 0))
        d = ImageDraw.Draw(img)

    if layout in ("announcement", "split"):
        x = int(W * (0.46 if layout == "announcement" else 0.50))
        box = int(W * 0.94) - x
        y = int(H * 0.17)
        if logo is not None:
            img.alpha_composite(logo, (x, y))
            y += logo.height + 18
        if kicker:
            f, _ = _fitted(d, kicker.upper(), box, weight=600, start=28)
            d.text((x, y), kicker.upper(), font=f, fill=_MUTED)
            y += 48
        head = _lines(headline)
        if head:
            _, size = _fitted(d, max(head, key=len), box, weight=800, start=int(W * 0.055))
            for i, ln in enumerate(head):
                d.text((x, y), ln, font=load_font(size, weight=800),
                       fill=_INK if i == 0 else accent)
                y += int(size * 1.16)
            y += int(size * 0.30)
        y = _paragraph(d, x, y, subline, box, _MUTED)
        return img

    if layout == "quote":
        box = int(W * 0.76)
        x = int(W * 0.12)
        head = _lines(headline)
        _, size = _fitted(d, max(head, key=len) if head else "", box,
                          weight=800, start=int(W * 0.052))
        block = len(head) * int(size * 1.2)
        y = (H - block) // 2 - int(H * 0.04)
        mark = load_font(int(size * 1.9), weight=800)
        d.text((x - int(size * 0.1), y - int(size * 1.25)), "“", font=mark,
               fill=(*accent[:3], 90))
        for ln in head:
            d.text((x, y), ln, font=load_font(size, weight=800), fill=_INK)
            y += int(size * 1.2)
        y += 16
        y = _paragraph(d, x, y, subline or (kicker if kicker else ""), box, accent)
        if logo is not None:
            img.alpha_composite(logo, (x, H - logo.height - int(H * 0.09)))
        return img

    if layout == "stat":
        box = int(W * 0.80)
        x = int(W * 0.10)
        big = _lines(headline)[0] if _lines(headline) else ""
        _, size = _fitted(d, big, box, weight=800, start=int(W * 0.20), floor=48)
        y = int(H * 0.26)
        if logo is not None:
            img.alpha_composite(logo, (x, int(H * 0.11)))
        d.text((x, y), big, font=load_font(size, weight=800), fill=accent)
        y += int(size * 1.08)
        rest = "\n".join(_lines(headline)[1:] + _lines(subline))
        y = _paragraph(d, x, y, rest, box, _MUTED, start=30)
        if kicker:
            f, _ = _fitted(d, kicker.upper(), box, weight=600, start=24)
            d.text((x, int(H * 0.86)), kicker.upper(), font=f, fill=_MUTED)
        return img

    # photo: full-bleed behind, everything anchored bottom-left
    x = int(W * 0.07)
    box = int(W * 0.86)
    head = _lines(headline)
    _, size = _fitted(d, max(head, key=len) if head else "", box,
                      weight=800, start=int(W * 0.050))
    subs = _lines(subline)
    y = H - int(H * 0.10) - len(subs) * 38 - len(head) * int(size * 1.14)
    if logo is not None:
        img.alpha_composite(logo, (x, y - logo.height - 20))
    for i, ln in enumerate(head):
        d.text((x, y), ln, font=load_font(size, weight=800),
               fill=_INK if i == 0 else accent)
        y += int(size * 1.14)
    for ln in subs:
        f, _ = _fitted(d, ln, box, weight=600, start=26)
        d.text((x, y), ln, font=f, fill=_MUTED)
        y += 38
    return img
