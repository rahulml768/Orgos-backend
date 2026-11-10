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
# Before migration 136 has run there is no folder_id column, and asking for it would fail the
# whole list. The list falls back to the columns it always had.
_LIST_COLS_WITH_FOLDER = _LIST_COLS + ", folder_id"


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
        def read(cols: str) -> list[dict]:
            q = (
                self._db.table(self._table)
                .select(cols)
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .limit(limit)
            )
            if category:
                q = q.eq("category", category)
            return q.execute().data or []

        try:
            return read(_LIST_COLS_WITH_FOLDER)
        except Exception:
            try:
                return read(_LIST_COLS)
            except Exception as e:
                log.warning(f"document list failed: {e}")
                return []

    def set_folder(self, company_id: str, doc_id: str, folder_id: str | None) -> bool:
        res = (self._db.table(self._table).update({"folder_id": folder_id})
               .eq("id", doc_id).eq("company_id", company_id).execute())
        return bool(res.data)


class DocumentFolderRepository(BaseRepository):
    """Folders on the Documents page. Flat, one level, names unique per workspace."""

    def __init__(self):
        super().__init__("document_folders")

    def list(self, company_id: str) -> list[dict]:
        try:
            folders = (self._db.table(self._table).select("id, name, parent_id, created_at")
                       .eq("company_id", company_id).order("name").execute().data or [])
            files = (self._db.table("company_documents").select("folder_id")
                     .eq("company_id", company_id).not_.is_("folder_id", "null").execute().data or [])
        except Exception as e:
            log.warning(f"folder list failed: {e}")
            return []
        counts: dict[str, int] = {}
        for f in files:
            counts[f["folder_id"]] = counts.get(f["folder_id"], 0) + 1
        return [{**f, "count": counts.get(f["id"], 0)} for f in folders]

    def get(self, company_id: str, folder_id: str) -> dict | None:
        rows = (self._db.table(self._table).select("id, name, parent_id")
                .eq("company_id", company_id).eq("id", folder_id).limit(1).execute().data or [])
        return rows[0] if rows else None

    def create(self, company_id: str, name: str, user_id: str | None, parent_id: str | None = None) -> dict:
        res = self._db.table(self._table).insert(
            {"company_id": company_id, "name": name, "created_by": user_id, "parent_id": parent_id}).execute()
        return res.data[0]

    def rename(self, company_id: str, folder_id: str, name: str) -> dict | None:
        res = (self._db.table(self._table).update({"name": name})
               .eq("company_id", company_id).eq("id", folder_id).execute())
        return res.data[0] if res.data else None

    def delete(self, company_id: str, folder_id: str) -> bool:
        """Remove the folder; what was inside it moves up to the folder's own parent."""
        folder = self.get(company_id, folder_id)
        if not folder:
            return False
        up = folder.get("parent_id")
        self._db.table(self._table).update({"parent_id": up}).eq("company_id", company_id).eq("parent_id", folder_id).execute()
        self._db.table("company_documents").update({"folder_id": up}).eq("company_id", company_id).eq("folder_id", folder_id).execute()
        res = self._db.table(self._table).delete().eq("company_id", company_id).eq("id", folder_id).execute()
        return bool(res.data)

    def depth(self, company_id: str, folder_id: str | None) -> int:
        """How many folders deep this one sits (a top-level folder is 1)."""
        seen, depth = set(), 0
        while folder_id and folder_id not in seen and depth < 20:
            seen.add(folder_id)
            row = self.get(company_id, folder_id)
            if not row:
                break
            depth += 1
            folder_id = row.get("parent_id")
        return depth
