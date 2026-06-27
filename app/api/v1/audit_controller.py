from fastapi import APIRouter, Depends, Path, Query
from app.schemas.audit_schema import ReverseActionRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("/actions")
def list_audit_actions(
    workflow_run_id: str | None = Query(None),
    entity_type: str | None = Query(None),
    entity_id: str | None = Query(None),
    limit: int = Query(100, ge=1, le=200),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    rows = container.audit.list_actions(
        company_id,
        workflow_run_id=workflow_run_id,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=limit,
    )
    return success(data=rows)


@router.post("/actions/{audit_id}/reverse")
def reverse_audit_action(
    body: ReverseActionRequest,
    audit_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    user = auth.get("user") or {}
    actor = body.actor_name or user.get("email") or user.get("id") or "user"
    try:
        result = container.audit.reverse(company_id, audit_id, actor_name=actor)
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        return error(str(e), status_code=500)
    return success(data=result, message="Action reversed")
