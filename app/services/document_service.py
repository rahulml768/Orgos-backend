"""Company documents — central registry of generated deliverables + uploads."""

from app.repositories.document_repository import DocumentRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class DocumentService:

    def __init__(self):
        self._docs = DocumentRepository()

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
    ) -> int:
        """Register each harvested deliverable file in the documents registry.
        `artifacts` are the dicts from _harvest_artifacts (report_id, name, format,
        size_bytes, url, optional title). Best-effort; returns count registered."""
        registered = 0
        for f in artifacts or []:
            name = f.get("name")
            url = f.get("url")
            if not name or not url:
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
        if registered:
            log.info(f"Registered {registered} deliverable(s) for company {company_id}")
        return registered
