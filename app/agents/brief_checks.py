"""Detect whether user requests have enough detail to execute without clarifying."""

import re

# Sage (demand_gen_specialist) owns full pages end-to-end. Blake/Jordan/slides must never
# take these — a prompt alone does not stop wrong routing.
_LANDING_PAGE_MARKERS = (
    "landing page", "landingpage", "homepage", "home page", "lead-capture",
    "lead capture page", "squeeze page", "sales page", "opt-in page",
)
LANDING_PAGE_OWNER_ROLE = "demand_gen_specialist"
LANDING_PAGE_FORBIDDEN_ROLES = frozenset({
    "content_writer", "creative_designer", "presentation_specialist",
})

_PAGE_BUILD_RE = re.compile(
    r"\b(build|create|write|design|make)\b.{0,40}\b(a |the )?(web ?)?page\b",
    re.IGNORECASE,
)


def landing_page_request(task: str) -> bool:
    """True when the ask is for a real web page (not a carousel mock or slide deck)."""
    t = (task or "").strip().lower()
    if not t:
        return False
    # Mentions of "landing page" inside a blog/social ask are topics, not page builds.
    if any(k in t for k in (
        "blog post", "blog about", "article about", "social post",
        "linkedin post", "write about landing", "post about landing",
    )):
        return False
    if any(m in t for m in _LANDING_PAGE_MARKERS):
        return True
    return bool(_PAGE_BUILD_RE.search(t))


def correct_landing_page_role(role: str | None) -> str | None:
    """Rewrite a wrong landing-page owner to Sage; leave unrelated roles alone."""
    r = (role or "").strip().lower().replace("-", "_").replace(" ", "_")
    if r in LANDING_PAGE_FORBIDDEN_ROLES:
        return LANDING_PAGE_OWNER_ROLE
    return role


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
