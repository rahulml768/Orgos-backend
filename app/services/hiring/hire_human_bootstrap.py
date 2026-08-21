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
from app.services.hiring.hiring_service import HiringService

log = get_logger(__name__)


def is_human_hire_settled_task(task: str) -> bool:
    """True when HR should open the hire-details form this turn (not LLM-dump).

    Alex often rewrites the delegate task and drops 'the owner said: Human', e.g.
    'Hire a human SEO Analyst for Marketing…'. That used to fall through to Harper's
    LLM, which invented scope_role + market research and asked for location in prose.
    """
    t = (task or "").lower()
    if not t.strip():
        return False
    if "hiring terms confirmed" in t:
        return False

    # Explicit owner quote wins.
    if "the owner said:" in t:
        after = t.split("the owner said:", 1)[1][:160]
        if any(x in after for x in ("native", "paid external", "paid_external", "ai agent")):
            return False
        return "human" in after

    stripped = " ".join(t.split())
    if stripped in ("human", "a human", "hire a human", "human hire"):
        return True

    # Native / paid tracks — never treat as human form.
    if any(x in t for x in (
        "native ai", "native agent", "paid external", "paid_external",
        "external agent", "hire_type=agent", "hire_type=paid",
    )):
        return False

    # Alex-rewritten human hire tasks (no owner-said suffix).
    hireish = any(k in t for k in (
        "hire", "hiring", "recruit", "requisition", "job listing", "job post",
        "headcount", "seo analyst", "talent",
    ))
    if not hireish:
        return False
    if "human" in t or "hire_type=human" in t or "track=human" in t:
        return True
    return False


def is_human_track_chip(message: str, history: list | None = None) -> bool:
    """User tapped/typed Human after Alex asked human vs native vs paid."""
    low = " ".join((message or "").lower().split())
    if low not in ("human", "a human", "hire a human", "human hire"):
        return False
    for h in reversed((history or [])[-8:]):
        if h.get("role") != "assistant":
            continue
        c = (h.get("content") or "").lower()
        if "should this be a human" in c:
            return True
        if "human" in c and "native" in c and ("paid" in c or "external" in c):
            return True
        if "human" in c and "ai agent" in c:
            return True
    # Chip with no matching history still means human when that's the whole message.
    return True


def reconstruct_human_hire_task(message: str, history: list | None = None) -> str:
    """Recover the role need when the user only answered 'Human'."""
    need = ""
    bare = {
        "human", "a human", "hire a human", "human hire",
        "native", "native ai", "native ai agent", "ai agent",
        "paid", "paid external", "paid external agent",
    }
    for h in reversed(history or []):
        if h.get("role") != "user":
            continue
        content = (h.get("content") or "").strip()
        if not content or content.lower() in bare:
            continue
        need = content
        break
    if not need:
        need = (message or "").strip() or "New hire"
    if "the owner said:" not in need.lower():
        need = f"{need} - the owner said: Human"
    return need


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
    """Reuse an incomplete same-title opening so we don't spawn parallel forms."""
    hs = HiringService()
    key = HiringService.role_match_key(title)
    closed = {"closed", "cancelled", "filled"}
    for r in hs.list_requisitions(company_id) or []:
        if (r.get("hire_type") or "") != "human":
            continue
        if (r.get("status") or "") in closed:
            continue
        if HiringService.role_match_key(r.get("title") or "") != key:
            continue
        if HiringService.missing_human_terms(r):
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
    existing = None
    key = HiringService.role_match_key(title)
    for r in hs.list_requisitions(company_id) or []:
        if r.get("id") == req.get("id"):
            continue
        if (r.get("hire_type") or "") != "human":
            continue
        if (r.get("status") or "") in {"closed", "cancelled", "filled"}:
            continue
        if HiringService.role_match_key(r.get("title") or "") != key:
            continue
        if not HiringService.missing_human_terms(r):
            existing = r
            break
    if existing:
        terms = HiringService.owner_terms(existing)
        loc = terms.get("location") or existing.get("location") or "locked location"
        sen = terms.get("seniority") or "locked seniority"
        hc = existing.get("headcount") or 1
        reply = (
            f"Human track locked for **{req.get('title') or title}**. "
            f"Note: you already have an open hire for this role "
            f"({loc}, {sen}, headcount **{hc}**). "
            "Submit the **same** location + seniority in the form below and we'll "
            "add a seat on that listing (no new careers URL). "
            "A different location or seniority keeps this as a separate role."
        )
    else:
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
