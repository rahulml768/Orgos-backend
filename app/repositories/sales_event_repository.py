"""The inbox for everything a sending platform tells us.

A webhook writes here and returns. Nothing downstream runs inside the request, so an agent
erroring cannot lose an event the provider already saw a 200 for, and a redelivery is
rejected by an index rather than turning into a second reply to a real person.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

PENDING = "pending"
PROCESSED = "processed"
FAILED = "failed"
IGNORED = "ignored"

#: What a sending platform tells us about. Names are ours; every provider is mapped onto
#: these at the edge, so the worker never learns a vendor's vocabulary.
REPLY_RECEIVED = "reply_received"
BOUNCED = "bounced"
UNSUBSCRIBED = "unsubscribed"
OPENED = "opened"
SENT = "sent"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SalesEventRepository(BaseRepository):

    def __init__(self) -> None:
        super().__init__("sales_events")

    def record(self, company_id: str, *, provider: str, type: str,
               payload: dict, provider_event_id: str | None = None,
               lead_id: str | None = None) -> dict:
        """Store a delivery. Says whether this one was new, never raises.

        A duplicate is the expected case, not an error: providers redeliver on any doubt
        about our response, and the unique index is what makes that harmless. The caller
        needs to know which happened so the endpoint can answer honestly rather than
        reporting a fresh event every time the same one arrives.
        """
        record = {k: v for k, v in {
            "company_id": company_id, "provider": provider, "type": type,
            "provider_event_id": provider_event_id, "lead_id": lead_id,
            "payload": payload or {}, "status": PENDING,
        }.items() if v is not None}
        try:
            res = self._db.table(self._table).insert(record).execute()
            row = res.data[0] if res.data else None
            return {"ok": True, "duplicate": False, "event": row}
        except Exception as e:
            text = str(e).lower()
            if "duplicate" in text or "unique" in text:
                log.info(f"event {provider}/{provider_event_id} already recorded")
                return {"ok": True, "duplicate": True, "event": None}
            log.error(f"event could not be recorded ({provider}/{type}): {e}")
            return {"ok": False, "duplicate": False, "error": str(e)[:200]}

    def pending(self, limit: int = 50, company_id: str | None = None) -> list:
        """Oldest first, so nothing starves behind a busy hour."""
        try:
            q = (self._db.table(self._table).select("*")
                 .eq("status", PENDING).order("created_at").limit(limit))
            if company_id:
                q = q.eq("company_id", company_id)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"pending events unreadable: {e}")
            return []

    def claim(self, event_id: str) -> bool:
        """Count the attempt BEFORE doing the work.

        A worker that dies mid-event must not leave a row looking untouched - it would be
        retried forever with nothing to show why. Counting first means a poisonous event
        runs out of attempts and becomes visible instead of invisible.
        """
        try:
            rows = (self._db.table(self._table).select("attempts")
                    .eq("id", event_id).limit(1).execute()).data or []
            attempts = (rows[0].get("attempts") if rows else 0) or 0
            self._db.table(self._table).update({"attempts": attempts + 1}) \
                .eq("id", event_id).execute()
            return True
        except Exception as e:
            log.warning(f"event claim failed: {e}")
            return False

    def finish(self, event_id: str, *, status: str, error: str | None = None) -> bool:
        patch = {"status": status, "processed_at": _now()}
        if error:
            patch["last_error"] = error[:300]
        try:
            self._db.table(self._table).update(patch).eq("id", event_id).execute()
            return True
        except Exception as e:
            log.warning(f"event finish failed: {e}")
            return False

    def stuck(self, company_id: str, *, min_attempts: int = 3, limit: int = 50) -> list:
        """Events that keep failing - the queue nobody would otherwise look at."""
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .in_("status", [PENDING, FAILED])
                    .order("created_at", desc=True).limit(200).execute()).data or []
            return [r for r in rows if (r.get("attempts") or 0) >= min_attempts][:limit]
        except Exception as e:
            log.warning(f"stuck events unreadable: {e}")
            return []
