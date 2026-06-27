from fastapi import APIRouter, Depends
from app.schemas.company_schema import UpdateCompanyProfileRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success
from app.core.logger import get_logger

router = APIRouter(prefix="/company", tags=["company"])
log = get_logger(__name__)


@router.get("/profile")
def get_company_profile(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    profile = container.company.get_profile(company_id=company_id)
    return success(data=profile)


@router.patch("/profile")
def update_company_profile(
    body: UpdateCompanyProfileRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    payload = body.model_dump(exclude_unset=True)
    profile = container.company.save_profile(company_id=company_id, data=payload)
    return success(data=profile, message="Company profile updated")
