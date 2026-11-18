"""The brand onboarding read off the founder's site, put in front of them to confirm.

Signup sets three things about the brand without asking anyone: the strategy (category,
positioning, the primary message - BrandStrategist), the look (logo, colours, type -
CreativeDesigner's site capture) and, once Marketing is installed, the voice guide
(BrandVoiceSpecialist). Every writer and the designer read all three on every piece of
work. The strategy's own note says "refine with the founder if they steer otherwise", and
nothing ever showed it to them - so a miscategorised company found out from its first
week of copy.

This is the "Looks right / Edit" step. It reads the three stored artefacts as they are,
and writes edits back INTO them - the same memory rows the agents already read - so a
correction takes effect on the next thing written, with nothing new for any writer to
learn to look at.

WHAT THE FOUNDER SET STAYS SET. Each edited field is recorded in `founder_set`, and the
two writers that rebuild these artefacts from scratch (a strategy re-run, a 21-day site
re-read) carry those fields forward instead of overwriting them with what the site says.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

PROFILE_TYPE = "brand_profile"
VISUAL_TYPE = "brand_visual"
# The voice guide is kept and read in app.services.company.brand_voice.

#: Editable strategy fields: the name the screen uses -> the path in the stored profile.
STRATEGY_FIELDS: dict[str, tuple[str, ...]] = {
    "category": ("company_category",),
    "positioning": ("company_positioning",),
    "primary_message": ("messaging_hierarchy", "primary_message"),
    "worldview": ("core_worldview",),
    "audience": ("target_audience",),
}

_HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
MAX_COLORS = 8
MAX_VOICE_RULES = 12


class BrandNotReady(Exception):
    """Asked to edit or confirm something onboarding has not written yet."""


# ── reading ──────────────────────────────────────────────────────────────────

def _memory():
    from app.repositories.memory_repository import MemoryRepository
    return MemoryRepository()


def _latest(company_id: str, memory_type: str, limit: int = 1) -> list[dict]:
    try:
        return _memory().get_by_type(company_id, memory_type, limit=limit) or []
    except Exception as e:
        log.debug(f"{memory_type} unreadable for {company_id}: {e}")
        return []


def _json_in(raw: str) -> dict:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def load_profile(company_id: str) -> dict:
    rows = _latest(company_id, PROFILE_TYPE)
    return _json_in(rows[0].get("content") or "") if rows else {}


def load_identity(company_id: str) -> dict:
    rows = _latest(company_id, VISUAL_TYPE)
    return _json_in(rows[0].get("content") or "") if rows else {}


def _get_path(d: dict, path: tuple[str, ...]):
    for key in path:
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


def _set_path(d: dict, path: tuple[str, ...], value) -> None:
    for key in path[:-1]:
        if not isinstance(d.get(key), dict):
            d[key] = {}
        d = d[key]
    d[path[-1]] = value


def load_voice(company_id: str) -> list[dict]:
    from app.services.company import brand_voice
    return brand_voice.rules(_memory(), company_id)


def _logo_path(company_id: str):
    try:
        from app.services.company.brand_logo_service import logo_path, restore_founder_logo
        p = restore_founder_logo(company_id) or logo_path(company_id)
        return p if p.exists() else None
    except Exception:
        return None


def logo_file(company_id: str):
    """The captured logo on disk, or None."""
    return _logo_path(company_id)


def get(company_id: str) -> dict:
    """Everything the confirm screen shows, read from where the agents read it."""
    from app.services.company import brand_voice
    profile = load_profile(company_id)
    ident = load_identity(company_id)
    voice = load_voice(company_id)
    review = profile.get("founder_review") or {}
    logo = _logo_path(company_id)

    strategy = {name: _get_path(profile, path) or ([] if name == "audience" else "")
                for name, path in STRATEGY_FIELDS.items()}
    strategy["audience"] = [str(a) for a in (strategy["audience"] or [])][:6]
    strategy["category_is_not"] = [
        str(x.get("category") or "") for x in (profile.get("category_is_not") or [])
        if isinstance(x, dict) and x.get("category")][:3]

    colors = [{"hex": c.get("hex"), "use": c.get("use") or "", "name": c.get("name") or ""}
              for c in (ident.get("colors") or [])
              if isinstance(c, dict) and c.get("hex")]
    typography = [t.get("font") or t.get("name") for t in (ident.get("typography") or [])
                  if isinstance(t, dict) and (t.get("font") or t.get("name"))]

    have = {"strategy": bool(profile), "visuals": bool(ident), "voice": bool(voice)}
    if all(have.values()):
        status = "ready"
    elif any(have.values()):
        status = "partial"
    else:
        status = "working"

    return {
        "status": status,
        "has": have,
        "confirmed": bool(review.get("confirmed_at")),
        "confirmed_at": review.get("confirmed_at"),
        "founder_set": sorted((profile.get("founder_set") or {}).keys())
                       + sorted(f"visuals.{k}" for k in (ident.get("founder_set") or [])),
        "strategy": strategy,
        "visuals": {
            "logo_url": "/api/v1/onboarding/brand/logo" if logo else None,
            # "founder" once they uploaded one - the screen labels it, and the site capture
            # leaves it alone from then on.
            "logo_source": ("founder" if "logo" in (ident.get("founder_set") or [])
                            else "site" if logo else None),
            "colors": colors,
            "typography": typography,
            "imagery_style": ident.get("imagery_style") or "",
            "terms": [str(t) for t in (ident.get("terms") or [])][:12],
        },
        "voice": voice,
        # Optional: one line said three ways, and the one the founder picked as sounding like them.
        "voice_samples": brand_voice.samples(_memory(), company_id),
        "voice_pick": brand_voice.founder(_memory(), company_id).get("pick"),
    }


# ── writing ──────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _replace(company_id: str, memory_type: str, *, title: str | None,
             content: str) -> bool:
    """Write the new row, THEN remove the old ones - newest-first readers see the edit
    the moment it lands, and a failed write leaves the old version in place."""
    repo = _memory()
    old = [r["id"] for r in _latest(company_id, memory_type, limit=20) if r.get("id")]
    row = repo.save(company_id, memory_type, title=title, content=content,
                    source="founder", permanent=True)
    if not row:
        return False
    repo.delete_ids([i for i in old if i != row.get("id")])
    return True


def _save_profile(company_id: str, profile: dict) -> bool:
    return _replace(company_id, PROFILE_TYPE, title="Brand profile",
                    content="Brand profile: " + json.dumps(profile, ensure_ascii=False))


def _save_identity(company_id: str, ident: dict) -> bool:
    return _replace(company_id, VISUAL_TYPE, title=None,
                    content="Brand visual identity (edited by the founder)\n"
                            + json.dumps(ident, ensure_ascii=False))


def clean_colors(colors: list) -> list[dict]:
    out = []
    for c in colors or []:
        c = c if isinstance(c, dict) else {"hex": c}
        m = _HEX.match(str(c.get("hex") or "").strip())
        if not m:
            raise ValueError(f"'{c.get('hex')}' is not a colour - use a hex code like #4F46E5.")
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        out.append({"name": str(c.get("name") or "").strip()[:40],
                    "hex": "#" + h.upper(),
                    "use": str(c.get("use") or "").strip()[:40]})
    if not out:
        raise ValueError("Keep at least one colour - an empty palette reads as none set.")
    if len(out) > MAX_COLORS:
        raise ValueError(f"Keep it to {MAX_COLORS} colours or fewer.")
    return out


def make_voice_samples(company_id: str) -> dict:
    """Write the three lines the founder may pick from, once - kept, so the screen shows the same three
    each time. Returns the fresh `get()`."""
    from app.services.company import brand_voice
    if not brand_voice.samples(_memory(), company_id):
        if not brand_voice.latest(_memory(), company_id):
            raise BrandNotReady("Your voice guide is still being written - give it a minute.")
        import uuid
        from app.agents.marketing.brand_voice_specialist import BrandVoiceSpecialist
        skylar = BrandVoiceSpecialist(company_id, {
            "id": str(uuid.uuid4()), "role": "brand_voice_specialist", "name": "Skylar",
            "department_id": None, "system_prompt": "", "field": "brand voice"})
        made = skylar.voice_samples()
        if not made or not brand_voice.save_samples(_memory(), company_id, made):
            raise ValueError("Could not write the sample lines - try again in a moment.")
    return get(company_id)


def _record_pick(company_id: str, pick: dict | None) -> None:
    from app.services.company import brand_voice
    if pick is not None:
        line = " ".join(str(pick.get("line") or "").split())
        offered = {s["line"]: s for s in brand_voice.samples(_memory(), company_id)}
        if line not in offered:
            raise ValueError("Pick one of the three lines shown.")
        pick = offered[line]
    if not brand_voice.record_pick(_memory(), company_id, pick, name=_company_name(company_id)):
        raise ValueError("Could not save your pick - try again in a moment.")
    if pick:
        # The pick is in the guide now, as its first rule; the rest is rewritten around it after.
        from app.services.company.onboarding_service import OnboardingService
        OnboardingService._kickoff_brand_voice(company_id, force=True)


def update(company_id: str, changes: dict) -> dict:
    """Apply the founder's edits and/or confirmation. Returns the fresh `get()`.

    Raises ValueError for input that cannot be stored as given, BrandNotReady when asked
    to edit something onboarding has not written yet.
    """
    changes = changes or {}
    strategy = {k: v for k, v in (changes.get("strategy") or {}).items()
                if k in STRATEGY_FIELDS and v is not None}
    colors = changes.get("colors")
    voice = changes.get("voice")
    confirm = bool(changes.get("confirm"))
    picking = "voice_pick" in changes

    profile = load_profile(company_id)
    if (strategy or confirm) and not profile:
        # Editing a strategy that does not exist yet would create one holding only the
        # founder's single field - and the onboarding strategist skips any company that
        # already has a positioning, so the rest of it would never be written.
        raise BrandNotReady("Your brand strategy is still being written from your site - "
                            "give it a minute and try again.")

    if strategy:
        founder_set = dict(profile.get("founder_set") or {})
        for name, value in strategy.items():
            if name == "audience":
                value = [" ".join(str(a).split())[:120] for a in (value or [])
                         if str(a).strip()][:6]
            else:
                value = " ".join(str(value).split())[:600]
            if not value:
                continue
            _set_path(profile, STRATEGY_FIELDS[name], value)
            founder_set[name] = value
        profile["founder_set"] = founder_set

    if confirm:
        profile["founder_review"] = {"confirmed_at": _now()}

    if (strategy or confirm) and not _save_profile(company_id, profile):
        raise ValueError("Could not save the brand strategy - try again in a moment.")

    if colors is not None:
        cleaned = clean_colors(colors)
        ident = load_identity(company_id)
        ident["colors"] = cleaned
        ident["founder_set"] = sorted(set(ident.get("founder_set") or []) | {"colors"})
        if not _save_identity(company_id, ident):
            raise ValueError("Could not save the colours - try again in a moment.")

    if voice is not None:
        rules = [{k: " ".join(str(r.get(k) or "").split())[:300]
                  for k in ("dimension", "guideline", "say", "never")}
                 for r in voice if isinstance(r, dict)]
        rules = [r for r in rules if r["dimension"] and r["guideline"]][:MAX_VOICE_RULES]
        if not rules:
            raise ValueError("Each voice rule needs a name and a guideline.")
        from app.services.company import brand_voice
        # What they changed is remembered, so the guide written again from the site keeps it.
        if not brand_voice.record_edit(_memory(), company_id, rules, name=_company_name(company_id)):
            raise ValueError("Could not save the voice guide - try again in a moment.")

    if picking:
        _record_pick(company_id, changes.get("voice_pick"))

    log.info(f"brand review[{company_id[:8]}]: strategy={sorted(strategy)} "
             f"colors={colors is not None} voice={voice is not None} pick={picking} confirm={confirm}")
    return get(company_id)


def carry_founder_edits(profile: dict, existing: dict | None) -> dict:
    """A regenerated strategy, with what the founder set put back on top.

    Called by BrandStrategist before it saves: a re-run rebuilds the profile from the site,
    and without this a founder's corrected category would quietly revert to the one they
    corrected.
    """
    existing = existing or {}
    founder_set = existing.get("founder_set") or {}
    if not founder_set and not existing.get("founder_review"):
        return profile
    out = dict(profile)
    for name, value in founder_set.items():
        if name in STRATEGY_FIELDS and value:
            _set_path(out, STRATEGY_FIELDS[name], value)
    if founder_set:
        out["founder_set"] = founder_set
    if existing.get("founder_review"):
        out["founder_review"] = existing["founder_review"]
    return out


def _company_name(company_id: str) -> str:
    from app.db.client import supabase
    try:
        row = (supabase.table("companies").select("name")
               .eq("id", company_id).maybe_single().execute())
        return str(((row.data if row else None) or {}).get("name") or "")
    except Exception:
        return ""
