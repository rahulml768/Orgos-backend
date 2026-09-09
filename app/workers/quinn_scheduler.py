"""
Quinn Scheduler — Helper to configure post schedules and monitor targets.

Use this module to:
  - Add/remove time slots when Quinn should auto-post (e.g. 9am, 1pm, 6pm IST)
  - Add/remove competitor handles or keywords to monitor
  - Enable/disable draft mode per slot

This is called from the API (future endpoint) or the admin dashboard.
For now, use setup_default_schedule() to seed sensible defaults.
"""

from __future__ import annotations

from datetime import datetime, timezone


def _db():
    from app.db.client import supabase
    return supabase


# IST → UTC offset: IST = UTC+5:30
# So 9am IST  = 3:30 UTC  → hour=3,  minute=30
#    1pm IST  = 7:30 UTC  → hour=7,  minute=30
#    6pm IST  = 12:30 UTC → hour=12, minute=30
#    9pm IST  = 15:30 UTC → hour=15, minute=30

IST_SLOTS = [
    # (hour_utc, minute_utc, label)
    (3,  30, "9:00 AM IST"),
    (7,  30, "1:00 PM IST"),
    (12, 30, "6:00 PM IST"),
]


def setup_default_schedule(
    company_id: str,
    platforms: list[str] | None = None,
    draft_mode: bool = True,
) -> list[dict]:
    """
    Seed the default 3-slot daily schedule for a company.

    Args:
        company_id: OrgOs company UUID
        platforms:  List of platforms to schedule. Default: LinkedIn, Instagram,
                    Facebook, Twitter.
        draft_mode: If True, all posts need founder approval before going live.
                    Set False only for companies that want full auto-posting.

    Returns:
        List of created schedule rows.
    """
    if platforms is None:
        platforms = ["linkedin", "instagram", "facebook", "twitter"]

    sb = _db()
    created = []

    for platform in platforms:
        for hour_utc, minute_utc, label in IST_SLOTS:
            try:
                row = {
                    "company_id":      company_id,
                    "platform":        platform,
                    "slot_hour_utc":   hour_utc,
                    "slot_minute_utc": minute_utc,
                    "is_active":       True,
                    "draft_mode":      draft_mode,
                }
                result = sb.table("quinn_post_schedule").upsert(
                    row,
                    on_conflict="company_id,platform,slot_hour_utc,slot_minute_utc",
                ).execute()
                if result.data:
                    created.append(result.data[0])
                    print(f"  ✅ {platform} @ {label} (draft={draft_mode})")
            except Exception as exc:
                print(f"  ❌ Failed to add {platform} @ {label}: {exc}")

    return created


def add_monitor_target(
    company_id: str,
    handle: str | None = None,
    keyword: str | None = None,
    platform: str = "twitter",
    monitor_type: str = "competitor",
) -> dict | None:
    """
    Add a competitor handle or keyword for Quinn to monitor.

    Args:
        company_id:   OrgOs company UUID
        handle:       Twitter @handle to watch (without @)
        keyword:      Keyword/phrase to watch (alternative to handle)
        platform:     'linkedin' | 'instagram' | 'facebook' | 'twitter'
        monitor_type: 'competitor' | 'keyword' | 'mention'

    Returns:
        Created row dict or None on failure.
    """
    if not handle and not keyword:
        raise ValueError("Provide either handle or keyword")

    try:
        row = {
            "company_id":   company_id,
            "platform":     platform,
            "handle":       handle,
            "keyword":      keyword,
            "monitor_type": monitor_type,
            "is_active":    True,
        }
        result = _db().table("quinn_monitor_targets").insert(row).execute()
        if result.data:
            print(f"  ✅ Monitoring {'@' + handle if handle else repr(keyword)} on {platform}")
            return result.data[0]
    except Exception as exc:
        print(f"  ❌ add_monitor_target failed: {exc}")
    return None


def remove_monitor_target(target_id: str) -> bool:
    """Deactivate a monitor target (soft delete)."""
    try:
        _db().table("quinn_monitor_targets").update(
            {"is_active": False}
        ).eq("id", target_id).execute()
        return True
    except Exception as exc:
        print(f"  ❌ remove_monitor_target failed: {exc}")
        return False


def list_schedules(company_id: str) -> list[dict]:
    """List all active post schedule slots for a company."""
    try:
        return (_db().table("quinn_post_schedule")
                     .select("*")
                     .eq("company_id", company_id)
                     .eq("is_active", True)
                     .order("slot_hour_utc")
                     .execute().data) or []
    except Exception as exc:
        print(f"  ❌ list_schedules failed: {exc}")
        return []


def list_monitor_targets(company_id: str) -> list[dict]:
    """List all active monitor targets for a company."""
    try:
        return (_db().table("quinn_monitor_targets")
                     .select("*")
                     .eq("company_id", company_id)
                     .eq("is_active", True)
                     .execute().data) or []
    except Exception as exc:
        print(f"  ❌ list_monitor_targets failed: {exc}")
        return []


def worker_status(company_id: str) -> dict:
    """
    Get Quinn worker status for a company.
    Returns last heartbeat time + any error messages.
    """
    try:
        rows = (_db().table("quinn_worker_heartbeat")
                     .select("*")
                     .eq("company_id", company_id)
                     .limit(1)
                     .execute().data) or []
        if not rows:
            return {"status": "never_started", "last_seen_at": None, "error_msg": None}
        row = rows[0]
        last = row.get("last_seen_at")
        if last:
            from datetime import datetime
            last_dt = datetime.fromisoformat(last)
            now = datetime.now(timezone.utc)
            age_mins = (now - last_dt).total_seconds() / 60
            status = "healthy" if age_mins < 10 else "stale"
        else:
            status = "unknown"
        return {
            "status":         status,
            "last_seen_at":   last,
            "worker_version": row.get("worker_version"),
            "error_msg":      row.get("error_msg"),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)}
