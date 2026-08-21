"""
Deliverables API - serve downloadable deliverable files (blog .md, CSV/xlsx tables)
produced by content/marketing agents.

Files live on disk at: storage/research/{company_id}/{report_id}/{filename}
Access is scoped to the caller's active company - the company_id comes from the
authenticated session, never the URL, so users can only fetch their own files.
"""

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam
from fastapi.responses import FileResponse

from app.core.dependencies import get_current_user_with_session
from app.core.logger import get_logger
from app.services.content import deliverable_files

log = get_logger(__name__)
router = APIRouter(prefix="/deliverables", tags=["deliverables"])

#: Refusal reason -> HTTP status. The reasons themselves live with the path rules, so
#: this endpoint no longer keeps its own copy of what is and is not allowed.
_STATUS = {"no company": 400, "invalid path": 400, "access denied": 403, "not found": 404}


@router.get("/{report_id}/{filename}")
def download_deliverable(
    report_id: str = PathParam(...),
    filename: str = PathParam(...),
    user=Depends(get_current_user_with_session),
):
    """Serve a single deliverable file, scoped to the caller's company."""
    # The company comes from the session, never the URL - that is what stops one company
    # fetching another's files by editing a path.
    company_id = user["session"].get("active_company_id")
    try:
        file_path = deliverable_files.resolve(company_id, report_id, filename)
    except deliverable_files.DeliverableAccessError as e:
        raise HTTPException(_STATUS.get(e.reason, 400), e.reason.capitalize())

    media_type = deliverable_files.media_type(filename)
    # Inline for text/markdown (viewable); attachment for spreadsheets (download).
    disposition = "attachment" if file_path.suffix.lower() in (".xlsx", ".csv") else "inline"
    return FileResponse(
        file_path,
        media_type=media_type,
        filename=filename,
        content_disposition_type=disposition,
    )
