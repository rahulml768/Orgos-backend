"""Company documents - central registry of generated deliverables + uploads."""

from app.repositories.document_repository import DocumentFolderRepository, DocumentRepository
from app.core.exceptions import AppException
from app.core.logger import get_logger

log = get_logger(__name__)


class DocumentService:

    def __init__(self):
        self._docs = DocumentRepository()
        self._folders = DocumentFolderRepository()

    def list_documents(
        self, company_id: str, *, category: str | None = None, limit: int = 100
    ) -> list[dict]:
        return self._docs.list_by_company(company_id, category=category, limit=limit)

    def register_deliverables(
        self,
        company_id: str,
        artifacts: list[dict],
        *,
        department_id: str | None = None,
        made_by: str | None = None,
        role: str | None = None,
    ) -> int:
        """Register each harvested deliverable file in the documents registry.
        `artifacts` are the dicts from _harvest_artifacts (report_id, name, format,
        size_bytes, url, optional title). Best-effort; returns count registered."""
        registered = 0
        announced: set[str] = set()      # one Activity entry per piece of work, not per format
        for f in artifacts or []:
            name = f.get("name")
            url = f.get("url")
            if not name or not url:
                continue
            # External links (Google Slides etc.) are registered directly at creation
            # via register_external_link - skip here so Documents has no duplicate.
            if f.get("external"):
                continue
            title = f.get("title") or name
            display = f"{title} ({name})" if title and title not in name else name
            row = self._docs.create_generated(
                company_id,
                name=display,
                file_type=f.get("format") or name.rsplit(".", 1)[-1],
                file_url=url,
                file_size=f.get("size_bytes"),
                category=f.get("report_type") or "generated",
                department_id=department_id,
            )
            if row:
                registered += 1
                if str(title).lower() not in announced:
                    announced.add(str(title).lower())
                    from app.services.company import activity_log
                    activity_log.record(
                        company_id, "document_created", actor_type="agent",
                        actor_name=made_by or "Your team",
                        entity_type="document", entity_id=row.get("id"), entity_title=title,
                        department_id=department_id,
                        metadata={"role": (role or "").replace("_", " ")} if role else None,
                    )
        if registered:
            log.info(f"Registered {registered} deliverable(s) for company {company_id}")
        return registered

    def register_external_link(
        self,
        company_id: str,
        *,
        name: str,
        url: str,
        resource_id: str | None = None,
        provider: str | None = None,
        department_id: str | None = None,
        summary: str | None = None,
        file_type: str = "presentation",
        category: str = "presentation",
    ) -> dict | None:
        """Save an external deliverable (Google Slides link, etc.) in Documents."""
        if not url or not url.startswith("http"):
            return None
        parts: list[str] = []
        if resource_id:
            parts.append(f"ID: {resource_id}")
        if provider:
            parts.append(provider.replace("_", " "))
        if summary:
            parts.append(summary[:160])
        row = self._docs.create_generated(
            company_id,
            name=name[:300],
            file_type=file_type,
            file_url=url,
            category=category,
            summary=" · ".join(parts) if parts else None,
            department_id=department_id,
        )
        if row:
            log.info(f"Registered external doc: {name} → {url[:80]}")
        return row

    # ── Folders ──────────────────────────────────────────────────────────────

    @staticmethod
    def _folder_name(name: str | None) -> str:
        cleaned = " ".join((name or "").split())
        if not 1 <= len(cleaned) <= 60:
            raise AppException(400, "FOLDER_NAME", "A folder name is 1 to 60 characters.")
        return cleaned

    @staticmethod
    def _taken(error: Exception) -> AppException | None:
        if "duplicate" in str(error).lower() or "unique" in str(error).lower():
            return AppException(409, "FOLDER_EXISTS", "You already have a folder with that name.")
        return None

    def list_folders(self, company_id: str) -> list[dict]:
        return self._folders.list(company_id)

    MAX_FOLDER_DEPTH = 6

    def create_folder(self, company_id: str, name: str | None, user_id: str | None,
                      parent_id: str | None = None) -> dict:
        clean = self._folder_name(name)
        if parent_id:
            if not self._folders.get(company_id, parent_id):
                raise AppException(404, "FOLDER_NOT_FOUND", "Folder not found.")
            if self._folders.depth(company_id, parent_id) >= self.MAX_FOLDER_DEPTH:
                raise AppException(400, "FOLDER_TOO_DEEP", "Folders can only go six levels deep.")
        try:
            made = {**self._folders.create(company_id, clean, user_id, parent_id), "count": 0}
            from app.services.company import activity_log
            activity_log.record(
                company_id, "folder_created", actor_type="human", actor_id=user_id, actor_name="A teammate",
                entity_type="folder", entity_id=made.get("id"), entity_title=clean,
            )
            return made
        except Exception as e:
            raise self._taken(e) or e

    def rename_folder(self, company_id: str, folder_id: str, name: str | None) -> dict:
        clean = self._folder_name(name)
        try:
            row = self._folders.rename(company_id, folder_id, clean)
        except Exception as e:
            raise self._taken(e) or e
        if not row:
            raise AppException(404, "FOLDER_NOT_FOUND", "Folder not found.")
        return row

    def delete_folder(self, company_id: str, folder_id: str) -> None:
        """Its files go back to the top level; nothing is deleted but the folder."""
        if not self._folders.delete(company_id, folder_id):
            raise AppException(404, "FOLDER_NOT_FOUND", "Folder not found.")

    def move_document(self, company_id: str, doc_id: str, folder_id: str | None) -> None:
        if folder_id and not self._folders.get(company_id, folder_id):
            raise AppException(404, "FOLDER_NOT_FOUND", "Folder not found.")
        if not self._docs.set_folder(company_id, doc_id, folder_id):
            raise AppException(404, "DOCUMENT_NOT_FOUND", "Document not found.")
