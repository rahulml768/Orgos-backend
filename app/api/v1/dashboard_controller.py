from fastapi import APIRouter, Depends
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success
from app.core.logger import get_logger

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
log = get_logger(__name__)


@router.get("/")
def get_dashboard(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    data = container.dashboard.get_dashboard(company_id=company_id)
    return success(data=data)
