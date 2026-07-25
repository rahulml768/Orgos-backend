"""
Deliverables API - serve downloadable deliverable files (blog .md, CSV/xlsx tables)
produced by content/marketing agents.

Files live on disk at: storage/research/{company_id}/{report_id}/{filename}
Access is scoped to the caller's active company - the company_id comes from the
authenticated session, never the URL, so users can only fetch their own files.
"""

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam
from fastapi.responses import FileResponse
from pathlib import Path

from app.core.dependencies import get_current_user_with_session
from app.core.logger import get_logger

log = get_logger(__name__)
router = APIRouter(prefix="/deliverables", tags=["deliverables"])

# storage/research lives two levels up from this file's package root.
_STORAGE_ROOT = Path(__file__).resolve().parents[3] / "storage" / "research"

_MEDIA_TYPES = {
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}


@router.get("/{report_id}/{filename}")
def download_deliverable(
    report_id: str = PathParam(...),
    filename: str = PathParam(...),
    user=Depends(get_current_user_with_session),
):
    """Serve a single deliverable file, scoped to the caller's company."""
    company_id = user["session"].get("active_company_id")
    if not company_id:
        raise HTTPException(400, "No active company")

    # Guard against path traversal - only allow plain file/dir names.
    if "/" in filename or "\\" in filename or ".." in filename or ".." in report_id:
        raise HTTPException(400, "Invalid path")

    file_path = (_STORAGE_ROOT / company_id / report_id / filename).resolve()
    company_root = (_STORAGE_ROOT / company_id).resolve()
    # Final safety net: resolved path must stay inside the company's folder.
    if not str(file_path).startswith(str(company_root)):
        raise HTTPException(403, "Access denied")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    media_type = _MEDIA_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
    # Inline for text/markdown (viewable); attachment for spreadsheets (download).
    disposition = "attachment" if file_path.suffix.lower() in (".xlsx", ".csv") else "inline"
    return FileResponse(
        file_path,
        media_type=media_type,
        filename=filename,
        content_disposition_type=disposition,
    )
