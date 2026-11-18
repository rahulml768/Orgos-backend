from fastapi import APIRouter, Depends
from app.schemas.company_schema import UpdateCompanyProfileRequest, CompanyGuardrailsRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session, get_rbac_context, require_full_access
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


@router.post("/competitors/search")
def search_competitors_again(auth: dict = Depends(get_current_user_with_session),
                             rbac: dict = Depends(get_rbac_context)):
    """Look for competitors again, in the background; new ones are added to the list."""
    require_full_access(rbac)
    from app.services.content import competitor_refresh
    return success(data=competitor_refresh.start(auth["session"]["active_company_id"]))


@router.get("/competitors/search")
def competitor_search_status(auth: dict = Depends(get_current_user_with_session)):
    from app.services.content import competitor_refresh
    return success(data=competitor_refresh.status(auth["session"]["active_company_id"]))


@router.get("/public/{company_id}/logo")
def public_company_logo(company_id: str):
    """The company's logo as an image, for the emails its team sends. A logo is a public
    mark taken from the company's own site; the id is not guessable, and nothing else about
    the company is served here. Email clients will not show a data: URI, which is how a
    logo read off a website is stored."""
    import base64
    import re
    import uuid
    from fastapi import Response
    from fastapi.responses import RedirectResponse
    try:
        uuid.UUID(company_id)
        from app.repositories.company_repository import CompanyRepository
        url = str((CompanyRepository().find_one(id=company_id) or {}).get("logo_url") or "")
    except Exception:
        return Response(status_code=404)
    found = re.match(r"data:(image/(?:png|jpe?g|gif|webp));base64,(.+)", url, re.S)
    if found:
        return Response(content=base64.b64decode(found.group(2)), media_type=found.group(1),
                        headers={"Cache-Control": "public, max-age=86400"})
    if url.startswith("https://"):
        return RedirectResponse(url)
    return Response(status_code=404)


@router.post("/logo/from-website")
def logo_from_website(
    replace: bool = False,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Take the logo from the company's own website. An uploaded logo is kept unless
    `replace` is set. Whole-workspace access only - it changes how the workspace looks."""
    require_full_access(rbac)
    from app.services.company import logo_from_website as logo
    return success(data=logo.set_from_website(auth["session"]["active_company_id"], force=replace))


@router.get("/guardrails")
def get_company_guardrails(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    return success(data=container.company.get_guardrails(company_id))


@router.patch("/guardrails")
def update_company_guardrails(
    body: CompanyGuardrailsRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    saved = container.company.save_guardrails(
        company_id, body.model_dump(exclude_unset=True),
    )
    return success(data=saved, message="Guardrails updated")
