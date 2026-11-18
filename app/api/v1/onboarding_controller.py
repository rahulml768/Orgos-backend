from fastapi import APIRouter, Depends, File, HTTPException, Path, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from app.schemas.company_schema import (
    AddModulesRequest, AnswerGapsRequest, BrandReviewRequest, CreateCompanyRequest,
    InstallDepartmentsRequest,
)
from app.core.container import container
from app.core.dependencies import (
    get_current_user, get_current_user_with_profile, get_current_user_with_session,
    require_full_access_ctx,
)
from app.core.response import error, success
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
        modules=body.modules,
    )
    if any(dept.get('name') == 'Marketing' for dept in installed):
        # Keep the array response used by onboarding; attach navigation metadata
        # only to Marketing. A chat outage must not turn a successful install into an error.
        from app.services.company.growth_plan_service import open_plan_thread
        session_id = open_plan_thread(company_id)
        if session_id:
            installed = [dict(dept, setup_session_id=session_id) if dept.get('name') == 'Marketing'
                         else dept for dept in installed]
    return success(data=installed, message=f"{len(installed)} department(s) installed")


@router.get("/departments/marketing/modules")
def marketing_modules(auth: dict = Depends(get_current_user_with_session)):
    """Marketing's modules for this company: which are installed and which can still be added."""
    return success(data=container.onboarding.marketing_modules(auth["session"]["active_company_id"]))


@router.post("/departments/marketing/modules")
def add_marketing_modules(body: AddModulesRequest, auth: dict = Depends(get_current_user_with_session),
                          _rbac: dict = Depends(require_full_access_ctx)):
    """Add modules to the Marketing team that is already installed. Nobody there is touched."""
    data = container.onboarding.add_marketing_modules(
        auth["session"]["active_company_id"], body.modules)
    return success(data=data, message=f"{len(data.get('added') or [])} people added")


@router.get("/learned")
def onboarding_learned(auth: dict = Depends(get_current_user_with_session)):
    """What we read about this company at signup - shown, not narrated.

    Sits under /onboarding because that is what produced it, and it is polled by the
    empty chat screen while the background research is still running.
    """
    from app.services.company.onboarding_learned_service import learned
    company_id = auth["session"]["active_company_id"]
    return success(data=learned(company_id))


@router.post("/gaps")
def answer_gaps(body: AnswerGapsRequest, auth: dict = Depends(get_current_user_with_session),
                _rbac: dict = Depends(require_full_access_ctx)):
    """Close the gaps the site left - "Pricing: not stated" - right on the screen that
    listed them, instead of only by telling Alex in chat.

    Written straight into the fact sheet under the founder's own header, word for word, so
    the writers and the comment classifier answer from it on their next read. Returns the
    refreshed `learned` payload, so the screen redraws with the gap gone.
    """
    from app.services.company.onboarding_learned_service import learned
    from app.services.memory.company_knowledge_service import record_founder_facts

    company_id = auth["session"]["active_company_id"]
    saved = record_founder_facts(company_id, [a.model_dump() for a in body.answers])
    if saved is None:
        return error("Could not save those answers - try again in a moment.",
                     code="GAPS_NOT_SAVED", status_code=500)
    return success(data=learned(company_id), message="Saved to your company facts")


@router.post("/documents")
async def upload_document(file: UploadFile = File(...),
                          auth: dict = Depends(get_current_user_with_session),
                          _rbac: dict = Depends(require_full_access_ctx)):
    """A pitch deck, pricing sheet or one-pager, read into the fact sheet.

    The fallback for a site the crawler cannot read, and the fix for one that never states
    a price. Read synchronously: the founder is waiting to see what we took from it, and
    the response carries exactly that.
    """
    from app.services.company import company_document_service as docs
    from app.services.company.onboarding_learned_service import learned

    company_id = auth["session"]["active_company_id"]
    data = await file.read(docs.MAX_BYTES + 1)
    try:
        result = await run_in_threadpool(docs.ingest, company_id, file.filename or "", data)
    except ValueError as e:
        return error(str(e), code="DOCUMENT_REJECTED", status_code=400)
    learned_now = await run_in_threadpool(learned, company_id)
    return success(data={**result, "learned": learned_now},
                   message=f"Read {len(result['facts'])} facts from {result['filename']}")


