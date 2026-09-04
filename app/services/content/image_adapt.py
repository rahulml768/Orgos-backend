"""Pure image-adapt helpers — crop math, platform aliases, mockup device prompts.

No DB, no network. AssetGenerationService and Jordan call these; tests pin the math.
"""

from __future__ import annotations

import io
from typing import Iterable


# Same pixel targets Jordan uses for generation. Kept here so resize can run
# without importing the agent (which pulls the whole LLM stack).
PLATFORM_DIMS: dict[str, tuple[str, str]] = {
    "linkedin": ("1200x628", "1.91:1"),
    "instagram": ("1080x1080", "1:1"),
    "instagram_story": ("1080x1920", "9:16"),
    "facebook": ("1200x630", "1.91:1"),
    "twitter": ("1600x900", "16:9"),
    "story": ("1080x1920", "9:16"),
    "youtube_thumbnail": ("1280x720", "16:9"),
    "blog_header": ("1200x630", "1.91:1"),
    "general": ("1080x1080", "1:1"),
}

_ALIASES = {
    "ig": "instagram",
    "insta": "instagram",
    "x": "twitter",
    "tweet": "twitter",
    "fb": "facebook",
    "reels": "instagram_story",
    "reel": "instagram_story",
    "stories": "instagram_story",
    "yt": "youtube_thumbnail",
    "youtube": "youtube_thumbnail",
    "thumbnail": "youtube_thumbnail",
    "blog": "blog_header",
}

DEFAULT_ADAPT_PLATFORMS = (
    "linkedin", "instagram", "instagram_story", "twitter",
)

MOCKUP_DEVICES = {
    "iphone": (
        "Photorealistic iPhone held in a hand or resting on a desk. The phone screen "
        "shows THIS product's real UI (from the reference if given, otherwise from the "
        "product description). Natural light, shallow depth of field, no other brand logos."
    ),
    "macbook": (
        "Photorealistic MacBook on a clean desk. The laptop screen shows THIS product's "
        "UI filling the display. Window light, no other brand marks on the bezel."
    ),
    "browser": (
        "A modern desktop monitor showing a browser window. The viewport is THIS product's "
        "interface or landing page. No fake Chrome/Safari logos, no invented URL brand."
    ),
    "packaging": (
        "Premium product packaging on a studio surface, three-quarter view, soft shadows. "
        "The box face shows THIS product, not a generic category."
    ),
}

INFOGRAPHIC_LAYOUTS = ("steps", "comparison", "stats", "process")


def parse_wxh(dimensions: str) -> tuple[int, int] | None:
    try:
        w, h = (int(v) for v in str(dimensions).lower().split("x", 1))
    except (ValueError, AttributeError):
        return None
    if w <= 0 or h <= 0:
        return None
    return w, h


def cover_crop_box(src_w: int, src_h: int, dst_w: int, dst_h: int) -> tuple[int, int, int, int]:
    """CSS object-fit: cover — scale to fill, then center-crop.

    Returns (left, top, right, bottom) in source pixels.
    """
    if src_w <= 0 or src_h <= 0 or dst_w <= 0 or dst_h <= 0:
        raise ValueError("all dimensions must be positive")
    src_ratio = src_w / src_h
    dst_ratio = dst_w / dst_h
    if src_ratio > dst_ratio:
        # Source is wider — crop left/right
        crop_w = int(round(src_h * dst_ratio))
        left = (src_w - crop_w) // 2
        return left, 0, left + crop_w, src_h
    crop_h = int(round(src_w / dst_ratio))
    top = (src_h - crop_h) // 2
    return 0, top, src_w, top + crop_h


def normalize_platforms(platforms: Iterable[str] | None) -> list[str]:
    """Map aliases, drop empties/general, keep order, de-dupe."""
    if not platforms:
        return list(DEFAULT_ADAPT_PLATFORMS)
    out: list[str] = []
    seen: set[str] = set()
    for raw in platforms:
        key = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
        key = _ALIASES.get(key, key)
        if not key or key == "general" or key in seen:
            continue
        if key not in PLATFORM_DIMS:
            continue
        seen.add(key)
        out.append(key)
    return out or list(DEFAULT_ADAPT_PLATFORMS)


