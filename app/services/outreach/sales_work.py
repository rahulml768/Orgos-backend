"""Shared Sales work state; business stages remain evidence of actual progress."""
from datetime import datetime, timedelta, timezone


def internal_test(lead: dict) -> bool:
    return "self-test:" in str(lead.get("source_detail") or "").lower()


def business_leads(rows: list[dict]) -> list[dict]:
    return [row for row in rows if not internal_test(row)]


def work_state(lead: dict) -> dict:
    qualification = lead.get("qualification")
    work = qualification.get("sales_work") if isinstance(qualification, dict) else None
    return work if isinstance(work, dict) else {}


def moment(value) -> datetime | None:
    try:
        date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return date if date.tzinfo else date.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def work_due(lead: dict, now: datetime) -> bool:
    due = moment(work_state(lead).get("next_review_at"))
    return not due or now >= due


def queue_priority(lead: dict) -> datetime:
    return (moment(work_state(lead).get("reviewed_at"))
            or datetime.min.replace(tzinfo=timezone.utc))


def save_work(repo, company_id: str, lead: dict, *, state: str, owner: str,
              reason: str, now: datetime) -> dict:
    """Persist who owes the next move without changing qualification or pipeline stage."""
    old = work_state(lead)
    attempts = int(old.get("contact_attempts") or 0) + (state == "contact_missing")
    days = (min(7, 2 ** min(max(attempts - 1, 0), 3)) if state == "contact_missing"
            else 7 if state == "fit_deferred" else 1)
    work = {"state": state, "owner": owner, "reason": str(reason)[:500],
            "reviewed_at": now.isoformat(), "contact_attempts": attempts,
            "next_review_at": None if state == "contacted" else
                              (now + timedelta(days=days)).isoformat()}
    qualification = lead.get("qualification")
    qualification = dict(qualification) if isinstance(qualification, dict) else {}
    qualification["sales_work"] = work
    if not repo.update(str(lead["id"]), company_id, {"qualification": qualification}):
        raise RuntimeError(f"Could not save Sales work for lead {lead['id']}")
    lead["qualification"] = qualification
    return work
