from fastapi import APIRouter, Depends, Path, Query
from app.schemas.workspace_schema import WorkspaceCompleteRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _rbac_context(auth: dict) -> tuple[dict | None, str | None]:
    session = auth.get("session") or {}
    user_id = session.get("user_id")
    rbac = session.get("workspace_access")
    return rbac, user_id


@router.get("/")
def list_workspaces(
    tab: str = Query("active", pattern="^(active|done|all)$"),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    rbac, user_id = _rbac_context(auth)
    items = container.workspace.list_workspaces(
        company_id, tab=tab, rbac=rbac, user_id=user_id,
    )
    return success(data=items)


@router.get("/{workspace_id}")
def get_workspace(
    workspace_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    rbac, user_id = _rbac_context(auth)
    ws = container.workspace.get_workspace(
        company_id, workspace_id, rbac=rbac, user_id=user_id,
    )
    if not ws:
        return error("Workspace not found", status_code=404)
    return success(data=ws)


@router.post("/{workspace_id}/complete")
def complete_workspace(
    workspace_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    _body: WorkspaceCompleteRequest | None = None,
):
    company_id = auth["session"]["active_company_id"]
    ws = container.workspace.complete_workspace(company_id, workspace_id)
    if not ws:
        return error("Workspace not found", status_code=404)
    return success(data=ws)
