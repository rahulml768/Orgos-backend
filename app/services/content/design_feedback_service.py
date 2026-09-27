"""
What this founder approved and turned down, for the designer to learn from.

A wrapper around an image model makes the hundredth picture exactly as it made the first.
The designer here gets to learn: every image the founder approves or rejects with a post is
recorded against what that image WAS - its idea, its headline, how it was made - and the
next brief reads them. A founder who keeps approving product-screen canvases and turning
down abstract ones should stop being offered abstract ones, without having to say so.

Recorded from the decision the founder already makes (approving or rejecting the post the
image rides on), so learning costs them nothing extra.
"""

from __future__ import annotations

import json

from app.core.logger import get_logger

log = get_logger(__name__)

MEMORY_TYPE = "design_feedback"
_KEEP = 12


def _asset_ids(payload: dict) -> list[str]:
    """Every image this approval carried, wherever the payload keeps it."""
    ids: list[str] = []
    sources = [payload, payload.get("edited_inputs") or {}]
    for src in sources:
        if not isinstance(src, dict):
            continue
        if src.get("asset_id"):
            ids.append(str(src["asset_id"]))
        for key in ("posts", "variants"):
            for p in (src.get(key) or []):
                if isinstance(p, dict) and p.get("asset_id"):
                    ids.append(str(p["asset_id"]))
    return list(dict.fromkeys(i.strip() for i in ids if i.strip()))


def record_from_approval(company_id: str, approval: dict, verdict: str,
                         reason: str | None = None) -> int:
    """Remember each image on an approved or rejected approval. Never raises."""
    try:
        ids = _asset_ids(dict(approval.get("payload") or {}))
        if not ids:
            return 0
        from app.services.content.asset_generation_service import AssetGenerationService
        from app.repositories.memory_repository import MemoryRepository
        assets = AssetGenerationService()
        mem = MemoryRepository()
        n = 0
        for aid in ids:
            a = assets.get_asset(aid) or {}
            if a.get("company_id") != company_id:
                continue
            entry = {
                "verdict": verdict,
                "headline": str(a.get("prompt") or "")[:160],
                "idea": str(a.get("full_prompt") or "").replace("designed canvas / ", "")[:240],
                "made_as": str(a.get("style") or ""),
                "platform": str(a.get("platform") or ""),
                "reason": (reason or "").strip()[:300],
            }
            mem.save(company_id=company_id, memory_type=MEMORY_TYPE,
                     title=f"Design {verdict}", content=json.dumps(entry),
                     source="approval_decision")
            n += 1
        _trim(company_id)
        if n:
            log.info(f"design feedback: {n} image(s) {verdict} for {company_id}")
        return n
    except Exception as e:
        log.warning(f"design feedback not recorded: {e}")
        return 0


def _trim(company_id: str) -> None:
    """Keep the recent ones - taste moves, and an old verdict should not outvote a new one."""
    try:
        from app.repositories.memory_repository import MemoryRepository
        mem = MemoryRepository()
        rows = mem.get_by_type(company_id, MEMORY_TYPE, limit=100) or []
        for r in rows[_KEEP:]:
            if r.get("id"):
                mem.delete(r["id"])
    except Exception:
        pass


def recent(company_id: str) -> list[dict]:
    try:
        from app.repositories.memory_repository import MemoryRepository
        rows = MemoryRepository().get_by_type(company_id, MEMORY_TYPE, limit=_KEEP) or []
    except Exception:
        return []
    out = []
    for r in rows:
        raw = r.get("content") or ""
        i = raw.find("{")
        try:
            d = json.loads(raw[i:]) if i >= 0 else {}
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("verdict"):
            out.append(d)
    return out


def prompt_block(company_id: str) -> str:
    """The founder's recent verdicts, for the designer's brief. Empty with no history."""
    rows = recent(company_id)
    if not rows:
        return ""

    def line(d: dict) -> str:
        bits = [f'"{d.get("headline")}"' if d.get("headline") else "",
                d.get("idea") or "", f"({d.get('made_as')})" if d.get("made_as") else ""]
        s = " - ".join(b for b in bits if b)
        return s + (f" | their reason: {d['reason']}" if d.get("reason") else "")

    liked = [line(d) for d in rows if d.get("verdict") == "approved"][:5]
    disliked = [line(d) for d in rows if d.get("verdict") == "rejected"][:5]
    parts = ["WHAT THIS FOUNDER HAS DECIDED ON YOUR PAST IMAGES - their taste, learned from "
             "what they approved and turned down. Lean toward what they approved and away "
             "from what they rejected; a reason they gave outranks everything else here. "
             "Learn the pattern, never copy an old design."]
    if liked:
        parts.append("APPROVED:\n" + "\n".join(f"- {x}" for x in liked))
    if disliked:
        parts.append("TURNED DOWN:\n" + "\n".join(f"- {x}" for x in disliked))
    return "\n".join(parts)
