"""This week's AI visibility, as measured facts the marketing planner can turn into work."""
from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

_GAPS = 5


def for_planner(company_id: str, repo=None) -> str:
    """A short block for the weekly marketing plan; "" when nothing has been measured."""
    try:
        if repo is None:
            from app.services.ai_visibility.repository import VisibilityRepository
            repo = VisibilityRepository()
        scans = repo.history(company_id, 2)
    except Exception as e:                       # before migration 156, or a read that failed
        log.debug(f"ai visibility context unavailable: {e}")
        return ""
    if not scans or scans[0].get("score") is None:
        return ""
    now, before = scans[0], (scans[1] if len(scans) > 1 else None)
    trend = ""
    if before and before.get("score") is not None and set(before.get("questions") or []) == set(now.get("questions") or []):
        trend = f" (last week {float(before['score']):g}%)"
    lines = [f"AI ANSWER ENGINES - measured {now.get('week_start')}: the company is named or cited in "
             f"{float(now['score']):g}% of answers to the buyer questions asked every week{trend}."]
    gaps = (now.get("gaps") or [])[:_GAPS]
    if gaps:
        lines.append("Questions where the engines name competitors and not the company:")
        lines += [f"- \"{g['question']}\" - named instead: {', '.join(g.get('competitors_named') or [])}" for g in gaps]
        lines.append("A page on the company's own site that answers one of these, in what the company says "
                     "about itself, is work the team can do with nothing connected.")
    actions = [a.get("do") for a in ((now.get("insights") or {}).get("actions") or [])[:3] if a.get("do")]
    if actions:
        lines.append("Pages worth writing for them:\n" + "\n".join(f"- {a}" for a in actions))
    return "\n".join(lines)
