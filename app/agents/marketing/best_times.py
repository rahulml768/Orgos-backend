"""Buffer-style best time: measured from our posts, or unknown — never fake 10am.

The publishing calendar and posting queue asked a model for `date_slot` /
`scheduled_at`. It filled Tuesday 10:00. Calendar ingest then defaulted any
dateless row to 10:00 UTC. That is the opposite of Buffer: they only name a
peak when the account has data, and they say they do not know when it does
not. We do not have follower-online APIs, so the only honest measurement is
when THIS company actually published. Thin history, or a pile of identical
10:00 stamps from the old default, is unknown. Plan slots still exist so a
week can be laid out — they are labelled unmeasured, and they are not 10:00.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

MIN_POSTS = 5
PLAN_HOUR = 9  # local. 10:00 is the number the old default invented.
_PUBLISHED = frozenset({"published", "posted", "live"})
_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_PLAN = {
    "linkedin": [("Tue", PLAN_HOUR), ("Thu", PLAN_HOUR)],
    "instagram": [("Mon", PLAN_HOUR), ("Wed", PLAN_HOUR), ("Fri", PLAN_HOUR)],
    "facebook": [("Tue", PLAN_HOUR), ("Thu", PLAN_HOUR)],
    "twitter": [("Mon", PLAN_HOUR), ("Wed", PLAN_HOUR), ("Fri", PLAN_HOUR)],
}

_FAKE_PEAK_RE = re.compile(
    r"\b(10\s*:\s*00|10\s*am|10am|best time(?:s)? (?:is|are)|peak (?:time|hour))\b",
    re.IGNORECASE,
)


def looks_like_cadence_only(task: str) -> bool:
    """'What's our cadence / best time' is the card, not a four-week spreadsheet."""
    t = (task or "").lower()
    if any(k in t for k in ("calendar", "hafte ka", "week plan", "hafte ke liye",
                            "next week", "agle hafte")):
        return False
    return any(k in t for k in (
        "cadence", "best time", "best-time", "kab post", "when to post",
        "when should we post", "posting time", "kis time", "what time should",
    ))


def norm_platform(raw: str | None) -> str:
    p = (raw or "social").strip().lower().replace("/", " ").split()[0]
    if p in ("x", "twitter"):
        return "twitter"
    if p in ("ig", "insta"):
        return "instagram"
    if p in ("fb", "meta"):
        return "facebook"
    if p in ("li", "linkedin"):
        return "linkedin"
    return p or "social"


def _zoneinfo(name: str | None):
    if not name:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _parse_dt(raw) -> datetime | None:
    if not raw:
        return None
    if isinstance(raw, datetime):
        dt = raw
    else:
        text = str(raw).strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _looks_like_defaulted(hours: list[int]) -> bool:
    """A column of identical hours is the old 10:00 ingest, not a peak."""
    if len(hours) < MIN_POSTS:
        return True
    top, n = Counter(hours).most_common(1)[0]
    return (n / len(hours)) >= 0.8 and top in (10, 0)


