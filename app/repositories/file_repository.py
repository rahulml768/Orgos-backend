from datetime import datetime, timezone

from app.db.base_repository import BaseRepository


class FileRepository(BaseRepository):
    """The index of files kept in S3. Every read carries the company id: a file id from another
    workspace is a miss."""

    def __init__(self):
        super().__init__("files")

    def create_pending(self, *, file_id: str, company_id: str, area: str, owner_id: str, s3_key: str,
                       filename: str, content_type: str, size_bytes: int, uploaded_by: str | None) -> dict | None:
        rows = (self._db.table(self._table).insert({
            "id": file_id,
            "company_id": company_id, "area": area, "owner_id": owner_id, "s3_key": s3_key,
            "filename": filename, "content_type": content_type, "size_bytes": size_bytes,
            "status": "pending", "uploaded_by": uploaded_by,
        }).execute().data) or []
        return rows[0] if rows else None

    def get(self, company_id: str, file_id: str) -> dict | None:
        rows = (self._db.table(self._table).select("*")
                .eq("company_id", company_id).eq("id", file_id)
                .is_("deleted_at", "null").limit(1).execute().data) or []
        return rows[0] if rows else None

    def mark_ready(self, company_id: str, file_id: str, size_bytes: int, content_type: str) -> dict | None:
        rows = (self._db.table(self._table).update({
            "status": "ready", "size_bytes": size_bytes, "content_type": content_type,
            "ready_at": datetime.now(timezone.utc).isoformat(),
        }).eq("company_id", company_id).eq("id", file_id).execute().data) or []
        return rows[0] if rows else None

    def listing(self, company_id: str, area: str, owner_id: str | None = None, limit: int = 200) -> list[dict]:
        q = (self._db.table(self._table).select("*")
             .eq("company_id", company_id).eq("area", area).eq("status", "ready")
             .is_("deleted_at", "null"))
        if owner_id:
            q = q.eq("owner_id", owner_id)
        return q.order("created_at", desc=True).limit(limit).execute().data or []

    def remove(self, company_id: str, file_id: str) -> bool:
        rows = (self._db.table(self._table)
                .update({"deleted_at": datetime.now(timezone.utc).isoformat()})
                .eq("company_id", company_id).eq("id", file_id).execute().data) or []
        return bool(rows)
