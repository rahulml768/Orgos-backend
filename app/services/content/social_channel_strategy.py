"""Shared channel briefs for copy and design; editorial defaults, not analytics."""

import re


def canonical_platform(value: str) -> str:
    raw = str(value or "").strip().lower().replace("_", " ")
    return {
        "x": "twitter", "x.com": "twitter", "x/twitter": "twitter",
        "twitter/x": "twitter", "twitter (x)": "twitter", "tweet": "twitter",
        "tweets": "twitter", "insta": "instagram", "ig": "instagram",
        "linkdin": "linkedin", "fb": "facebook",
    }.get(raw, raw)


def names_a_platform(value: str) -> bool:
    """Is this word one of the social platforms, under any name people write it by?"""
    return canonical_platform(value) in _CHANNELS or canonical_platform(value) in _OTHER_PLATFORMS


#: Platforms we write no channel brief for. Their names still mean something.
_OTHER_PLATFORMS = frozenset({"facebook", "tiktok", "reddit", "youtube", "threads", "pinterest"})

_CHANNELS = {
    "linkedin": (
        "LinkedIn: address the relevant professional/buyer in a work situation. Lead "
        "with a specific problem, decision or useful insight; explain the mechanism and "
        "business implication using verified evidence. End with a thoughtful question or "
        "relevant next step. Design should clarify a workflow, trade-off or useful "
        "takeaway; do not default to a logo and slogan."
    ),
    "instagram": (
        "Instagram: address the relevant person discovering the product visually. Lead "
        "with a recognisable situation or useful demonstration; let the picture/carousel "
        "carry the idea and the caption add context rather than repeat the graphic. "
        "Use a relevant save/share/comment or verified destination CTA. Never invent a "
        "link-in-bio destination or customer transformation. Design for a phone: one "
        "clear visual idea and readable, sparse text, not a compressed LinkedIn essay."
    ),
    "twitter": (
        "X/Twitter: address the relevant person scanning a conversation. Make one "
        "self-contained observation, practical tip or defensible point of view that invites "
        "a reply. Do not simply truncate LinkedIn copy or invent a trending topic. "
        "A visual should clarify that one point at a glance; text-only is valid when "
        "requested. Respect this account's actual character limit."
    ),
}


def channel_brief(platforms=None) -> str:
    wanted = list(dict.fromkeys(canonical_platform(p) for p in (platforms or _CHANNELS)))
    parts = [
        "CHANNEL STRATEGY: keep product facts consistent, but adapt the angle, opening, "
        "structure, CTA and visual treatment to each channel. Do not copy-paste one caption "
        "across channels. These are editorial starting points, not measured audience "
        "demographics: the company's stated audience and current brief override them. "
        "Never assume Instagram means young consumers or LinkedIn means executives. "
        "Before writing/designing, choose who this piece is for, which evidenced problem "
        "it addresses, how the product helps and which limitation must not be hidden."
    ]
    parts.extend(_CHANNELS[p] for p in wanted if p in _CHANNELS)
    return "\n".join(parts)


def duplicate_channel_posts(posts: list) -> list[int]:
    """Flag complete repeated captions across channels, not shared headlines."""
    seen = {}
    repeated = []
    for index, post in enumerate(posts):
        if not isinstance(post, dict):
            continue
        copy = re.sub(r"https?://\S+|#\w+", "", str(post.get("copy") or ""))
        key = " ".join(re.findall(r"\w+", copy.casefold()))
        platform = canonical_platform(post.get("platform"))
        if len(key) < 40 or not platform:
            continue
        if key in seen and seen[key] != platform:
            repeated.append(index)
        else:
            seen[key] = platform
    return repeated