def published_hours(items: list[dict], *, tz) -> dict[str, list[tuple[int, int]]]:
    """platform -> [(weekday 0-6, hour)] from posts that actually went out."""
    by: dict[str, list[tuple[int, int]]] = {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        st = (it.get("status") or "").lower()
        if st not in _PUBLISHED:
            continue
        dt = _parse_dt(it.get("published_at") or it.get("scheduled_at"))
        if not dt:
            continue
        local = dt.astimezone(tz)
        plat = norm_platform(it.get("platform"))
        by.setdefault(plat, []).append((local.weekday(), local.hour))
    return by


def _plan_for(platform: str) -> list[dict]:
    rows = _PLAN.get(norm_platform(platform), [("Tue", PLAN_HOUR), ("Thu", PLAN_HOUR)])
    return [{"weekday": d, "hour": h, "label": "unmeasured plan"} for d, h in rows]


def pack_for_company(company_id: str, platforms: list[str] | None = None) -> dict:
    """Honest per-platform times. Never claims an audience peak we cannot see."""
    from app.services.company.company_clock import company_timezone, local_now
    from app.services.scheduling.calendar_service import CalendarService

    zone = company_timezone(company_id) or "UTC"
    tz = _zoneinfo(zone)
    now = local_now(company_id)
    start = (now - timedelta(days=90)).astimezone(timezone.utc).isoformat()
    end = now.astimezone(timezone.utc).isoformat()
    items: list[dict] = []
    try:
        items = CalendarService().list_range(
            company_id, start, end, content_type="post",
            include_drafts_without_date=False,
        ) or []
    except Exception:
        items = []
    hours = published_hours(items, tz=tz)
    wanted = [norm_platform(p) for p in (platforms or ["linkedin", "instagram"]) if p]
    if not wanted:
        wanted = ["linkedin", "instagram"]
    seen: set[str] = set()
    rows: list[dict] = []
    for plat in wanted:
        if plat in seen:
            continue
        seen.add(plat)
        samples = hours.get(plat) or []
        hour_list = [h for _, h in samples]
        if len(samples) >= MIN_POSTS and not _looks_like_defaulted(hour_list):
            top = Counter(samples).most_common(3)
            slots = [{
                "weekday": _DAY_NAMES[wd],
                "hour": hr,
                "count": n,
                "label": f"{n} published posts",
            } for (wd, hr), n in top]
            rows.append({
                "platform": plat,
                "basis": "our_posts",
                "posts_measured": len(samples),
                "slots": slots,
                "plan": [],
                "why": (
                    f"{len(samples)} published posts on file in the last 90 days. "
                    "These are when WE posted, not when followers were online — "
                    "we do not have that API."
                ),
            })
        else:
            n = len(samples)
            if n and _looks_like_defaulted(hour_list):
                why = (
                    f"{n} published rows sit on the same clock hour (the old "
                    "default). That is not a measured peak."
                )
            elif n:
                why = (
                    f"Only {n} published post(s) on file — need {MIN_POSTS} "
                    "before naming a peak."
                )
            else:
                why = "No published posts on file in the last 90 days."
            rows.append({
                "platform": plat,
                "basis": "unknown",
                "posts_measured": n,
                "slots": [],
                "plan": _plan_for(plat),
                "why": why + " Plan slots below are unmeasured, not a best time.",
            })
    return {
        "timezone": zone,
        "card_only": False,
        "platforms": rows,
    }


def hour_for(pack: dict | None, platform: str) -> tuple[int, str]:
    """Hour to stamp on a slot, plus basis. Unknown → 9, never 10."""
    plat = norm_platform(platform)
    for row in (pack or {}).get("platforms") or []:
        if norm_platform(row.get("platform")) != plat:
            continue
        if row.get("basis") == "our_posts":
            for s in row.get("slots") or []:
                try:
                    return int(s.get("hour")), "our_posts"
                except (TypeError, ValueError):
                    continue
        for s in row.get("plan") or []:
            try:
                return int(s.get("hour") or PLAN_HOUR), "unknown"
            except (TypeError, ValueError):
                continue
    return PLAN_HOUR, "unknown"


def _date_from_slot(slot: dict, base: datetime, tz) -> datetime:
    """Keep the day the model chose; replace the clock."""
    raw = slot.get("scheduled_at") or ""
    dt = _parse_dt(raw) if raw else None
    if dt:
        return dt.astimezone(tz)
    for key in ("date_slot", "day"):
        text = str(slot.get(key) or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}", text):
            try:
                d = datetime.fromisoformat(text[:10])
                return d.replace(tzinfo=tz)
            except ValueError:
                pass
    week = slot.get("week")
    try:
        w = max(1, int(week or 1))
    except (TypeError, ValueError):
        w = 1
    day_key = str(slot.get("date_slot") or slot.get("day") or "tue").lower().split()[0][:3]
    weekday = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}.get(day_key, 1)
    local_base = base.astimezone(tz)
    monday = (local_base - timedelta(days=local_base.weekday())).replace(
        hour=PLAN_HOUR, minute=0, second=0, microsecond=0)
    return monday + timedelta(weeks=w - 1, days=weekday)


