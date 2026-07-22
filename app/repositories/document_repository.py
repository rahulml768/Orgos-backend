"""
Company documents registry.

Backs the `company_documents` table. Originally for user-uploaded reference files,
now also the central registry for agent-GENERATED deliverables (blogs, tables, etc.)
so they're browsable company-wide, not just inside a single chat message.
"""

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

# Columns safe to expose to the UI (never the embedding / extracted_text blobs).
_LIST_COLS = (
    "id, company_id, department_id, name, file_type, file_url, file_size, "
    "category, summary, status, created_at"
)


class DocumentRepository(BaseRepository):

    def __init__(self):
        super().__init__("company_documents")

    def create_generated(
        self,
        company_id: str,
        *,
        name: str,
        file_type: str,
        file_url: str,
        file_size: int | None = None,
        category: str | None = None,
        summary: str | None = None,
        department_id: str | None = None,
    ) -> dict | None:
        """Register one generated deliverable file. Best-effort - never raises."""
        try:
            row = {
                "company_id": company_id,
                "department_id": department_id,
                "name": name[:300],
                "file_type": (file_type or "file")[:20],
                "file_url": file_url,
                "file_size": file_size,
                "category": category or "generated",
                "summary": (summary or None),
                "status": "ready",
            }
            result = self._db.table(self._table).insert(row).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"document register failed ({name}): {e}")
            return None

    def list_by_company(
        self, company_id: str, *, category: str | None = None, limit: int = 100
    ) -> list[dict]:
        try:
            q = (
                self._db.table(self._table)
                .select(_LIST_COLS)
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .limit(limit)
            )
            if category:
                q = q.eq("category", category)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"document list failed: {e}")
            return []
