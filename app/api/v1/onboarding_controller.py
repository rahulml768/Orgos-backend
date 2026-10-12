from fastapi import APIRouter, Depends, Query
from app.schemas.company_schema import CreateCompanyRequest, InstallDepartmentsRequest
from app.core.container import container
from app.core.dependencies import (
    get_current_user, get_current_user_with_profile, get_current_user_with_session,
    require_full_access_ctx,
)
from app.core.response import success
from app.core.logger import get_logger

router = APIRouter(prefix="/onboarding", tags=["onboarding"])
log = get_logger(__name__)


@router.post("/company")
def create_company(body: CreateCompanyRequest, auth: dict = Depends(get_current_user_with_profile)):
    user_id = auth["user"]["id"]
    company = container.onboarding.create_company(user_id=user_id, data=body.model_dump())
    return success(data=company, message="Company created", status_code=201)


@router.get("/departments/templates")
def get_department_templates(auth: dict = Depends(get_current_user)):
    templates = container.onboarding.get_department_templates()
    return success(data=templates)


@router.get("/departments/recommend")
def recommend_departments(
    company_name: str = Query(default=""),
    industries: str = Query(default=""),
    company_size: str = Query(default=""),
    auth: dict = Depends(get_current_user),
):
    templates = container.onboarding.get_department_templates()
    dept_names = [t["name"] for t in templates]
    ranked_names = container.onboarding.recommend_departments(
        company_name=company_name,
        industries=industries,
        company_size=company_size,
        available_departments=dept_names,
    )
    # Return templates in AI-ranked order, with a recommended flag for top half
    name_to_template = {t["name"]: t for t in templates}
    top_count = max(1, len(ranked_names) // 2)
    ranked_templates = [
        {**name_to_template[n], "ai_recommended": i < top_count}
        for i, n in enumerate(ranked_names)
        if n in name_to_template
    ]
    return success(data=ranked_templates)


@router.post("/departments/install")
def install_departments(body: InstallDepartmentsRequest, auth: dict = Depends(get_current_user_with_session),
                        _rbac: dict = Depends(require_full_access_ctx)):
    # The founder always passes: creating the company makes them its owner member
    # (OnboardingService.create_company) before any department can be installed.
    company_id = auth["session"]["active_company_id"]
    installed = container.onboarding.install_departments(
        company_id=company_id,
        template_ids=body.template_ids,
    )
    return success(data=installed, message=f"{len(installed)} department(s) installed")


@router.get("/learned")
def onboarding_learned(auth: dict = Depends(get_current_user_with_session)):
    """What we read about this company at signup - shown, not narrated.

    Sits under /onboarding because that is what produced it, and it is polled by the
    empty chat screen while the background research is still running.
    """
    from app.services.company.onboarding_learned_service import learned
    company_id = auth["session"]["active_company_id"]
    return success(data=learned(company_id))


@router.patch("/complete")
def complete_onboarding(auth: dict = Depends(get_current_user_with_session),
                        _rbac: dict = Depends(require_full_access_ctx)):
    company_id = auth["session"]["active_company_id"]
    result = container.onboarding.complete_onboarding(company_id=company_id)
    return success(data=result, message="Onboarding completed")
