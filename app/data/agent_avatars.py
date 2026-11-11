"""
Canonical AI-agent → portrait slug. One source of truth for the face an agent wears in
the UI, so the frontend stops guessing from role strings.

Slugs match the image files in the frontend's /public/agents/*.webp. The backend never
serves the image - it only names WHICH one. Role keys are the values stored in
department_employees.role (see app/agents/registry.py).
"""
from __future__ import annotations

import hashlib

# role (department_employees.role) -> avatar slug
_ROLE_SLUG: dict[str, str] = {
    # Marketing
    "marketing_director": "taylor",
    "research_analyst": "morgan",
    "campaign_manager": "parker",
    # Kai, Logan and Sage are Parker's skills now (modules.ABSORBED): his face.
    "meta_ads_manager": "parker",
    "google_ads_manager": "parker",
    "seo_specialist": "reese",
    "demand_gen_specialist": "parker",
    "marketing_analyst": "noa",
    "content_writer": "blake",
    "brand_voice_specialist": "sterling",     # Sterling's skill now
    "brand_strategist": "sterling",
    "email_marketing_manager": "elliot",
    "account_manager": "avery",
    "social_media_manager": "quinn",
    "creative_designer": "jordan",
    "presentation_specialist": "jordan",     # Jordan's skill (decks) - modules.ABSORBED
    # Marketing channel teams: a lead per family, then the people who report to them.
    "social_lead": "sasha",
    "linkedin_specialist": "lena",
    "twitter_specialist": "theo",
    "instagram_specialist": "ivy",
    "reddit_specialist": "riley",
    "seo_lead": "sienna",
    "technical_seo_specialist": "tess",
    "keyword_seo_specialist": "kit",
    "geo_specialist": "gia",
    "content_lead": "cora",
    "longform_writer": "wren",
    "copywriter": "cody",
    # Sales
    "sales_director": "sales-dana",
    "sales_development_rep": "sales-jordan",
    "sdr": "sales-jordan",
    "outreach_specialist": "sales-casey",
    "account_executive": "sales-morgan",
    "sales_analyst": "sales-sam",
    # HR & People
    "hr_director": "hr-harper",
    "talent_acquisition_specialist": "hr-quinn",
    "screening_specialist": "hr-noa",
    "interview_specialist": "hr-reese",
    "people_ops_specialist": "hr-devin",
    "onboarding_specialist": "hr-skylar",
}


def _norm(s: str | None) -> str:
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


# Match forgivingly ("Content Writer", "content-writer", "content_writer" all land).
_BY_NORM: dict[str, str] = {_norm(k): v for k, v in _ROLE_SLUG.items()}

# Faces for an agent whose role isn't in the map - a renamed or newly-invented specialist.
# Picked deterministically so the SAME agent always wears the SAME face: a stable portrait
# reads better than a broken image or a bare monogram, and it never flickers between loads.
_POOL: list[str] = sorted(set(_ROLE_SLUG.values()))


def staff_first_names() -> set[str]:
    """The first names our own AI staff answer to, lowercased.

    Used to tell a mention of OUR Reese from a mention of somebody else's. The roster is the
    reason this can be answered at all: our agents are DECLARED - they exist in this file
    with a role and a department before anyone says their name - whereas a person in the
    inbox is DISCOVERED, and the only thing known about them is what arrived in a message.

    That two of our own already collide ("reese" is the SEO specialist and, as "hr-reese",
    the interview specialist) is the point rather than an oversight: a first name has never
    identified anybody, not even inside one company. It is a label to show, and the caller
    must not treat a hit here as identity - only as a reason NOT to let an outside mention
    write onto a colleague's card.
    """
    names = set()
    for slug in _ROLE_SLUG.values():
        # "hr-reese" and "sales-jordan" carry a department prefix; the human-facing name is
        # the last segment, which is what a founder or a client would ever type.
        names.add(slug.rsplit("-", 1)[-1].strip().lower())
    return {n for n in names if n}


def avatar_slug(role: str | None = None, name: str | None = None) -> str | None:
    """The portrait slug for an AI agent. Known role → its canonical face; otherwise a
    deterministic pick keyed on the agent's identity. None only when we have nothing to
    key on (caller then shows initials)."""
    key = _norm(role)
    if key in _BY_NORM:
        return _BY_NORM[key]
    seed = (name or role or "").strip().lower()
    if not seed:
        return None
    idx = int(hashlib.md5(seed.encode()).hexdigest(), 16) % len(_POOL)
    return _POOL[idx]
