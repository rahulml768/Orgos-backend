"""
Marketing calendar - content slots (posts, emails, campaigns) with draft / scheduled / published.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app.repositories.calendar_repository import CalendarRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_VALID_STATUS = frozenset({"draft", "scheduled", "published", "cancelled"})
# 'event' is a real meeting - an interview, a call - rather than something to be
# published. It was missing, so every interview slot the hiring pipeline booked was
# stored as 'other' and counted as content in anything that reads this calendar.
_VALID_TYPES = frozenset({"post", "email", "campaign", "blog", "event", "other"})

# Rows that stand for something in a provider's calendar. Passed through rather than
# dropped: without them a synced meeting has no identity over there, and the next push
# creates a second copy of a meeting that already exists.
_EXTERNAL_FIELDS = (
    "external_source", "external_id", "external_calendar_id", "external_link",
    "external_hangout_link", "external_updated_at", "external_synced_at",
)
_WEEKDAY = {
    "mon": 0, "monday": 0, "tue": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
    "thu": 3, "thursday": 3, "fri": 4, "friday": 4, "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
_PLATFORM_MAP = {
    "linkedin": "linkedin", "instagram": "instagram", "facebook": "facebook",
    "twitter": "twitter", "x": "twitter", "tiktok": "tiktok", "email": "email",
    "mailchimp": "email", "blog": "blog", "meta": "meta", "google": "google",
}


class CalendarService:

    def __init__(self) -> None:
        self._repo = CalendarRepository()

    def list_range(
        self,
        company_id: str,
        start: str,
        end: str,
        *,
        status: str | None = None,
        content_type: str | None = None,
        include_drafts_without_date: bool = True,
    ) -> list[dict]:
        items = self._repo.list_range(company_id, start, end, status=status, content_type=content_type)
        if include_drafts_without_date and not status:
            drafts = self._repo.list_unscheduled_drafts(company_id)
            seen = {i["id"] for i in items}
            for d in drafts:
                if d["id"] not in seen:
                    items.append(d)
        return items

    def get_item(self, company_id: str, item_id: str) -> dict | None:
        return self._repo.get_item(item_id, company_id)

    def create_item(self, company_id: str, data: dict) -> dict:
        record = self._normalize_record(company_id, data)
        row = self._repo.create_item(record)
        if not row:
            raise ValueError("Could not create calendar item")
        return row

    def update_item(self, company_id: str, item_id: str, data: dict) -> dict:
        patch: dict = {}
        for key in (
            "title", "content_type", "platform", "status", "scheduled_at",
            "published_at", "body", "author_name", "author_role", "metadata", "approval_id",
            *_EXTERNAL_FIELDS,
        ):
            if key in data and data[key] is not None:
                patch[key] = data[key]
        if "status" in patch and patch["status"] not in _VALID_STATUS:
            raise ValueError(f"Invalid status: {patch['status']}")
        if patch.get("status") == "published" and not patch.get("published_at"):
            patch["published_at"] = datetime.now(timezone.utc).isoformat()
        row = self._repo.update_item(item_id, company_id, patch)
        if not row:
            raise ValueError("Calendar item not found")
        return row

    def delete_item(self, company_id: str, item_id: str) -> None:
        if not self._repo.delete_item(item_id, company_id):
            raise ValueError("Calendar item not found")

    def ingest_agent_slots(
        self,
        company_id: str,
        department_id: str | None,
        slots: list[dict],
        *,
        author_name: str,
        author_role: str,
        default_status: str = "draft",
        base_date: datetime | None = None,
    ) -> list[dict]:
        """Persist LLM-generated calendar rows from Blake / Quinn tools."""
        created: list[dict] = []
        base = base_date or datetime.now(timezone.utc)
        for slot in slots:
            try:
                record = self._slot_to_record(
                    company_id, department_id, slot,
                    author_name=author_name, author_role=author_role,
                    default_status=default_status, base=base,
                )
                row = self._repo.create_item(record)
                if row:
                    created.append(row)
            except Exception as e:
                log.warning(f"calendar ingest slot skipped: {e}")
        return created

    def _normalize_record(self, company_id: str, data: dict) -> dict:
        status = (data.get("status") or "draft").lower()
        if status not in _VALID_STATUS:
            status = "draft"
        ctype = (data.get("content_type") or "post").lower()
        if ctype not in _VALID_TYPES:
            ctype = "other"
        platform = self._norm_platform(data.get("platform") or data.get("channel"))
        return {
            "company_id": company_id,
            "department_id": data.get("department_id"),
            "title": (data.get("title") or "Untitled").strip()[:500],
            "content_type": ctype,
            "platform": platform,
            "status": status,
            # `scheduled_for` is what the hiring pipeline has always called it. Reading
            # only `scheduled_at` meant every interview it booked was written with no
            # time at all - a slot that exists and cannot be shown on any calendar.
            "scheduled_at": data.get("scheduled_at") or data.get("scheduled_for"),
            "published_at": data.get("published_at"),
            "body": (data.get("body") or "")[:20000] or None,
            "author_name": data.get("author_name"),
            "author_role": data.get("author_role"),
            "workflow_run_id": data.get("workflow_run_id"),
            "task_id": data.get("task_id"),
            "approval_id": data.get("approval_id"),
            "metadata": data.get("metadata") or {},
            **{k: data[k] for k in _EXTERNAL_FIELDS if data.get(k) is not None},
        }

    def _slot_to_record(
        self,
        company_id: str,
        department_id: str | None,
        slot: dict,
        *,
        author_name: str,
        author_role: str,
        default_status: str,
        base: datetime,
    ) -> dict:
        title = (
            slot.get("headline") or slot.get("title") or slot.get("theme")
            or slot.get("topic") or slot.get("post_type") or "Content slot"
        )
        body = slot.get("body") or slot.get("copy") or slot.get("post_copy") or slot.get("notes")
        platform = self._norm_platform(
            slot.get("platform") or slot.get("channel") or slot.get("content_source"),
        )
        ctype = self._infer_content_type(platform, slot.get("content_type") or slot.get("post_type"))
        status = (slot.get("status") or default_status).lower()
        if status not in _VALID_STATUS:
            status = default_status
        scheduled = slot.get("scheduled_at") or self._parse_scheduled(
            slot.get("week"), slot.get("day") or slot.get("date_slot"), base,
            default_hour=int(slot.get("hour") or 9),
        )
        return {
            "company_id": company_id,
            "department_id": department_id,
            "title": str(title).strip()[:500],
            "content_type": ctype,
            "platform": platform,
            "status": status,
            "scheduled_at": scheduled,
            "body": (str(body)[:20000] if body else None),
            "author_name": author_name,
            "author_role": author_role,
            "metadata": {
                k: slot[k] for k in ("week", "theme", "asset_needed", "content_source")
                if slot.get(k) is not None
            },
        }

    def _norm_platform(self, raw: str | None) -> str | None:
        if not raw:
            return None
        key = raw.strip().lower().replace("/", " ").split()[0]
        return _PLATFORM_MAP.get(key, key[:40])

    def _infer_content_type(self, platform: str | None, hint: str | None) -> str:
        h = (hint or "").lower()
        if "email" in h or "newsletter" in h or platform == "email":
            return "email"
        if "campaign" in h:
            return "campaign"
        if "blog" in h or platform == "blog":
            return "blog"
        return "post"

    def _parse_scheduled(
        self,
        week: int | str | None,
        day: str | None,
        base: datetime,
        default_hour: int = 9,
    ) -> str | None:
        hour = default_hour if default_hour not in (None,) else 9
        try:
            hour = max(0, min(23, int(hour)))
        except (TypeError, ValueError):
            hour = 9
        if day and re.match(r"^\d{4}-\d{2}-\d{2}", str(day).strip()):
            try:
                d = datetime.fromisoformat(str(day).strip()[:10]).replace(tzinfo=timezone.utc)
                return d.replace(hour=hour, minute=0).isoformat()
            except ValueError:
                pass
        if not day and not week:
            return None
        try:
            w = max(1, int(week or 1))
        except (TypeError, ValueError):
            w = 1
        day_key = (day or "mon").lower().split()[0][:3]
        if day_key not in _WEEKDAY and len(day_key) > 3:
            day_key = (day or "monday").lower().split()[0]
        weekday = _WEEKDAY.get(day_key[:3], 0)
        monday = base - timedelta(days=base.weekday())
        monday = monday.replace(hour=hour, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
        target = monday + timedelta(weeks=w - 1, days=weekday)
        return target.isoformat()
