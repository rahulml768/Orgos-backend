"""SocialBee-style evergreen: category buckets that recycle copy already on file.

SocialBee's job is not a new caption. It is a library — educational, promo,
proof, culture — and a rotation so a post that already earned its keep goes
out again after a rest. Quinn had a calendar that invented next week's themes
and a queue that invented new copy. Neither looked at what we already had.
This module only classifies and schedules copy that exists (calendar body or
memory). Empty library → empty card, never six invented 'evergreen' posts.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from app.agents.marketing.best_times import hour_for, norm_platform, pack_for_company as times_pack

MIN_COPY = 40
MAX_PER_CATEGORY = 4
RECYCLE_AFTER_DAYS = 21
_PUBLISHED = frozenset({"published", "posted", "live"})
_SKIP_STATUS = frozenset({"cancelled"})
_SKIP_TITLES = frozenset({"content slot", "untitled"})

CATEGORIES = (
    "Educational",
    "Promotional",
    "Social proof",
    "Culture",
    "Engagement",
    "Curated",
)

_RULES = (
    ("Promotional", re.compile(
        r"\b(launch|offer|discount|demo|waitlist|sign[- ]?up|book a call|"
        r"pricing|sale|limited)\b", re.I)),
    ("Social proof", re.compile(
        r"\b(customer|testimonial|hired|case study|results?|love this|"
        r"they said)\b", re.I)),
    ("Educational", re.compile(
        r"\b(how to|why |tip|framework|guide|learn|what is|playbook)\b", re.I)),
    ("Culture", re.compile(
        r"\b(team|behind the scenes|we'?re hiring|culture|office|meet )\b", re.I)),
    ("Engagement", re.compile(
        r"\b(what do you think|poll|question for you|drop a|comment below|"
        r"agree\?)\b", re.I)),
)


def classify(copy: str) -> str:
    text = copy or ""
    for name, rx in _RULES:
        if rx.search(text):
            return name
    return "Curated"


def _parse_dt(raw) -> datetime | None:
    if not raw:
        return None
    if isinstance(raw, datetime):
        dt = raw
    else:
        try:
            dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _copy_of(item: dict) -> str:
    body = str(item.get("body") or item.get("copy") or item.get("content") or "").strip()
    title = str(item.get("title") or item.get("theme") or "").strip()
    if len(body) >= MIN_COPY:
        return body
    if title and title.lower() not in _SKIP_TITLES and len(title) >= MIN_COPY:
        return title
    return ""


def items_from_calendar(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for it in rows or []:
        if not isinstance(it, dict):
            continue
        if (it.get("status") or "").lower() in _SKIP_STATUS:
            continue
        if (it.get("content_type") or "post").lower() not in ("post", "", "other"):
            continue
        copy = _copy_of(it)
        if len(copy) < MIN_COPY:
            continue
        key = copy[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        st = (it.get("status") or "draft").lower()
        last = _parse_dt(it.get("published_at") if st in _PUBLISHED else it.get("scheduled_at"))
        meta = it.get("metadata") if isinstance(it.get("metadata"), dict) else {}
        out.append({
            "platform": norm_platform(it.get("platform") or "linkedin"),
            "copy": copy[:800],
            "source": "calendar",
            "status": st,
            "last_used": last,
            "needs_visual": (norm_platform(it.get("platform")) == "instagram"
                             and not (meta.get("asset_id") or meta.get("image_url"))),
        })
    return out


def items_from_memory(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        copy = str(r.get("content") or "").strip()
        if len(copy) < MIN_COPY or len(copy) > 2200:
            continue
        low = copy.lower()
        if any(k in low for k in ("calendar:", "hashtag strategy", "engagement playbook",
                                  "when to post")):
            continue
        key = copy[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        plat = "linkedin"
        if "instagram" in low:
            plat = "instagram"
        elif "twitter" in low or " on x" in low:
            plat = "twitter"
        out.append({
            "platform": plat,
            "copy": copy[:800],
            "source": "memory",
            "status": "draft",
            "last_used": None,
            "needs_visual": plat == "instagram",
        })
    return out


def _next_at(now: datetime, last_used: datetime | None, *,
             published: bool, hour: int, rest_days: int = RECYCLE_AFTER_DAYS,
             ) -> tuple[str, str]:
    """status + iso. Recycle only after the rest period; library posts go next."""
    days = max(1, int(rest_days or RECYCLE_AFTER_DAYS))
    if published and last_used:
        due = last_used + timedelta(days=days)
        if due > now:
            return "too_soon", due.astimezone(timezone.utc).isoformat()
        target = due if due > now else now + timedelta(days=1)
        kind = "recycle"
    else:
        target = now + timedelta(days=1)
        kind = "first_post"
    tz = target.tzinfo or timezone.utc
    h = max(0, min(23, int(hour)))
    target = target.astimezone(tz).replace(hour=h, minute=0, second=0, microsecond=0)
    if target <= now:
        target = target + timedelta(days=1)
    return kind, target.astimezone(timezone.utc).isoformat()


def pack_from_items(items: list[dict], *, now: datetime | None = None,
                    times: dict | None = None,
                    rest_days: int | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    days = RECYCLE_AFTER_DAYS if rest_days is None else max(1, int(rest_days))
    buckets: dict[str, list] = defaultdict(list)
    for it in items:
        copy = (it.get("copy") or "").strip()
        if len(copy) < MIN_COPY:
            continue
        cat = classify(copy)
        plat = it.get("platform") or "linkedin"
        hour, _ = hour_for(times, plat)
        last = it.get("last_used")
        if not isinstance(last, datetime):
            last = _parse_dt(last)
        published = (it.get("status") or "").lower() in _PUBLISHED
        kind, next_at = _next_at(
            now, last, published=published, hour=hour, rest_days=days)
        buckets[cat].append({
            "category": cat,
            "platform": plat,
            "copy": copy[:400],
            "source": it.get("source") or "library",
            "kind": kind,
            "next_at": next_at,
            "needs_visual": bool(it.get("needs_visual")),
        })

    categories = []
    total = 0
    for name in CATEGORIES:
        posts = buckets.get(name) or []
        if not posts:
            continue
        posts = posts[:MAX_PER_CATEGORY]
        total += len(posts)
        categories.append({
            "name": name,
            "count": len(posts),
            "recycle": sum(1 for p in posts if p["kind"] == "recycle"),
            "first_post": sum(1 for p in posts if p["kind"] == "first_post"),
            "too_soon": sum(1 for p in posts if p["kind"] == "too_soon"),
            "posts": posts,
        })
    return {
        "recycle_after_days": days,
        "empty": total == 0,
        "post_count": total,
        "categories": categories,
        "why": (
            "No evergreen copy on file — calendar posts and saved captions are empty. "
            "Adapt or write a post first; recycling invents nothing."
            if total == 0 else
            "Copy already on file, sorted into SocialBee-style categories. "
            "Recycle = posted and rested. First post = in the library, not yet live. "
            "Nothing was published from this pass."
        ),
    }


def load_library(company_id: str) -> list[dict]:
    rows: list[dict] = []
    try:
        from app.services.scheduling.calendar_service import CalendarService
        now = datetime.now(timezone.utc)
        start = (now - timedelta(days=180)).isoformat()
        end = (now + timedelta(days=40)).isoformat()
        svc = CalendarService()
        rows.extend(svc.list_range(company_id, start, end, content_type="post") or [])
        rows.extend(svc.list_range(company_id, start, end) or [])
    except Exception:
        pass
    items = items_from_calendar(rows)
    try:
        from app.repositories.memory_repository import MemoryRepository
        mem = MemoryRepository().search(
            company_id, "social posts LinkedIn Instagram caption copy", limit=8) or []
        have = {i["copy"][:80].lower() for i in items}
        for extra in items_from_memory(mem):
            if extra["copy"][:80].lower() not in have:
                items.append(extra)
                have.add(extra["copy"][:80].lower())
    except Exception:
        pass
    return items


def pack_for_company(company_id: str, rest_days: int | None = None) -> dict:
    items = load_library(company_id)
    times = times_pack(company_id)
    return pack_from_items(items, times=times, rest_days=rest_days)


def format_evergreen_card(pack: dict | None) -> str:
    pack = pack if isinstance(pack, dict) else {}
    lines = [
        "Evergreen library — nothing was posted from chat.",
        f"Rest period: {pack.get('recycle_after_days') or RECYCLE_AFTER_DAYS} days.",
        pack.get("why") or "",
        "",
    ]
    if pack.get("empty"):
        return "\n".join(lines).strip()
    for cat in pack.get("categories") or []:
        lines.append(
            f"{cat.get('name')} ({cat.get('count', 0)}) — "
            f"recycle {cat.get('recycle', 0)}, first post {cat.get('first_post', 0)}, "
            f"too soon {cat.get('too_soon', 0)}"
        )
        for p in cat.get("posts") or []:
            kind = p.get("kind") or ""
            plat = (p.get("platform") or "").title()
            snippet = (p.get("copy") or "").replace("\n", " ")[:80]
            note = " · visual still needed" if p.get("needs_visual") else ""
            lines.append(f"  [{kind}] {plat}: {snippet}{note}")
        lines.append("")
    return "\n".join(lines).strip()


def harvest_evergreen(result: dict | None) -> dict | None:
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
            pack = a.get("evergreen")
            if isinstance(pack, dict) and (
                pack.get("categories") is not None or pack.get("empty") is not None
            ):
                found = pack
                return
        for d in delegations or []:
            if isinstance(d, dict):
                walk(d.get("actions"), d.get("delegations"))

    walk(result.get("actions"), result.get("delegations"))
    return found


def evergreen_card_from_actions(actions: list) -> str | None:
    """Alex must not fill an empty library with invented evergreen posts."""
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        pack = a.get("evergreen")
        if isinstance(pack, dict) and (
            pack.get("categories") is not None or pack.get("empty") is not None
        ):
            return format_evergreen_card(pack)
    return None
