from fastapi import APIRouter, Depends, Path, Query
from typing import Optional
from app.schemas.approval_schema import PublishPostRequest, ReviseApprovalRequest, UpdateApprovalRequest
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


# X's own limit; a longer post is refused by X, so it is refused here with the reason.
_X_MAX = 280


@router.post("/publish-post")
def publish_post(
    body: PublishPostRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Publish a drafted post now, on the founder's click.

    The click is the approval: it is recorded as one (so the activity log, the audit trail and
    the posted link all exist like for any other post) and approved by the person who clicked, which
    runs the same publisher an approval from the queue would. Only X has a publisher of our own;
    other platforms are published through their approval cards.
    """
    from app.core.response import error
    company_id = auth["session"]["active_company_id"]
    platform = (body.platform or "").strip().lower()
    if platform not in ("twitter", "x"):
        return error("Publishing from here is only available for X for now - use the approval for this platform.",
                     code="UNSUPPORTED_PLATFORM", status_code=400)
    copy = (body.post_copy or "").strip()
    if not copy:
        return error("There is no post text to publish.", code="EMPTY_POST", status_code=400)
    if len(copy) > _X_MAX:
        return error(f"This post is {len(copy)} characters; X allows {_X_MAX}. Shorten it first.",
                     code="TOO_LONG", status_code=400)
    asset_id = (body.asset_id or "").strip() or None
    approvals = container.approval
    row = approvals.request_approval(
        company_id=company_id,
        title=f"Publish X post{f': {body.campaign}' if body.campaign else ''}",
        type="social_post",
        payload={"company_id": company_id, "platform": "twitter", "post_copy": copy,
                 "asset_id": asset_id, "publish_now": True, "campaign": body.campaign},
        risk_level="medium",
        created_by="You",
    )
    if not row:
        return error("Could not record the post for publishing.", code="NOT_RECORDED", status_code=500)
    try:
        result = approvals.review_approval(row["id"], company_id, "approved", None,
                                           reviewer_id=auth["user_id"], rbac=rbac)
    except ForbiddenException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data={"approval_id": row["id"], "approval": result})
