"""Backgrounds and type for branded posts, built rather than generated.

The first branded graphics this system shipped were whole posters asked of an image model:
layout, logo, headline and imagery all at once. It is good at exactly one of those. The
other three came back the way they always do - a drawn-on logo, glowing teal circuits on
black, floating icon cards, and micro-text broken into nonsense. That look is what a reader
recognises as "an AI image", and no amount of prompting removes it, because it is what the
model reaches for whenever the prompt does not pin down a subject.

Nobody in the business does it that way. Canva, Buffer, Later, an agency in Figma - all of
them compose: the layout, the type and the mark are placed exactly, and only the layer
BEHIND them is ever photographic. So this module supplies that layer without a model:

  grounds     a gradient, a wash, a radial glow, a grid - drawn from the brand's own hexes,
              in milliseconds, for nothing
  type        a real font fetched from Google Fonts and cached, not whatever the host
              machine happens to ship (Segoe UI on Windows, something else on the server)

A generated image is still the right answer sometimes - a scene that exists nowhere, a
product mockup, a texture. It is simply the last option rather than the first.
"""
from __future__ import annotations

import re
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFilter

from app.core.logger import get_logger

from app.services.content.colour import is_light, mix, to_rgb

log = get_logger(__name__)

_FONT_CACHE = Path(__file__).resolve().parents[2] / "storage" / "fonts"

#: What a founder means by a background, in the order they are usually wanted. None of
#: these is a picture of anything - they are grounds for type to sit on.
GROUNDS = ("gradient", "glow", "wash", "grid", "solid")


# ── type ─────────────────────────────────────────────────────────────────────

def font_file(family: str = "Inter", weight: int = 700) -> Path | None:
    """A real font file for `family`, downloaded once and cached.

    Without this the composer used whatever the machine had - Segoe UI on a Windows laptop,
    something else entirely on a Linux server - so the same brand rendered differently
    depending on where the job ran. A brand that changes typeface by host is not a brand.
    """
    _FONT_CACHE.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9]+", "-", family).strip("-") or "Inter"
    dest = _FONT_CACHE / f"{safe}-{weight}.ttf"
    if dest.exists() and dest.stat().st_size > 20_000:
        return dest
    try:
        css = httpx.get(
            f"https://fonts.googleapis.com/css2?family={family.replace(' ', '+')}"
            f":wght@{weight}&display=swap",
            headers={"User-Agent": "Mozilla/5.0"}, timeout=25,
        ).text
        urls = re.findall(r"url\((https://[^)]+\.ttf)\)", css)
        if not urls:
            log.warning(f"no ttf for {family} {weight} - Google served woff2 only")
            return None
        raw = httpx.get(urls[0], timeout=30).content
        if len(raw) < 20_000:
            return None
        dest.write_bytes(raw)
        log.info(f"cached font {family} {weight} ({len(raw) // 1024} KB)")
        return dest
    except Exception as e:
        log.warning(f"font fetch failed for {family} {weight}: {e}")
        return None


