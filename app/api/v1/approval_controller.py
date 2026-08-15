from fastapi import APIRouter, Depends, Path, Query
from typing import Optional
from app.schemas.approval_schema import ReviseApprovalRequest, UpdateApprovalRequest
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


@router.post("/{approval_id}/revise")
def revise_approval(
    body: ReviseApprovalRequest,
    approval_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Edit a pending approval instead of only approving or rejecting it.

    Deliberately NOT part of the review endpoint. Reviewing is a decision and closes the
    approval; this leaves it open, and folding the two together would put "send it" one
    mistyped field away from "change the wording".
    """
    company_id = auth["session"]["active_company_id"]
    updated = container.approval.revise_approval(
        approval_id, company_id,
        body=body.body, instruction=body.instruction,
        reviewer_id=auth.get("user_id"),
    )
    if not updated:
        # One message for every reason: already decided, not found, nothing usable came
        # back from the redraft. The caller's next move is the same in all of them.
        return success(data=None, message="Could not revise this approval - it may "
                                          "already have been decided.")
    return success(data=updated, message="Updated. It is still waiting on you.")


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