def normalize_device(device: str | None) -> str:
    d = (device or "iphone").strip().lower()
    aliases = {
        "phone": "iphone", "mobile": "iphone", "ios": "iphone",
        "laptop": "macbook", "desktop": "macbook", "mac": "macbook",
        "web": "browser", "monitor": "browser", "website": "browser",
        "box": "packaging", "pack": "packaging",
    }
    d = aliases.get(d, d)
    return d if d in MOCKUP_DEVICES else "iphone"


def normalize_infographic_layout(layout: str | None) -> str:
    raw = (layout or "steps").strip().lower()
    aliases = {
        "how_it_works": "process", "howto": "process", "flow": "process",
        "vs": "comparison", "versus": "comparison", "compare": "comparison",
        "numbers": "stats", "metrics": "stats",
        "step": "steps", "list": "steps",
    }
    raw = aliases.get(raw, raw)
    return raw if raw in INFOGRAPHIC_LAYOUTS else "steps"


def contain_pad_box(
    src_w: int, src_h: int, dst_w: int, dst_h: int,
) -> tuple[int, int, int, int]:
    """CSS object-fit: contain — scale to fit, letterbox the rest.

    Returns the destination paste box (x, y, w, h). Type-bearing creatives
    must use this, not cover-crop: Canva Magic Resize reflows, it does not
    slice a designed frame.
    """
    if src_w <= 0 or src_h <= 0 or dst_w <= 0 or dst_h <= 0:
        raise ValueError("all dimensions must be positive")
    src_ratio = src_w / src_h
    dst_ratio = dst_w / dst_h
    if src_ratio > dst_ratio:
        w = dst_w
        h = max(1, int(round(dst_w / src_ratio)))
        return 0, (dst_h - h) // 2, w, h
    h = dst_h
    w = max(1, int(round(dst_h * src_ratio)))
    return (dst_w - w) // 2, 0, w, h


def adapt_image_bytes(
    src_bytes: bytes,
    dst_w: int,
    dst_h: int,
    *,
    mode: str = "contain",
    pad_hex: str = "#0B0910",
) -> bytes:
    """Fit `src_bytes` to exactly dst_w x dst_h. PNG out.

    `contain` (default) letterboxes so headlines are not sliced off.
    `cover` is only for photographs with no designed type.
    """
    from PIL import Image, ImageColor

    im = Image.open(io.BytesIO(src_bytes)).convert("RGB")
    if (mode or "contain").strip().lower() == "cover":
        box = cover_crop_box(im.width, im.height, dst_w, dst_h)
        fitted = im.crop(box).resize((dst_w, dst_h), Image.LANCZOS)
    else:
        x, y, w, h = contain_pad_box(im.width, im.height, dst_w, dst_h)
        fitted = Image.new("RGB", (dst_w, dst_h), ImageColor.getrgb(pad_hex))
        fitted.paste(im.resize((w, h), Image.LANCZOS), (x, y))
    buf = io.BytesIO()
    fitted.save(buf, format="PNG")
    return buf.getvalue()


def composite_on_studio(cutout_bytes: bytes, hex_bg: str = "#F4F1EA") -> bytes:
    """Paste an RGBA cutout onto a flat studio colour. If no alpha, return as-is."""
    from PIL import Image, ImageColor

    im = Image.open(io.BytesIO(cutout_bytes)).convert("RGBA")
    if "A" not in im.getbands() or im.split()[-1].getextrema() == (255, 255):
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="PNG")
        return buf.getvalue()
    try:
        rgb = ImageColor.getrgb(hex_bg)
    except Exception:
        rgb = (244, 241, 234)
    canvas = Image.new("RGBA", im.size, rgb + (255,))
    canvas.alpha_composite(im)
    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()