@router.delete("/documents/{filename}")
def remove_document(filename: str = Path(...),
                    auth: dict = Depends(get_current_user_with_session),
                    _rbac: dict = Depends(require_full_access_ctx)):
    from app.services.company import company_document_service as docs
    from app.services.company.onboarding_learned_service import learned

    company_id = auth["session"]["active_company_id"]
    if not docs.remove(company_id, filename):
        raise HTTPException(404, "No document by that name in your company facts")
    return success(data=learned(company_id), message="Document removed")


@router.get("/brand")
def get_brand(auth: dict = Depends(get_current_user_with_session)):
    """The brand onboarding set from the site - strategy, look and voice - for the founder
    to confirm or correct. `status` is "working" while the research is still running."""
    from app.services.company import brand_review_service as brand
    return success(data=brand.get(auth["session"]["active_company_id"]))


@router.patch("/brand")
def review_brand(body: BrandReviewRequest,
                 auth: dict = Depends(get_current_user_with_session),
                 _rbac: dict = Depends(require_full_access_ctx)):
    """"Looks right" (`confirm: true`) or an edit. Edits are written into the same records
    every writer and the designer read, and survive later re-reads of the site."""
    from app.services.company import brand_review_service as brand

    company_id = auth["session"]["active_company_id"]
    changes = body.model_dump(exclude_none=True)
    if body.strategy is not None:
        changes["strategy"] = body.strategy.model_dump(exclude_none=True)
    if "voice_pick" in body.model_fields_set:   # null is a pick taken back, not a field left out
        changes["voice_pick"] = body.voice_pick.model_dump() if body.voice_pick else None
    try:
        data = brand.update(company_id, changes)
    except brand.BrandNotReady as e:
        return error(str(e), code="BRAND_NOT_READY", status_code=409)
    except ValueError as e:
        return error(str(e), code="BRAND_EDIT_REJECTED", status_code=400)
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"brand review: snapshot not invalidated: {e}")
    return success(data=data, message="Brand confirmed" if body.confirm else "Brand updated")


@router.post("/brand/voice-samples")
def brand_voice_samples(auth: dict = Depends(get_current_user_with_session),
                        _rbac: dict = Depends(require_full_access_ctx)):
    """Three ways of saying what the company does, in three voices, for the founder to pick the one
    that sounds like them. Written once and kept; optional to answer."""
    from app.services.company import brand_review_service as brand
    try:
        data = brand.make_voice_samples(auth["session"]["active_company_id"])
    except brand.BrandNotReady as e:
        return error(str(e), code="BRAND_NOT_READY", status_code=409)
    except ValueError as e:
        return error(str(e), code="VOICE_SAMPLES_FAILED", status_code=502)
    return success(data=data, message="Sample lines ready")


@router.get("/brand/logo")
def brand_logo(auth: dict = Depends(get_current_user_with_session)):
    from app.services.company import brand_review_service as brand
    path = brand.logo_file(auth["session"]["active_company_id"])
    if not path:
        raise HTTPException(404, "No logo captured yet")
    # no-store: the URL stays the same when the founder uploads a new one.
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/brand/logo")
async def upload_brand_logo(file: UploadFile = File(...),
                            auth: dict = Depends(get_current_user_with_session),
                            _rbac: dict = Depends(require_full_access_ctx)):
    """Replace the logo read off the site with the founder's own. Kept in storage, so it
    survives deploys, and never overwritten by a later re-read of the site."""
    from app.services.company import brand_logo_service as logos
    from app.services.company import brand_review_service as brand

    company_id = auth["session"]["active_company_id"]
    data = await file.read(logos.MAX_BYTES + 1)
    try:
        out = await run_in_threadpool(logos.save_founder_logo, company_id, data)
    except ValueError as e:
        return error(str(e), code="LOGO_REJECTED", status_code=400)
    review = await run_in_threadpool(brand.get, company_id)
    return success(data={**review, "logo_persisted": out["persisted"]},
                   message="Logo updated")


@router.patch("/complete")
def complete_onboarding(auth: dict = Depends(get_current_user_with_session),
                        _rbac: dict = Depends(require_full_access_ctx)):
    company_id = auth["session"]["active_company_id"]
    result = container.onboarding.complete_onboarding(company_id=company_id)
    return success(data=result, message="Onboarding completed")
