"""AI visibility over HTTP: thin handlers, the rules live in VisibilityService."""
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.dependencies import get_current_user_with_session, get_rbac_context, require_full_access
from app.core.response import error, success
from app.services.ai_visibility.service import VisibilityError, VisibilityService

router = APIRouter(prefix="/ai-visibility", tags=["ai-visibility"])


class UpdateVisibilityRequest(BaseModel):
    questions: Optional[List[str]] = Field(None, max_length=30)
    competitors: Optional[List[str]] = Field(None, max_length=8)
    enabled: Optional[bool] = None


@router.get("/")
def visibility_status(auth: dict = Depends(get_current_user_with_session)):
    return success(data=VisibilityService().status(auth["session"]["active_company_id"]))


@router.post("/start")
def start_tracking(auth: dict = Depends(get_current_user_with_session), rbac: dict = Depends(get_rbac_context)):
    """Starting spends on the engines every week, so it is the workspace owner's call."""
    require_full_access(rbac)
    try:
        return success(data=VisibilityService().start(auth["session"]["active_company_id"]))
    except VisibilityError as e:
        return error(str(e), code="AI_VISIBILITY", status_code=400)


@router.patch("/")
def update_tracking(body: UpdateVisibilityRequest, auth: dict = Depends(get_current_user_with_session),
                    rbac: dict = Depends(get_rbac_context)):
    require_full_access(rbac)
    try:
        return success(data=VisibilityService().update(
            auth["session"]["active_company_id"], questions=body.questions,
            competitors=body.competitors, enabled=body.enabled))
    except VisibilityError as e:
        return error(str(e), code="AI_VISIBILITY", status_code=400)
