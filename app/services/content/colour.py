"""The colour arithmetic, written once.

Six functions across this package decide a colour, and they are right to be separate -
reading a hex off a live site, drawing a canvas, choosing type that reads on a ground, and
naming a colour for a generator are four different jobs. What was not right is that each
of them carried its own copy of the same small sums: hex-to-rgb appeared seventeen times
across five files, luminance seven times, and mixing two colours five times.

That is how the same bug arrives twice. A near-black was named "deep indigo" in one place
because its saturation test used a different threshold from the one next door; a hero
numeral faded to white on a cream card because the gradient was written before anything
here knew what a ground was.

So the sums live here and the decisions stay where they are. Nothing in this module knows
what a brand is, what a card looks like, or which provider is drawing - it converts,
measures and mixes, and that is all.
"""
from __future__ import annotations

import colorsys

RGB = tuple[int, int, int]

#: Above this, a colour reads as light and wants dark type on it. Perceived lightness,
#: not raw value: #f4b942 and #12233f both measure "bright" on value alone.
LIGHT_ABOVE = 140


def to_rgb(value: str | RGB | None) -> RGB | None:
    """A hex string (with or without #) as rgb, or None when it is not one."""
    if isinstance(value, (tuple, list)) and len(value) == 3:
        try:
            return tuple(max(0, min(255, int(v))) for v in value)  # type: ignore[return-value]
        except (TypeError, ValueError):
            return None
    h = str(value or "").strip().lstrip("#")
    if len(h) == 3:                       # #abc is a real hex too
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return None
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return None


def to_hex(rgb: RGB) -> str:
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    return "#%02x%02x%02x" % (r, g, b)


def hsv(rgb: RGB) -> tuple[float, float, float]:
    """Hue 0-1, saturation 0-1, value 0-1 - colorsys' own scale, not degrees."""
    return colorsys.rgb_to_hsv(*(v / 255 for v in rgb))


def hue_degrees(rgb: RGB) -> float:
    return hsv(rgb)[0] * 360


def hue_distance(a: float, b: float) -> float:
    """Degrees between two hues the short way round - 350 and 10 are 20 apart."""
    d = abs(a - b) % 360
    return min(d, 360 - d)


def perceived_lightness(rgb: RGB) -> float:
    """0-255. What the eye reads, which is mostly green."""
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def is_light(value: str | RGB | None, *, above: float = LIGHT_ABOVE) -> bool:
    """Does this want dark type on it? False for anything unreadable as a colour."""
    rgb = to_rgb(value)
    return bool(rgb) and perceived_lightness(rgb) > above


def mix(a: str | RGB, b: str | RGB, t: float) -> str:
    """`t` of the way from a to b, as hex. Returns a unchanged if either is unreadable."""
    ra, rb = to_rgb(a), to_rgb(b)
    if not ra or not rb:
        return a if isinstance(a, str) else to_hex(ra or (0, 0, 0))
    t = max(0.0, min(1.0, t))
    return to_hex(tuple(int(ra[i] + (rb[i] - ra[i]) * t) for i in range(3)))


def darken(rgb: RGB, amount: float = 0.82) -> RGB:
    """Toward black by `amount`. Kept as rgb because its callers draw with tuples."""
    return tuple(max(0, int(v * (1 - amount))) for v in rgb)  # type: ignore[return-value]


def contrast_ratio(a: str | RGB, b: str | RGB) -> float:
    """WCAG contrast, 1.0 to 21.0. Used to ask whether a colour can carry a word."""
    def lum(rgb: RGB) -> float:
        def ch(v: float) -> float:
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])

    ra, rb = to_rgb(a), to_rgb(b)
    if not ra or not rb:
        return 1.0
    la, lb = lum(ra), lum(rb)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def readable_on(ground: str | RGB, *, prefer: str | RGB | None = None) -> str:
    """Type that can be read on `ground`.

    `prefer` is the brand's own ink, used when it genuinely contrasts; otherwise
    near-black or white, whichever the ground can carry. A brand whose ink is white and
    whose card is cream must not get white type just because the ink is on file.
    """
    light = is_light(ground)
    want = to_rgb(prefer)
    if want and is_light(want) != light:
        return to_hex(want)
    return "#18141e" if light else "#ffffff"
