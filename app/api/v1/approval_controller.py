from fastapi import APIRouter, Depends, Path, Query
from typing import Optional
from app.schemas.approval_schema import UpdateApprovalRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session, get_rbac_context
from app.core.response import success
from app.core.exceptions import ForbiddenException

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("/")
def list_approvals(
    status: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    approvals = container.approval.get_approvals(
        company_id, status, user_id=auth["user_id"], rbac=rbac,
    )
    return success(data=approvals)


@router.patch("/{approval_id}")
def review_approval(
    body: UpdateApprovalRequest,
    approval_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    try:
        result = container.approval.review_approval(
            approval_id,
            company_id,
            body.status,
            body.feedback,
            reviewer_id=auth["user_id"],
            rbac=rbac,
            edited_inputs=body.edited_inputs,
        )
    except ForbiddenException as e:
        from app.core.response import error
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=result)
