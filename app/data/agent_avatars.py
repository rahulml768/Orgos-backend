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
    "meta_ads_manager": "kai",
    "google_ads_manager": "logan",
    "seo_specialist": "reese",
    "demand_gen_specialist": "sage",
    "marketing_analyst": "noa",
    "content_writer": "blake",
    "brand_voice_specialist": "skylar",
    "brand_strategist": "sterling",
    "email_marketing_manager": "elliot",
    "account_manager": "avery",
    "social_media_manager": "quinn",
    "creative_designer": "jordan",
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
