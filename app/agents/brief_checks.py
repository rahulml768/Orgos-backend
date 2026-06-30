"""Detect whether user requests have enough detail to execute without clarifying."""


def vague_visual_request(task: str) -> bool:
    """True when an image/graphic request lacks subject or use-case."""
    t = (task or "").strip().lower()
    if not any(k in t for k in (
        "image", "graphic", "visual", "picture", "illustration",
        "photo", "banner", "thumbnail", "artwork",
    )):
        return False

    detail_markers = (
        " for ", " about ", " showing ", " with ", " of a", " of the", " of my",
        "depict", "featuring", "linkedin", "instagram", "facebook", "twitter",
        "blog", "header", "ad creative", "carousel", "brand", "product",
        "launch", "team", "office", "logo", "hero", "cover",
    )
    if any(m in t for m in detail_markers) and len(t.split()) >= 7:
        return False

    bare_phrases = (
        "create an ai image", "create a image", "make an image", "generate an image",
        "ai image for me", "image for me", "create image", "make image", "generate image",
        "create an image", "make me an image", "ai image",
    )
    if any(b in t for b in bare_phrases):
        return True
    return len(t.split()) <= 9
