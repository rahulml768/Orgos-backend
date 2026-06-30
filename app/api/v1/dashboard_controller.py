from fastapi import APIRouter, Depends
from app.core.container import container
from app.core.dependencies import get_current_user_with_session, get_rbac_context
from app.core.response import success
from app.core.logger import get_logger

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
log = get_logger(__name__)


@router.get("/")
def get_dashboard(
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    user_id = auth.get("user_id")
    data = container.dashboard.get_dashboard(company_id=company_id, rbac=rbac, user_id=user_id)
    return success(data=data)
