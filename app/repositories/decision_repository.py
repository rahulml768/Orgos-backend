"""
Decision memory - a durable record of consequential choices.

A decision is the one thing a prompt alone can't remember: what was chosen, why,
what was passed over, and (later) whether it worked. Recall is by MEANING via an
embedding + the match_decisions RPC, so "have we decided anything about pricing?"
finds the pricing call however it was worded - no keyword list, no fixed taxonomy.
A reversed decision stays fully searchable: the mistake you already made is exactly
the thing you must be reminded of before you make it again.
"""

from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.embedding_client import embed_text
from app.core.logger import get_logger

log = get_logger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DecisionRepository(BaseRepository):

    def __init__(self):
        super().__init__("decisions")

    def record(
        self,
        company_id: str,
        summary: str,
        decision: str,
        *,
        rationale: str | None = None,
        alternatives: list | None = None,
        decided_by: str | None = None,
        department_id: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "summary": summary,
            "decision": decision,
            "status": "active",
        }
        if rationale:
            record["rationale"] = rationale
        if alternatives:
            record["alternatives"] = alternatives
        if decided_by:
            record["decided_by"] = decided_by
        if department_id:
            record["department_id"] = department_id

        # Embed the whole choice so recall matches on the meaning of the decision,
        # its reasoning, and what it ruled out.
        blob = " | ".join(p for p in (summary, decision, rationale or "") if p)
        vec = embed_text(blob)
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
                    log.warning(f"Decision record failed: {e2}")
                    return None
            log.warning(f"Decision record failed: {e}")
            return None

    def recall(self, company_id: str, query: str, limit: int = 5) -> list:
        """Decisions most relevant to `query`, by meaning. Falls back to the most
        recent decisions if embeddings are unavailable - better to surface something
        than to silently forget a past call."""
        vec = embed_text(query) if query else None
        if vec is not None:
            try:
                resp = self._db.rpc(
                    "match_decisions",
                    {
                        "p_company_id": company_id,
                        "p_query_embedding": vec,
                        "p_match_count": limit,
                    },
                ).execute()
                rows = resp.data or []
                if rows:
                    return rows
            except Exception as e:
                log.warning(f"Decision recall (semantic) failed: {e}")
        return self.recent(company_id, limit=limit)

    def recent(self, company_id: str, *, status: str | None = "active", limit: int = 6) -> list:
        """Most recent decisions - injected into Alex's context so she's always aware
        of the standing calls without having to search for them."""
        try:
            q = (
                self._db.table(self._table)
                .select("id, summary, decision, rationale, status, outcome, created_at")
                .eq("company_id", company_id)
            )
            if status:
                q = q.eq("status", status)
            return q.order("created_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"Decision recent fetch failed: {e}")
            return []

    def set_outcome(
        self, decision_id: str, company_id: str, outcome: str,
        *, status: str | None = None,
    ) -> dict | None:
        """Close the loop: record how a past decision actually played out. Optionally
        move its status (e.g. to 'reversed') at the same time."""
        patch: dict = {"outcome": outcome, "outcome_at": _now(), "updated_at": _now()}
        if status:
            patch["status"] = status
        try:
            res = (
                self._db.table(self._table)
                .update(patch).eq("id", decision_id).eq("company_id", company_id)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Decision set_outcome failed: {e}")
            return None

    def set_status(self, decision_id: str, company_id: str, status: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .update({"status": status, "updated_at": _now()})
                .eq("id", decision_id).eq("company_id", company_id)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Decision set_status failed: {e}")
            return None
