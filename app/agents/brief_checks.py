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


#: Words that, in someone's ROLE or FIELD, mean making pictures is their craft. Read from
#: role/field only and never the system prompt: almost every marketing persona calls itself
#: "creative" or "visual" somewhere in its prose, and reading the prompt handed a drawing
#: tool to the brand-voice writer and the ads manager. What a job is TITLED is the honest
#: signal.
IMAGE_CAP_KEYWORDS = (
    "design", "graphic", "visual", "creative", "illustrat",
    "presentation", "slide", "deck", "artist",
)

_VISUAL_WORDS = (
    "image", "images", "graphic", "graphics", "visual", "visuals", "picture",
    "photo", "illustration", "creative", "carousel", "banner", "thumbnail",
    "infographic", "mockup", "cutout", "product shot",
)

_TEXT_ONLY_MARKERS = (
    "text only", "text-only", "just text", "no image", "no images",
    "no media", "no graphic", "no graphics", "caption only", "words only",
)


def wholly_text_only(text: str) -> bool:
    """A no-image marker that covers the WHOLE request, not one part of it.

    "3 posts - 1 with image and 2 other are with no images" contains "no images", and
    every check that saw the marker called the whole pack text-only: no designer was
    assigned and the one image asked for was never made. The marker is taken out and the
    rest is read again; if a picture is still asked for, the request is mixed.
    """
    t = (text or "").lower()
    if not any(m in t for m in _TEXT_ONLY_MARKERS):
        return False
    rest = t
    for m in sorted(_TEXT_ONLY_MARKERS, key=len, reverse=True):
        rest = rest.replace(m, " ")
    return not (any(w in rest for w in _VISUAL_WORDS) or re.search(r"\bpics?\b", rest))


def visual_requested(task: str) -> bool:
    """True when the founder asked to be given something to LOOK at."""
    t = (task or "").lower()
    if wholly_text_only(t):
        return False
    if any(w in t for w in _VISUAL_WORDS):
        return True
    # Founders say "pic", not "picture". Substring "pic" would match topic/typical/pick.
    return bool(re.search(r"\bpics?\b", t))

_IG_VISUAL_RE = re.compile(
    r"\b(instagram|instgram|insta|\big\b|reel|reels|story|stories)\b",
    re.IGNORECASE,
)
_POST_ACTION_RE = re.compile(
    r"\b(post|reel|story|caption|create|make|draft|write|banao|banado|bana|daalo|daal)\b",
    re.IGNORECASE,
)


# Whether the post being talked about ALREADY EXISTS. Read off the determiner rather than
# a list of verbs, because the verbs are the part that varies without limit ("adapt",
# "reshape", "roll out", "push", "turn into a carousel") while the grammar does not: naming
# a thing with "our", "this" or "the" points at one that is already there, and "a"/"an"
# or a bare noun introduces one that is not. That difference decides who owns the work -
# writing copy is Blake's, and reshaping copy that exists is Quinn's - so reading it off
# structure keeps the check from going stale every time somebody phrases the request a new
# way.
_EXISTING_POST_RE = re.compile(
    r"\b(our|my|the|this|that|these|those|its|their|yesterday'?s?|today'?s?|"
    r"last|existing)\b[^.?!]{0,50}?"
    r"\b(post|posts|reel|story|caption|announcement|copy|draft|content(?!\s+(?:writer|creator)\b))\b",
    re.IGNORECASE,
)
_LISTEN_ON_POST_RE = re.compile(
    r"\b(comment|comments|mention|mentions|reply|replies|crisis|monitor|sweep)\b",
    re.IGNORECASE,
)
_NAMED_PLATFORM_RE = re.compile(
    r"\b(instagram|instgram|insta|linkedin|linkdin|facebook|twitter|tiktok)\b",
    re.IGNORECASE,
)


def refers_to_existing_copy(task: str) -> bool:
    """True when the request points at copy that already exists, rather than asking for new."""
    t = task or ""
    if _EXISTING_POST_RE.search(t):
        return True
    # "comments under yesterday's LinkedIn post" never says our/the, but the post is live.
    return bool(_LISTEN_ON_POST_RE.search(t) and _NAMED_PLATFORM_RE.search(t))


def platform_post_implies_visual(task: str) -> bool:
    """Instagram feed/reel/story cannot be text-only — a designer is required.

    Measured: 'create an Instagram post for Zavorik' went to Quinn alone; she asked
    Blake for copy as her deliverable and Jordan never ran. LinkedIn can be text-only;
    Instagram cannot publish without a visual.
    """
    t = (task or "").strip().lower()
    if not t or wholly_text_only(t):
        return False
    return bool(_IG_VISUAL_RE.search(t) and _POST_ACTION_RE.search(t))


