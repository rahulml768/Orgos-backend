"""Company documents API - browse generated deliverables + uploaded files."""

from fastapi import APIRouter, Depends, Query
from typing import Optional

from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/")
def list_documents(
    category: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    """List the company's documents (generated deliverables + uploads), recent first."""
    company_id = auth["session"]["active_company_id"]
    docs = container.document.list_documents(company_id, category=category)
    return success(data=docs)
