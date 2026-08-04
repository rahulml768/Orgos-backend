"""Open a human requisition + hire-terms form without running Harper.

Harper was free-texting "please send location and comp" and never calling
open_requisition, so the form card never appeared. After the owner picks HUMAN,
this path is the whole turn.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from app.agents.hr.hire_terms_form import hire_terms_intake_action
from app.core.logger import get_logger
from app.services.hiring_service import HiringService

log = get_logger(__name__)


def is_human_hire_settled_task(task: str) -> bool:
    t = (task or "").lower()
    if "hiring terms confirmed" in t:
        return False
    if "the owner said:" not in t:
        return False
    after = t.split("the owner said:", 1)[1][:160]
    if any(x in after for x in ("native", "paid external", "paid_external", "ai agent")):
        return False
    return "human" in after


def _need_and_quote(task: str) -> tuple[str, str]:
    raw = (task or "").strip()
    if " - the owner said:" in raw:
        need, _, quote = raw.partition(" - the owner said:")
        return need.strip(), quote.strip()
    if "the owner said:" in raw.lower():
        idx = raw.lower().index("the owner said:")
        return raw[:idx].strip(" -"), raw[idx + len("the owner said:"):].strip()
    return raw, "Human"


def _title_from_need(need: str) -> str:
    t = (need or "").strip()
    low = t.lower()
    # "hire an seo analyst for my marketing team" → "SEO Analyst"
    m = re.search(
        r"(?:hire|hiring|recruit|add|bring on)\s+(?:an?\s+|the\s+)?(.+?)(?:\s+for\b|\s+to\b|$)",
        low, re.I,
    )
    role = (m.group(1) if m else t).strip(" .")
    role = re.sub(r"^(an?|the)\s+", "", role, flags=re.I)
    # Drop trailing "for my marketing team" leftovers if regex missed
    role = re.split(r"\s+for\s+", role, maxsplit=1)[0].strip()
    if not role or role.lower() in {"human", "someone", "person"}:
        return "New Hire"
    return " ".join(w.capitalize() if w.islower() else w for w in role.split())


def _target_dept_hint(need: str) -> str | None:
    low = (need or "").lower()
    for name in ("marketing", "engineering", "sales", "product", "finance", "ops", "operations"):
        if name in low:
            return name.title() if name != "ops" else "Operations"
    return None


def _dept_id_by_name(company_id: str, name: str | None) -> str | None:
    if not name:
        return None
    try:
        from app.db.client import supabase
        rows = (
            supabase.table("departments")
            .select("id,name")
            .eq("company_id", company_id)
            .execute()
            .data
            or []
        )
    except Exception as e:
        log.warning(f"hire bootstrap list departments failed: {e}")
        return None
    want = name.lower().strip()
    for d in rows:
        n = (d.get("name") or "").lower()
        if want == n:
            return d.get("id")
    for d in rows:
        n = (d.get("name") or "").lower()
        if want in n or n in want:
            return d.get("id")
    return None


def _hr_department_id(company_id: str) -> str | None:
    try:
        from app.db.client import supabase
        rows = (
            supabase.table("departments")
            .select("id,name")
            .eq("company_id", company_id)
            .execute()
            .data
            or []
        )
    except Exception:
        return None
    for d in rows:
        n = (d.get("name") or "").lower()
        if "hr" in n or "people" in n or "human resources" in n:
            return d.get("id")
    return None


def _reuse_open_human_req(company_id: str, title: str) -> dict | None:
    hs = HiringService()
    rows = hs.list_requisitions(company_id) or []
    title_l = title.lower()
    for r in rows:
        if (r.get("hire_type") or "") != "human":
            continue
        if HiringService.missing_human_terms(r) != ["location", "comp_band"] and \
           HiringService.missing_human_terms(r):
            # missing something else - still reusable if title matches and terms incomplete
            pass
        if not HiringService.missing_human_terms(r):
            continue
        rt = (r.get("title") or "").lower()
        if title_l in rt or rt in title_l or title_l.split()[0] in rt:
            return r
    return None


def bootstrap_human_hire(
    company_id: str,
    task: str,
    *,
    created_by: str = "Harper",
    hr_department_id: str | None = None,
) -> dict:
    """Open (or reuse) a human requisition and return the hire-terms form action."""
    need, quote = _need_and_quote(task)
    title = _title_from_need(need)
    # Prefer a clearer title when the need names marketing
    if "marketing" in need.lower() and "marketing" not in title.lower():
        title = f"{title} – Marketing"

    hs = HiringService()
    req = _reuse_open_human_req(company_id, title)
    if not req:
        target_id = _dept_id_by_name(company_id, _target_dept_hint(need))
        hr_id = hr_department_id or _hr_department_id(company_id)
        spec = {
            "mission": need[:400],
            "track_confirmed": {
                "hire_type": "human",
                "owner_said": (quote or "Human")[:600],
                "by": created_by,
                "at": datetime.now(timezone.utc).isoformat(),
            },
        }
        req = hs.open_requisition(
            company_id, title,
            hr_department_id=hr_id,
            target_department_id=target_id,
            role_spec=spec,
            hire_type="human",
            headcount=1,
            created_by=created_by,
        )
    if not req:
        return {
            "reply": (
                "I couldn't open the requisition just now. Please try again — "
                "we'll show the hiring-details form for location and compensation."
            ),
            "hire_terms_intake": None,
            "error": "open_requisition_failed",
        }

    intake = hire_terms_intake_action(req["id"], req.get("title") or title)
    reply = (
        f"Human track locked for **{req.get('title') or title}**. "
        "Fill the hiring-details form below (location + compensation required) — "
        "we won't invent either."
    )
    return {
        "reply": reply,
        "hire_terms_intake": intake,
        "requisition": req,
    }