def load_font(size: int, *, family: str = "Inter", weight: int = 700):
    """The brand's font at a size, falling back to whatever the host has."""
    from PIL import ImageFont
    path = font_file(family, weight)
    if path:
        try:
            return ImageFont.truetype(str(path), size)
        except Exception as e:
            log.debug(f"cached font unusable: {e}")
    for name in ("seguibl.ttf", "seguisb.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        for root in ("C:/Windows/Fonts/", "/usr/share/fonts/truetype/dejavu/"):
            try:
                return ImageFont.truetype(root + name, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ── grounds ──────────────────────────────────────────────────────────────────

def _rgb(hex_value: str, fallback=(20, 18, 28)) -> tuple[int, int, int]:
    h = (hex_value or "").strip().lstrip("#")
    if len(h) != 6:
        return fallback
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return fallback


def _darken(c: tuple[int, int, int], amount: float = 0.82) -> tuple[int, int, int]:
    return tuple(max(0, int(v * (1 - amount))) for v in c)


def _mix(a: tuple[int, int, int], b: tuple[int, int, int],
         t: float) -> tuple[int, int, int]:
    """`t` of the way from a to b, as rgb - this module draws with tuples."""
    return to_rgb(mix(a, b, t)) or a


def make_ground(
    size: tuple[int, int],
    palette: list[str] | None = None,
    *,
    style: str = "gradient",
    ground: str = "",
) -> Image.Image:
    """A background drawn from the brand's own colours. No model, no cost, no AI look.

    `ground` is the colour the company's own pages sit on, read off their site. Given it,
    the canvas is built around it and the accent is spent on the wash and the glow - so a
    brand on warm cream gets warm cream, and a brand on near-black gets near-black.

    Without it this darkens an ACCENT into a background, which is all it could ever do:
    every brand came out near-black regardless of what their site looks like. That path is
    kept for callers that have no ground on file, because changing it blind would restyle
    every company at once.

    Styles are deliberately restrained. A ground exists so type can be read on it; the
    moment it becomes interesting it starts competing with the headline, which is the
    other half of why generated backgrounds look wrong on a post.
    """
    w, h = size
    pal = [c for c in (palette or []) if isinstance(c, str) and c.startswith("#")]
    accent = _rgb(pal[0] if pal else "#6f35b2")
    second = _rgb(pal[1], accent) if len(pal) > 1 else accent
    style = style if style in GROUNDS else "gradient"

    base_rgb = _rgb(ground) if (ground or "").startswith("#") else None
    if base_rgb is not None:
        light = is_light(base_rgb)
        # Toward the accent on a light ground, away from it on a dark one: either way the
        # move stays subtle enough that type keeps its contrast.
        near = _mix(base_rgb, accent, 0.10 if light else 0.20)
        far = _mix(base_rgb, second, 0.03 if light else 0.10)
    else:
        near = _darken(accent, 0.72 if style == "gradient" else 0.55)
        far = _darken(second, 0.93)

    if style == "solid":
        flat = base_rgb if base_rgb is not None else _darken(accent, 0.86)
        return Image.new("RGB", size, flat).convert("RGBA")

    base = Image.new("RGB", size,
                     base_rgb if base_rgb is not None else _darken(accent, 0.9))
    d = ImageDraw.Draw(base)

    if style in ("gradient", "wash"):
        for y in range(h):
            t = (y / max(h - 1, 1)) ** (1.0 if style == "gradient" else 1.6)
            d.line([(0, y), (w, y)],
                   fill=tuple(int(near[i] + (far[i] - near[i]) * t) for i in range(3)))

    if style == "grid":
        line = (_mix(base_rgb, accent, 0.16) if base_rgb is not None
                else _darken(accent, 0.62))
        step = max(28, w // 34)
        for x in range(0, w, step):
            d.line([(x, 0), (x, h)], fill=line)
        for y in range(0, h, step):
            d.line([(0, y), (w, y)], fill=line)

    canvas = base.convert("RGBA")
    if style in ("gradient", "glow", "grid"):
        # One soft source of light, off to one side, so the type side stays clean.
        glow = Image.new("RGBA", size, (0, 0, 0, 0))
        g = ImageDraw.Draw(glow)
        cx, cy = int(w * 0.24), int(h * 0.52)
        radius = int(min(w, h) * 0.72)
        # Softer on a light ground: 58 was tuned against near-black, and the same
        # value over cream reads as a stain rather than as light.
        peak = 30 if (base_rgb is not None and is_light(base_rgb)) else 58
        for r in range(radius, 0, -max(3, radius // 90)):
            alpha = int(peak * (1 - r / radius) ** 1.7)
            g.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*accent, alpha))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=max(6, w // 90)))
        canvas = Image.alpha_composite(canvas, glow)
    return canvas


def scrim(size: tuple[int, int], *, side: str = "right", strength: int = 185) -> Image.Image:
    """A gradient veil so type stays readable over a photograph or a busy render."""
    w, h = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if side == "bottom":
        start = int(h * 0.42)
        for i in range(h - start):
            a = int(strength * (i / max(h - start, 1)) ** 1.2)
            d.line([(0, start + i), (w, start + i)], fill=(12, 10, 16, a))
    else:
        start = int(w * 0.36)
        for i in range(w - start):
            a = int(strength * (i / max(w - start, 1)) ** 1.2)
            d.line([(start + i, 0), (start + i, h)], fill=(12, 10, 16, a))
    return layer
