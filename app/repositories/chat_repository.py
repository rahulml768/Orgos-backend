from datetime import datetime, timezone, timedelta

from app.db.base_repository import BaseRepository
from app.db.client import supabase


class ChatSessionRepository(BaseRepository):

    def __init__(self):
        super().__init__("chat_sessions")

    def get_by_company(self, company_id: str, *, limit: int = 20, offset: int = 0) -> tuple[list, int]:
        """Paged, most-recently-active first. Returns (rows, total_count) so the
        sidebar can show a 'load more' affordance instead of fetching everything
        (some workspaces have hundreds of chats) up front."""
        result = (
            self._db.table(self._table)
            .select(
                "id, title, created_at, updated_at, employee_id, department_id, session_kind",
                count="exact",
            )
            .eq("company_id", company_id)
            .order("updated_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )
        return result.data or [], result.count or 0

    def get_session(self, session_id: str, company_id: str) -> dict | None:
        result = (
            self._db.table(self._table)
            .select("id, title, created_at, updated_at, employee_id, department_id, session_kind, company_id")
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