#: A founder saying "make 3 posts" is a complete brief. Requiring them to name
#: LinkedIn, invent three topics, and describe each picture made the product into
#: ChatGPT with extra seats — they were doing the director's job and then paying
#: for the director. Pack = produce posts, and either they asked for more than one
#: or they named no network (so the team picks).
_PACK_PRODUCE_RE = re.compile(
    r"\b(make|create|draft|write|prepare|need|provide|give|want|generate|get|"
    r"banao|banado|bana|chahiye)\b"
    r".{0,60}\b(\d+\s+)?(social\s+)?posts?\b"
    r"|"
    r"\b(\d+\s+)?(social\s+)?posts?\b.{0,40}"
    r"\b(banao|banado|bana|chahiye|bana\s+do|bana\s+dena)\b",
    re.IGNORECASE | re.DOTALL,
)
_PACK_SKIP = (
    "job post", "job posting", "blog post", "guest post", "landing",
    "comment", "comments", "reply", "replies", "monitor", "crisis",
    "strategy", "calendar", "analytics", "cadence", "hashtag",
)
_WORD_COUNTS = {
    "a": 1, "an": 1, "one": 1, "ek": 1,
    "two": 2, "do": 2,
    "three": 3, "teen": 3,
    "four": 4, "char": 4,
    "five": 5, "paanch": 5, "panch": 5,
}
_CONSUMER_MARKERS = (
    "dtc", "d2c", "consumer", "retail", "fashion", "food", "beauty",
    "ecommerce", "e-commerce", "instagram-first",
)


def requested_post_count(task: str) -> int:
    """How many posts the founder asked for. Plural with no number is a pack of 3."""
    t = (task or "").strip().lower()
    if not t:
        return 1
    # A pack described by its parts: "1 with image and 2 other are with no images" is
    # three posts, though the founder wrote "post". Two or more "N with/without ..."
    # counts are added up.
    parts = re.findall(
        r"\b(\d+|one|two|three|four|five|ek|do|teen)\s+(?:other\s+|more\s+|of them\s+|"
        r"posts?\s+)?(?:are\s+|is\s+)?(?:with|without|having)\b", t)
    if len(parts) >= 2:
        total = sum(int(p) if p.isdigit() else _WORD_COUNTS.get(p, 0) for p in parts)
        if total >= 2:
            return max(1, min(total, 8))
    # Up to two words between the number and "posts": "2 linkedin posts" and "3 short
    # social posts" name a count as plainly as "2 posts" does. Read as needing the number
    # right before the noun, "make 2 linkedin posts" fell through to the plural default
    # and became a pack of three.
    m = re.search(r"\b(\d+)\s+(?:[a-z]+\s+){0,2}posts?\b", t)
    if m:
        return max(1, min(int(m.group(1)), 8))
    m = re.search(
        r"\b(a|an|one|ek|two|do|three|teen|four|char|five|paanch|panch)\s+"
        r"(?:[a-z]+\s+){0,2}posts?\b",
        t,
    )
    if m:
        return _WORD_COUNTS.get(m.group(1), 1)
    if re.search(r"\bposts\b", t):
        return 3
    return 1


def social_pack_request(task: str) -> bool:
    """True when 'make 3 posts' / 'posts banao' is the job, not a shot list.

    A single named-platform write ('Write a LinkedIn post about our launch') is
    already a specified brief. A pack is the case where the team still has to
    invent channels, angles, or both.
    """
    t = (task or "").strip().lower()
    if not t or any(x in t for x in _PACK_SKIP):
        return False
    if not _PACK_PRODUCE_RE.search(t):
        return False
    if requested_post_count(t) >= 2:
        return True
    return not bool(_NAMED_PLATFORM_RE.search(t))


def default_social_platforms(profile: dict | None = None) -> list[str]:
    """When the founder did not name a network, the director still has to pick.

    B2B / unspecified → LinkedIn + X. Consumer / D2C → Instagram + LinkedIn.
    """
    blob = " ".join(
        str((profile or {}).get(k) or "")
        for k in (
            "company_category", "company_positioning", "target_audience",
            "core_worldview",
        )
    ).lower()
    if any(w in blob for w in _CONSUMER_MARKERS):
        return ["Instagram", "LinkedIn"]
    return ["LinkedIn", "Twitter"]


def asked_to_publish(task: str) -> bool:
    t = (task or "").lower()
    if any(m in t for m in (
        "do not publish", "don't publish", "do not try to publish",
        "i will post", "i'll post", "i will post them", "post them myself",
        "draft only", "don't schedule", "do not schedule",
    )):
        return False
    return any(m in t for m in (
        "publish", "schedule", "post it", "post them", "daal do",
        "daal dena", "go live",
    ))


def can_make_images(node: dict | None) -> bool:
    """Whether this agent row can actually produce an image.

    The same precedence EmployeeAgent._has_capability uses, deliberately: an explicit
    non-empty capability list wins, and an EMPTY list means the persona generator never
    filled the field in - not "forbidden everything".

    Shared rather than duplicated because the router and the agent must never disagree.
    If the router believed someone could draw when they cannot, it would hand them the
    whole request and the founder would get a post with no picture - which is exactly the
    bug this exists to stop.
    """
    if not node:
        return False
    explicit = node.get("capabilities")
    if isinstance(explicit, (list, tuple)) and explicit:
        return "image_generation" in explicit
    blob = " ".join(str(node.get(k) or "") for k in ("role", "field")).lower()
    return any(kw in blob for kw in IMAGE_CAP_KEYWORDS)


def vague_visual_request(task: str) -> bool:
    """True when an image/graphic request lacks subject or use-case."""
    t = (task or "").strip().lower()
    if wholly_text_only(t):
        return False
    # A social pack is the designer's job to invent, not a question back to the founder.
    if social_pack_request(t):
        return False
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
