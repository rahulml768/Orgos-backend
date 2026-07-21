"""
Watched entities + the signals found on them.

Two small repositories rather than one: a watch is long-lived config a human or agent
set up, a signal is an observation with a lifecycle (found → surfaced). Mixing them
would make "what are we watching" and "what is new" the same query, and they are asked
at completely different moments.
"""

from datetime import datetime, timezone, timedelta

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class WatchRepository(BaseRepository):
    """Standing instructions to keep looking at something outside the company."""

    def __init__(self):
        super().__init__("watched_entities")

    def add(
        self,
        company_id: str,
        entity_name: str,
        *,
        department_id: str | None = None,
        entity_type: str = "company",
        watch_for: str | None = None,
        added_by: str | None = None,
    ) -> dict | None:
        """Start watching, or refresh the reason if this team already watches it.

        Re-adding is not an error — an agent re-stating why it cares is new information,
        and refusing would push it to create a near-duplicate row instead.
        """
        name = (entity_name or "").strip()
        if not name:
            return None
        record = {
            "company_id": company_id,
            "department_id": department_id,
            "entity_name": name[:200],
            "entity_type": (entity_type or "company").strip().lower()[:40],
            "watch_for": (watch_for or "").strip()[:500] or None,
            "added_by": (added_by or "")[:120] or None,
            "active": True,
        }
        try:
            res = (
                self._db.table(self._table)
                .upsert(record, on_conflict="company_id,department_id,entity_name")
                .execute()
            )
            return (res.data or [None])[0]
        except Exception as e:
            log.warning(f"watch add failed for '{name}': {str(e)[:120]}")
            return None

    def list_for(
        self, company_id: str, *, department_id: str | None = None, active_only: bool = True,
    ) -> list[dict]:
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if department_id:
                q = q.eq("department_id", department_id)
            if active_only:
                q = q.eq("active", True)
            return (q.order("created_at", desc=True).execute().data) or []
        except Exception as e:
            log.warning(f"watch list failed: {str(e)[:120]}")
            return []

    def due_for_check(self, company_id: str, *, older_than_hours: int = 20, limit: int = 25) -> list[dict]:
        """Watches not looked at recently. Never-checked rows come first — a watch that
        has never run is more urgent than one that ran yesterday."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=older_than_hours)).isoformat()
        rows = self.list_for(company_id)
        never = [r for r in rows if not r.get("last_checked_at")]
        stale = [r for r in rows if r.get("last_checked_at") and str(r["last_checked_at"]) < cutoff]
        return (never + stale)[:limit]

    def mark_checked(self, watch_id: str) -> None:
        try:
            (self._db.table(self._table)
             .update({"last_checked_at": datetime.now(timezone.utc).isoformat()})
             .eq("id", str(watch_id)).execute())
        except Exception as e:
            log.debug(f"mark_checked failed: {str(e)[:80]}")

    def stop(self, company_id: str, entity_name: str, *, department_id: str | None = None) -> bool:
        """Deactivate rather than delete — the signals found are still history."""
        try:
            q = (self._db.table(self._table).update({"active": False})
                 .eq("company_id", company_id).eq("entity_name", entity_name))
            if department_id:
                q = q.eq("department_id", department_id)
            return bool(q.execute().data)
        except Exception as e:
            log.warning(f"watch stop failed: {str(e)[:120]}")
            return False


class SignalRepository(BaseRepository):
    """What was actually noticed on a watched entity."""

    def __init__(self):
        super().__init__("entity_signals")

    def record_many(self, company_id: str, watched_entity_id: str, signals: list[dict]) -> int:
        """Store found signals, silently skipping ones already seen (same headline)."""
        saved = 0
        for s in signals or []:
            headline = (s.get("headline") or "").strip()
            if not headline:
                continue
            record = {
                "company_id": company_id,
                "watched_entity_id": watched_entity_id,
                "headline": headline[:400],
                "detail": (s.get("detail") or "")[:1200] or None,
                "signal_type": (s.get("signal_type") or "")[:60] or None,
                "source_url": (s.get("source_url") or "")[:800] or None,
            }
            try:
                self._db.table(self._table).upsert(
                    record, on_conflict="watched_entity_id,headline", ignore_duplicates=True,
                ).execute()
                saved += 1
            except Exception as e:
                log.debug(f"signal upsert skipped: {str(e)[:80]}")
        return saved

    def unsurfaced(self, company_id: str, *, department_id: str | None = None, limit: int = 20) -> list[dict]:
        """Signals nobody has been told about yet — what a daily pass should report.

        Joins the watch so the caller knows WHICH entity moved and why it was being
        watched; a headline with no subject is not actionable.
        """
        try:
            q = (self._db.table(self._table)
                 .select("*, watched_entities!inner(entity_name, entity_type, watch_for, department_id)")
                 .eq("company_id", company_id)
                 .is_("surfaced_at", "null"))
            if department_id:
                q = q.eq("watched_entities.department_id", department_id)
            rows = (q.order("observed_at", desc=True).limit(limit).execute().data) or []
            return [self._flatten(r) for r in rows]
        except Exception as e:
            log.warning(f"unsurfaced signals failed: {str(e)[:120]}")
            return []

    def recent(self, company_id: str, *, entity_name: str | None = None, limit: int = 20) -> list[dict]:
        try:
            q = (self._db.table(self._table)
                 .select("*, watched_entities!inner(entity_name, entity_type, watch_for, department_id)")
                 .eq("company_id", company_id))
            if entity_name:
                q = q.eq("watched_entities.entity_name", entity_name)
            rows = (q.order("observed_at", desc=True).limit(limit).execute().data) or []
            return [self._flatten(r) for r in rows]
        except Exception as e:
            log.warning(f"recent signals failed: {str(e)[:120]}")
            return []

    def mark_surfaced(self, signal_ids: list[str]) -> None:
        if not signal_ids:
            return
        try:
            (self._db.table(self._table)
             .update({"surfaced_at": datetime.now(timezone.utc).isoformat()})
             .in_("id", [str(i) for i in signal_ids]).execute())
        except Exception as e:
            log.debug(f"mark_surfaced failed: {str(e)[:80]}")

    @staticmethod
    def _flatten(row: dict) -> dict:
        """Lift the joined watch fields up so callers read one flat signal."""
        watch = row.pop("watched_entities", None) or {}
        return {**row,
                "entity_name": watch.get("entity_name"),
                "entity_type": watch.get("entity_type"),
                "watch_for": watch.get("watch_for"),
                "department_id": watch.get("department_id")}
