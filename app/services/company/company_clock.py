"""What time it is where a company is - the one place that answers it.

Every scheduled thing in this product asked the server what time it was. On Render that is
UTC, so "run the morning briefing at 08:00" delivered a founder in Asia/Kolkata their
morning check-in at half past one in the afternoon. The job ran perfectly and arrived at
the wrong end of the day, which for a morning briefing is indistinguishable from broken.

Two rules, both the same rule the rest of this codebase follows:

  * **The zone is recorded, never inferred.** Not from the phone number, not from the
    address, not from where the requests come from. A company that has not said gets UTC
    and the settings screen offers its own zone as a suggestion to confirm.
  * **One answer per company.** The hiring hours already record a zone; a second, separate
    company zone that could disagree with it would send interviews and briefings to
    different days. This reads the company field first and falls back to the hiring one,
    so there is a single answer even while only one of them is filled in.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

_UTC = timezone.utc


def company_timezone(company_id: str, *, company: dict | None = None) -> str | None:
    """The IANA zone this company works in, or None if nobody has recorded one."""
    if company and (company.get("timezone") or "").strip():
        return company["timezone"].strip()
    try:
        row = (supabase.table("companies").select("timezone")
               .eq("id", company_id).maybe_single().execute())
        zone = ((row.data if row else None) or {}).get("timezone")
        if (zone or "").strip():
            return zone.strip()
    except Exception as e:
        log.info(f"company timezone lookup failed for {company_id}: {e}")
    # The interview hours are the other place a zone gets recorded. Reading it here means
    # a company that set up scheduling does not have to answer the same question twice.
    try:
        row = (supabase.table("hiring_scheduling").select("timezone")
               .eq("company_id", company_id).maybe_single().execute())
        zone = ((row.data if row else None) or {}).get("timezone")
        return zone.strip() if (zone or "").strip() else None
    except Exception:
        return None


def local_now(company_id: str, *, company: dict | None = None) -> datetime:
    """Now, where this company is. UTC when nobody has said - never a guess."""
    zone = company_timezone(company_id, company=company)
    if not zone:
        return datetime.now(_UTC)
    try:
        return datetime.now(ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError):
        log.warning(f"company {company_id} has an unresolvable timezone '{zone}'")
        return datetime.now(_UTC)


def is_past_local_hour(company_id: str, hour: int, *, company: dict | None = None) -> bool:
    """Has the company's own day reached this hour yet?

    "Past", not "equal to": a deploy or a restart during the briefing hour used to cost
    that day's briefing entirely, with nothing in the logs saying so. The per-day marker
    each job keeps is what stops a later tick from sending it twice.
    """
    return local_now(company_id, company=company).hour >= hour


def local_date(company_id: str, *, company: dict | None = None) -> str:
    """Today's date where the company is - the key a once-a-day job dedupes on.

    Using the server's date here is the same bug one layer down: a job that ran at 23:00
    IST would mark itself against the following UTC day and then run again in the morning.
    """
    return local_now(company_id, company=company).strftime("%Y-%m-%d")


def created_on_local_day(company_id: str, *, company: dict | None = None) -> bool:
    """Was this company made today, where it is?

    A "morning" briefing for a company created after that morning's hour went out within minutes
    of signup - at night, labelled morning. Its first one belongs to the next morning.
    """
    raw = str((company or {}).get("created_at") or "")
    if not raw:
        return False
    try:
        born = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    now = local_now(company_id, company=company)
    return born.astimezone(now.tzinfo).strftime("%Y-%m-%d") == now.strftime("%Y-%m-%d")
