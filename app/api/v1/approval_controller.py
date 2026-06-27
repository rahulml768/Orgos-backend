from fastapi import APIRouter, Depends, Path, Query
from typing import Optional
from app.schemas.approval_schema import UpdateApprovalRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("/")
def list_approvals(
    status: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    approvals = container.approval.get_approvals(company_id, status)
    return success(data=approvals)


@router.patch("/{approval_id}")
def review_approval(
    body: UpdateApprovalRequest,
    approval_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    result = container.approval.review_approval(approval_id, company_id, body.status, body.feedback)
    return success(data=result)
