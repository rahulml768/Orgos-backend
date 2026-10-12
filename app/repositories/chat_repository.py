from datetime import datetime, timezone, timedelta
import json

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository
from app.db.client import supabase

log = get_logger(__name__)

_LIST_COLUMNS = "id, title, created_at, updated_at, employee_id, department_id, session_kind"


class ChatSessionRepository(BaseRepository):

    def __init__(self):
        super().__init__("chat_sessions")

    def get_by_company(self, company_id: str, *, limit: int = 20, offset: int = 0,
                       department_ids: list[str] | None = None) -> tuple[list, int]:
        """Paged: pinned first, then most-recently-active. Returns (rows, total_count) so
        the sidebar can show a 'load more' affordance instead of fetching everything
        (some workspaces have hundreds of chats) up front.

        Pinned chats ride the same ordered query rather than a second fetch, so paging
        stays one consistent list - a pinned chat can never appear on two pages or none.

        `department_ids` narrows the list to employee threads in those departments, for a
        teammate who works in them. An empty list is nothing, not everything."""
        if department_ids is not None and not department_ids:
            return [], 0

        def _page(columns: str, pinned_first: bool):
            q = (self._db.table(self._table)
                 .select(columns, count="exact")
                 .eq("company_id", company_id))
            if department_ids is not None:
                q = q.eq("session_kind", "employee").in_("department_id", department_ids)
            if pinned_first:
                q = q.order("pinned_at", desc=True, nullsfirst=False)
            return (q.order("updated_at", desc=True)
                    .range(offset, offset + limit - 1)
                    .execute())
        try:
            result = _page(_LIST_COLUMNS + ", pinned_at", True)
        except Exception as e:
            # Migration 120 not applied yet: the sidebar must still load, just unpinned.
            if "pinned_at" not in str(e):
                raise
            log.warning("chat_sessions.pinned_at missing - run migration 120")
            result = _page(_LIST_COLUMNS, False)
        return result.data or [], result.count or 0

    def set_pinned(self, session_id: str, company_id: str, pinned: bool) -> dict | None:
        """Pin or unpin one of this company's chats. Does not touch updated_at: pinning is
        filing, not activity, and must not reorder the chat among the unpinned ones."""
        result = (
            self._db.table(self._table)
            .update({"pinned_at": datetime.now(timezone.utc).isoformat() if pinned else None})
            .eq("id", session_id)
            .eq("company_id", company_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def awaiting_reply(self, session_ids: list[str]) -> set[str]:
        """Of these sessions, the ones whose LAST message is Alex speaking unprompted.

        "Unread" needs somewhere to record having read, and there is no such column - but
        the founder's question is not really "did I open this", it is "is something sitting
        here waiting for me". A conversation whose last word is Alex's, said without being
        asked, is exactly that; the moment they reply, their message is last and it stops
        being it. No read state to keep in sync, and it means the same thing on every
        device they open.

        One query for the recent messages of all the listed sessions, not one per session:
        a sidebar that costs twenty round trips per page load is a sidebar that gets
        cached and goes stale.
        """
        ids = [str(i) for i in (session_ids or []) if i]
        if not ids:
            return set()
        try:
            rows = (self._db.table("chat_messages")
                    .select("session_id, role, metadata, created_at")
                    .in_("session_id", ids)
                    .order("created_at", desc=True)
                    .limit(max(200, len(ids) * 12)).execute()).data or []
        except Exception as e:
            log.warning(f"could not read chat tails: {e}")
            return set()
        waiting: set[str] = set()
        seen: set[str] = set()
        for m in rows:                      # newest first, so the first hit is the last word
            sid = str(m.get("session_id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            meta = m.get("metadata") or {}
            if m.get("role") == "assistant" and (meta.get("unprompted")
                                                 or meta.get("proactive")):
                waiting.add(sid)
        return waiting

    def get_session(self, session_id: str, company_id: str) -> dict | None:
        result = (
            self._db.table(self._table)
            # `external_ref` is in the list because callers decide things by it - whether a
            # session already stands for something. Left out, it reads as absent on a row
            # that has one, and the caller quietly does the wrong thing.
            .select("id, title, created_at, updated_at, employee_id, department_id, "
                    "session_kind, company_id, external_ref")
            .eq("id", session_id)
            .eq("company_id", company_id)
            .maybe_single()
            .execute()
        )
        return result.data

    def find_employee_session(self, company_id: str, employee_id: str) -> dict | None:
        """Reuse a recent employee chat session (same day)."""
        since = (datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
        try:
            result = (
                self._db.table(self._table)
                .select("id, title, created_at, updated_at, employee_id, department_id, session_kind")
                .eq("company_id", company_id)
                .eq("employee_id", employee_id)
                .eq("session_kind", "employee")
                .gte("updated_at", since)
                .order("updated_at", desc=True)
                .limit(1)
                .execute()
            )
            return result.data[0] if result.data else None
        except Exception:
            return None

    def find_by_external_ref(self, company_id: str, external_ref: str) -> dict | None:
        """The session mirroring a chat-platform conversation, if we have one.

        Unbounded in time, unlike `find_employee_session`: a WhatsApp conversation with
        Alex is one continuous thread that a founder returns to next week, not a day's
        working session. Expiring it would fork the history exactly when someone picks up
        where they left off.
        """
        if not (company_id and external_ref):
            return None
        try:
            result = (
                self._db.table(self._table)
                .select("id, title, created_at, updated_at, session_kind, external_ref")
                .eq("company_id", company_id)
                .eq("external_ref", external_ref)
                .limit(1)
                .execute()
            )
            return result.data[0] if result.data else None
        except Exception:
            return None

    def create_session(
        self,
        company_id: str,
        title: str = "New Chat",
        *,
        employee_id: str | None = None,
        department_id: str | None = None,
        session_kind: str = "alex",
        external_ref: str | None = None,
        pinned: bool = False,
    ) -> dict:
        record = {
            "company_id": company_id,
            "title": title,
            "session_kind": session_kind,
        }
        if employee_id:
            record["employee_id"] = employee_id
        if department_id:
            record["department_id"] = department_id
        if external_ref:
            record["external_ref"] = external_ref
        if pinned:
            record["pinned_at"] = datetime.now(timezone.utc).isoformat()
        try:
            result = self._db.table(self._table).insert(record).execute()
        except Exception as e:
            # Pinning is a nicety; a missing column (migration 120) must not lose the chat.
            if not (pinned and "pinned_at" in str(e)):
                raise
            record.pop("pinned_at")
            result = self._db.table(self._table).insert(record).execute()
        return result.data[0]

    def update_title(self, session_id: str, title: str) -> None:
        self._db.table(self._table).update({
            "title": title,
            "updated_at": "now()",
        }).eq("id", session_id).execute()

    def touch(self, session_id: str) -> None:
        self._db.table(self._table).update({
            "updated_at": "now()",
        }).eq("id", session_id).execute()

    def belongs_to_company(self, session_id: str, company_id: str) -> bool:
        result = (
            self._db.table(self._table)
            .select("id")
            .eq("id", session_id)
            .eq("company_id", company_id)
            .maybe_single()
            .execute()
        )
        return result.data is not None


class ChatMessageRepository(BaseRepository):

    def __init__(self):
        super().__init__("chat_messages")

    def get_by_session(self, session_id: str) -> list:
        result = (
            self._db.table(self._table)
            .select("id, role, content, metadata, created_at")
            .eq("session_id", session_id)
            .order("created_at")
            .execute()
        )
        return result.data or []

    def add(self, session_id: str, role: str, content: str, metadata: dict | None = None) -> dict:
        result = self._db.table(self._table).insert({
            "session_id": session_id,
            "role": role,
            "content": content,
            "metadata": metadata or {},
        }).execute()
        return result.data[0]

    def update_metadata(self, message_id: str, patch: dict) -> dict | None:
        row = (
            self._db.table(self._table)
            .select("metadata")
            .eq("id", message_id)
            .maybe_single()
            .execute()
        )
        if not row.data:
            return None
        merged = {**(row.data.get("metadata") or {}), **patch}
        result = (
            self._db.table(self._table)
            .update({"metadata": merged})
            .eq("id", message_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def compare_and_set_metadata(self, message_id: str, session_id: str,
                                 expected: dict, patch: dict) -> dict | None:
        """Claim a pending message only if nobody changed it since it was read.

        The session guard matters because message rows do not carry company_id. Callers
        must verify that session belongs to their company before using this method.
        JSONB equality makes the check and replacement one atomic database update.
        """
        result = (
            self._db.table(self._table)
            .update({"metadata": {**expected, **patch}})
            .eq("id", message_id)
            .eq("session_id", session_id)
            .eq("metadata", json.dumps(expected, ensure_ascii=False))
            .execute()
        )
        return result.data[0] if result.data else None
