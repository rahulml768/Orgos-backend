"""
Temporal memory - a dated timeline of facts and events.

Every row is one observation, stamped with WHEN it was true (`observed_at`, which
can differ from when it was written). That single shape answers three questions the
agent could previously only guess at:

  CHANGE - the same subject observed at different times, ordered, shows how a
               value moved (a competitor's price then vs now, a stance evolving).
  POINT-IN-TIME - filter to observed_at <= a date to see what was believed then.
  RECURRENCE - count observations matching a subject inside a window ("third ICP
               ask in two weeks").

Subjects are matched by MEANING (embedding + match_observations), so grouping the
versions of one fact needs no canonical keys or string rules - the model writes a
natural subject phrase and semantic recall clusters them.
"""

from datetime import datetime, timezone, timedelta

from app.db.base_repository import BaseRepository
from app.core.embedding_client import embed_text
from app.core.logger import get_logger

log = get_logger(__name__)


class TemporalRepository(BaseRepository):

    def __init__(self):
        super().__init__("temporal_observations")

    def record(
        self,
        company_id: str,
        subject: str,
        detail: str,
        *,
        kind: str = "fact",
        observed_at: str | None = None,
        source: str | None = None,
        department_id: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "subject": subject,
            "detail": detail,
            "kind": kind if kind in ("fact", "event") else "fact",
        }
        if observed_at:
            record["observed_at"] = observed_at
        if source:
            record["source"] = source
        if department_id:
            record["department_id"] = department_id

        vec = embed_text(f"{subject}: {detail}")
        if vec is not None:
            record["embedding"] = vec

        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            if "embedding" in record:
                record.pop("embedding", None)
                try:
                    res = self._db.table(self._table).insert(record).execute()
                    return res.data[0] if res.data else None
                except Exception as e2:
                    log.warning(f"Observation record failed: {e2}")
                    return None
            log.warning(f"Observation record failed: {e}")
            return None

    def _match(self, company_id: str, query: str, limit: int) -> list:
        vec = embed_text(query) if query else None
        if vec is None:
            return []
        try:
            resp = self._db.rpc(
                "match_observations",
                {
                    "p_company_id": company_id,
                    "p_query_embedding": vec,
                    "p_match_count": limit,
                },
            ).execute()
            return resp.data or []
        except Exception as e:
            log.warning(f"Observation match failed: {e}")
            return []

    def timeline(self, company_id: str, query: str, limit: int = 20) -> list:
        """Observations about `query`, oldest → newest, so the evolution reads in
        order. Semantic match finds the versions of the fact; the sort makes them a
        timeline."""
        rows = self._match(company_id, query, limit)
        rows.sort(key=lambda r: r.get("observed_at") or r.get("created_at") or "")
        return rows

    def recent(self, company_id: str, *, limit: int = 12) -> list:
        """The latest observations, newest first - the raw material for spotting what has
        moved lately (an opportunity scan reads these for changes worth acting on).

        Bounded to observed_at <= now: an event dated in the FUTURE hasn't moved lately,
        it's still ahead of us, and letting it sort to the top here would push the actual
        recent changes out of the window. Those belong to `upcoming`."""
        try:
            return (
                self._db.table(self._table)
                .select("subject, detail, kind, observed_at, source")
                .eq("company_id", company_id)
                # An event's date is when it happens, not when anything moved: once passed, a 30 Nov
                # "target 6 Dec (6 days away)" came back on 10 Dec as the newest change.
                .or_("kind.is.null,kind.neq.event")
                .lte("observed_at", datetime.now(timezone.utc).isoformat())
                .order("observed_at", desc=True)
                .limit(limit)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"temporal recent fetch failed: {e}")
            return []

    def upcoming(self, company_id: str, *, days: int = 14, limit: int = 15) -> list:
        """Dated events still ahead of us, soonest first.

        An event whose date was stated in conversation is written with observed_at set to
        the date it happens - 'when this is true' - so the same column that answers "what
        was believed then" also answers "what lands next", with no separate calendar and
        no parsing of text at read time. This is what lets a pass notice a deadline
        approaching before anyone asks about it."""
        now = datetime.now(timezone.utc)
        try:
            return (
                self._db.table(self._table)
                .select("subject, detail, kind, observed_at, source")
                .eq("company_id", company_id)
                .eq("kind", "event")
                .gt("observed_at", now.isoformat())
                .lte("observed_at", (now + timedelta(days=days)).isoformat())
                .order("observed_at", desc=False)
                .limit(limit)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"temporal upcoming fetch failed: {e}")
            return []

    def recurrence(self, company_id: str, query: str, *, days: int = 30, limit: int = 30) -> dict:
        """How often something matching `query` has shown up within the last `days`.
        Returns {count, since, items} - the raw material for 'this keeps coming up',
        with the judgement of whether that matters left to the caller (the model)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days))
        rows = self._match(company_id, query, limit)
        recent: list[dict] = []
        for r in rows:
            stamp = r.get("observed_at") or r.get("created_at")
            if not stamp:
                continue
            try:
                dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            except ValueError:
                continue
            if dt >= cutoff:
                recent.append(r)
        recent.sort(key=lambda r: r.get("observed_at") or r.get("created_at") or "")
        return {"count": len(recent), "since": cutoff.date().isoformat(), "items": recent}
