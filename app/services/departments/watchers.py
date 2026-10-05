"""Plain checks of a department's own numbers. No model runs here.

A watcher reads rows and returns facts. It costs a query, so it can run every heartbeat;
what it returns decides whether anything more expensive happens at all. An empty answer
means nobody is woken.
"""
from __future__ import annotations

from datetime import datetime, timezone
from app.services.outreach.sales_work import internal_test, work_due, work_state

#: Statuses that mean the road has ended. Everything else is a lead somebody owes a move.
_CLOSED = frozenset({"won", "converted", "lost", "disqualified"})

STALE_PIPELINE = "SALES_PIPELINE_STALE"


def _moment(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def last_activity(lead: dict) -> datetime | None:
    """The last time anything happened on this lead: a touch, a stage move, or its arrival.

    The latest of the three, because each one alone misses a case - a lead that moved stage
    without a message, a lead nobody has touched since it came in.
    """
    moments = [m for m in (_moment(lead.get("last_touch_at")),
                           _moment(lead.get("stage_changed_at")),
                           _moment(lead.get("captured_at"))) if m]
    return max(moments) if moments else None


def quiet_leads(rows: list[dict], now: datetime, after_days: float) -> list[dict]:
    """Open leads with no activity for `after_days` or more - the facts, quietest first.

    Pure: rows in, facts out. A lead someone asked us not to contact is not stalled, it is
    finished, and is never returned.
    """
    out = []
    for lead in rows or []:
        if ((lead.get("status") or "new") in _CLOSED or lead.get("do_not_contact")
                or internal_test(lead) or not work_due(lead, now)):
            continue
        last = last_activity(lead)
        if not last:
            continue
        days = (now - last).total_seconds() / 86400
        if days < after_days:
            continue
        out.append(lead_facts(lead, now))
    out.sort(key=lambda f: -f["days_quiet"])
    return out


def lead_facts(lead: dict, now: datetime) -> dict:
    """One lead as the team is handed it - the same shape whether it stalled or is new."""
    last = last_activity(lead)
    trail = lead.get("pipeline") if isinstance(lead.get("pipeline"), list) else []
    return {
        "id": str(lead["id"]),
        "company": lead.get("company_name") or "",
        "domain": lead.get("target_domain") or "",
        "status": lead.get("status") or "new",
        "days_quiet": int((now - last).total_seconds() / 86400) if last else 0,
        "contact": lead.get("name") or "",
        "contact_title": lead.get("contact_title") or "",
        "email": lead.get("email") or "",
        "email_verified": lead.get("email_verified"),
        "source": lead.get("source") or "",
        "last_stage_by": (trail[-1].get("by") if trail and isinstance(trail[-1], dict) else ""),
        "notes": (lead.get("notes") or lead.get("message") or "")[:240],
        "sales_work": work_state(lead),
        "buyer_identity": (lead["qualification"].get("buyer_identity")
                           if isinstance(lead.get("qualification"), dict) else None),
    }


def stale_pipeline(company_id: str, now: datetime, after_days: float) -> list[dict]:
    from app.repositories.lead_repository import LeadRepository

    return quiet_leads(LeadRepository().list_for_company(company_id, limit=1000), now, after_days)
