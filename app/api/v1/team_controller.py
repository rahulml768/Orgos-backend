from fastapi import APIRouter, Depends, Query

from app.core.dependencies import get_current_user_with_session, get_rbac_context, require_full_access, require_permission
from app.core.response import success
from app.services.company import workspace_activity

router = APIRouter(tags=["team"])


@router.get("/team/members")
def list_members(auth: dict = Depends(get_current_user_with_session),
                 rbac: dict = Depends(get_rbac_context)):
    """The workspace's people and pending invitations. Same permission as inviting."""
    require_permission(rbac, "team.invite")
    return success(data=workspace_activity.members(auth["session"]["active_company_id"], auth.get("user_id")))


@router.get("/activity")
def activity(
    limit: int = Query(40, ge=1, le=100),
    before: str | None = Query(None),
    department_id: str | None = Query(None),
    kind: str | None = Query(None, pattern="^(task|approval|team|action)$"),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """What happened in the workspace, newest first. Whole-workspace view, so full access only."""
    require_full_access(rbac)
    return success(data=workspace_activity.feed(
        auth["session"]["active_company_id"], limit=limit, before=before,
        department_id=department_id, kind=kind))
