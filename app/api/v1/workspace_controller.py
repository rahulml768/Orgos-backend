from fastapi import APIRouter, Depends, Path, Query
from app.schemas.workspace_schema import WorkspaceCommentRequest, WorkspaceCompleteRequest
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


# ── comments ────────────────────────────────────────────────────────────────

_COMMENT_MAX = 4000


def _comments_unavailable(exc: Exception):
    """The database error is for the log, not for the person reading the page."""
    from app.core.logger import get_logger
    get_logger(__name__).error(f"work comments unavailable: {type(exc).__name__}: {exc}")
    return error("Comments are not available yet. Please try again in a little while.",
                 code="COMMENTS_UNAVAILABLE", status_code=503)


def _visible_workspace(auth: dict, workspace_id: str):
    """The workspace if this person may see it - the same check as opening it - else None."""
    company_id = auth["session"]["active_company_id"]
    rbac, user_id = _rbac_context(auth)
    return container.workspace.get_workspace(company_id, workspace_id, rbac=rbac, user_id=user_id)


def _comment_out(row: dict, viewer_id: str | None) -> dict:
    return {"id": row["id"], "author_id": row["author_id"], "author_name": row["author_name"],
            "body": row["body"], "created_at": row["created_at"], "edited_at": row.get("edited_at"),
            "mine": bool(viewer_id) and str(row["author_id"]) == str(viewer_id)}


@router.get("/{workspace_id}/comments")
def list_comments(workspace_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    from app.repositories.work_comment_repository import WorkCommentRepository
    if not _visible_workspace(auth, workspace_id):
        return error("Workspace not found", status_code=404)
    company_id = auth["session"]["active_company_id"]
    try:
        rows = WorkCommentRepository().for_task(company_id, workspace_id)
    except Exception as exc:
        return _comments_unavailable(exc)
    return success(data=[_comment_out(r, auth.get("user_id")) for r in rows])


@router.post("/{workspace_id}/comments")
def add_comment(
    body: WorkspaceCommentRequest,
    workspace_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    from app.repositories.user_repository import UserRepository
    from app.repositories.work_comment_repository import WorkCommentRepository
    ws = _visible_workspace(auth, workspace_id)
    if not ws:
        return error("Workspace not found", status_code=404)
    text = (body.content or "").strip()
    if not text:
        return error("Write something first.", code="EMPTY_COMMENT", status_code=400)
    if len(text) > _COMMENT_MAX:
        return error(f"A comment can be up to {_COMMENT_MAX} characters.", code="TOO_LONG", status_code=400)
    company_id = auth["session"]["active_company_id"]
    user_id = auth.get("user_id")
    name = (UserRepository().get_display_names([user_id]) or {}).get(str(user_id)) or "Someone"
    try:
        row = WorkCommentRepository().add(company_id, workspace_id, user_id, name, text)
    except Exception as exc:
        return _comments_unavailable(exc)
    if not row:
        return error("Could not save the comment.", code="NOT_SAVED", status_code=500)
    try:
        from app.services.company import activity_log
        activity_log.record(company_id, "work_commented", actor_type="human", actor_id=user_id,
                            actor_name=name, entity_type="task", entity_id=workspace_id,
                            entity_title=(ws.get("title") or ws.get("workspace_title") or "")[:120])
    except Exception:
        pass
    return success(data=_comment_out(row, user_id), message="Comment added")


@router.delete("/{workspace_id}/comments/{comment_id}")
def delete_comment(
    workspace_id: str = Path(...),
    comment_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    from app.repositories.work_comment_repository import WorkCommentRepository
    if not _visible_workspace(auth, workspace_id):
        return error("Workspace not found", status_code=404)
    company_id = auth["session"]["active_company_id"]
    repo = WorkCommentRepository()
    try:
        row = repo.get(company_id, comment_id)
    except Exception as exc:
        return _comments_unavailable(exc)
    if not row or str(row["task_id"]) != str(workspace_id):
        return error("Comment not found", status_code=404)
    if str(row["author_id"]) != str(auth.get("user_id")):
        return error("You can delete only your own comments.", code="NOT_YOURS", status_code=403)
    repo.remove(company_id, comment_id)
    return success(data={"id": comment_id}, message="Comment deleted")