def stamp_slots(slots: list | None, pack: dict, *, company_id: str = "") -> list:
    """Overwrite invented clock times. Keeps themes; kills fake 10am."""
    from app.services.company.company_clock import local_now

    tz = _zoneinfo((pack or {}).get("timezone"))
    try:
        base = local_now(company_id) if company_id else datetime.now(tz)
    except Exception:
        base = datetime.now(tz)
    out: list[dict] = []
    for slot in (slots or []):
        if not isinstance(slot, dict):
            continue
        row = dict(slot)
        plat = row.get("platform") or "linkedin"
        hour, basis = hour_for(pack, plat)
        local = _date_from_slot(row, base, tz).replace(
            hour=hour, minute=0, second=0, microsecond=0)
        row["hour"] = hour
        row["time_basis"] = basis
        row["scheduled_at"] = local.astimezone(timezone.utc).isoformat()
        day = _DAY_NAMES[local.weekday()]
        tag = f"{day} {hour:02d}:00"
        if basis == "unknown":
            tag += " (unmeasured plan)"
        else:
            tag += " (from our posts)"
        row["date_slot"] = tag
        out.append(row)
    return out


def asap_iso(company_id: str, platform: str) -> tuple[str, str]:
    """Tomorrow at the honest hour — not 10:00 UTC."""
    pack = pack_for_company(company_id, [platform])
    hour, basis = hour_for(pack, platform)
    from app.services.company.company_clock import local_now
    now = local_now(company_id)
    target = (now + timedelta(days=1)).replace(
        hour=hour, minute=0, second=0, microsecond=0)
    return target.astimezone(timezone.utc).isoformat(), basis


def format_best_times_card(pack: dict | None) -> str:
    pack = pack if isinstance(pack, dict) else {}
    zone = pack.get("timezone") or "UTC"
    lines = [
        f"When to post — {zone}.",
        "Measured = when we actually published. Unknown = not a peak. "
        "Unmeasured plan slots are not a best time.",
        "",
    ]
    for row in pack.get("platforms") or []:
        plat = (row.get("platform") or "social").title()
        basis = row.get("basis") or "unknown"
        lines.append(f"{plat} — {basis.replace('_', ' ')}")
        if row.get("why"):
            lines.append(f"  {row['why']}")
        for s in row.get("slots") or []:
            lines.append(
                f"  {s.get('weekday')} {int(s.get('hour') or 0):02d}:00 "
                f"({s.get('label') or 'measured'})"
            )
        for s in row.get("plan") or []:
            lines.append(
                f"  {s.get('weekday')} {int(s.get('hour') or PLAN_HOUR):02d}:00 "
                f"— {s.get('label') or 'unmeasured plan'}"
            )
        lines.append("")
    return "\n".join(lines).strip()


def harvest_best_times(result: dict | None) -> dict | None:
    if not isinstance(result, dict):
        return None
    found: dict | None = None

    def walk(actions, delegations) -> None:
        nonlocal found
        if found is not None:
            return
        for a in actions or []:
            if not isinstance(a, dict):
                continue
            pack = a.get("best_times")
            if isinstance(pack, dict) and pack.get("platforms") is not None:
                found = pack
                return
        for d in delegations or []:
            if isinstance(d, dict):
                walk(d.get("actions"), d.get("delegations"))

    walk(result.get("actions"), result.get("delegations"))
    return found


def best_times_card_from_actions(actions: list) -> str | None:
    """Alex must not rewrite unknown into 'Tuesday 10am is best for LinkedIn'."""
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        pack = a.get("best_times")
        if not isinstance(pack, dict) or pack.get("platforms") is None:
            continue
        if pack.get("card_only"):
            return format_best_times_card(pack)
    return None


def has_fake_peak(text: str) -> bool:
    return bool(_FAKE_PEAK_RE.search(text or ""))
