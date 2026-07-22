"""Hiring pipeline API - requisitions, candidates, listings, entitlements.

Thin HTTP layer over HiringService (the same engine the HR agents drive).
Stage-moving endpoints exist so the OWNER can also run the pipeline by hand
from the hiring board; the risky transitions keep their guards (deploy stays
blocked until the offer approval is approved - enforced in the service).
"""

from typing import Optional

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel

from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.services.hiring_service import HiringService
from app.repositories.entitlement_repository import EntitlementRepository

router = APIRouter(prefix="/hiring", tags=["hiring"])


def _svc() -> HiringService:
    return HiringService()


def _company(auth: dict) -> str:
    return auth["session"]["active_company_id"]


# ── Requisitions ──────────────────────────────────────────────────────────────

class CreateRequisitionRequest(BaseModel):
    title: str
    target_department_id: Optional[str] = None
    hr_department_id: Optional[str] = None
    hire_type: str = "either"
    role_slug: Optional[str] = None
    mission: Optional[str] = None
    headcount: int = 1


@router.get("/requisitions")
def list_requisitions(
    status: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    return success(data=_svc().list_requisitions(_company(auth), status))


@router.post("/requisitions")
def create_requisition(
    body: CreateRequisitionRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    req = _svc().open_requisition(
        _company(auth), body.title,
        hr_department_id=body.hr_department_id,
        target_department_id=body.target_department_id,
        role_spec={"mission": body.mission} if body.mission else {},
        hire_type=body.hire_type, role_slug=body.role_slug,
        headcount=body.headcount, created_by="owner",
    )
    if not req:
        return error("Failed to create requisition", status_code=500)
    return success(data=req, message="Requisition opened")


@router.get("/requisitions/{requisition_id}/pipeline")
def get_pipeline(
    requisition_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    return success(data=_svc().pipeline(requisition_id))


@router.get("/report")
def company_report(auth: dict = Depends(get_current_user_with_session)):
    return success(data=_svc().company_report(_company(auth)))


# ── Listings (the pool) ───────────────────────────────────────────────────────

class CreateListingRequest(BaseModel):
    title: str
    kind: str  # human | native_agent | external_agent
    source: str = "manual"
    profile: dict = {}
    vendor: Optional[str] = None
    price_amount: Optional[float] = None   # user-set; never invented
    price_currency: str = "USD"
    price_period: str = "month"
    endpoint: Optional[dict] = None


@router.get("/listings")
def list_listings(
    kind: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    return success(data=_svc().list_pool(_company(auth), kind))


@router.post("/listings")
def create_listing(
    body: CreateListingRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    row = _svc().post_listing(
        _company(auth), body.title, body.kind, source=body.source,
        profile=body.profile, vendor=body.vendor,
        price_amount=body.price_amount, price_currency=body.price_currency,
        price_period=body.price_period, endpoint=body.endpoint,
    )
    if not row:
        return error("Failed to create listing", status_code=500)
    return success(data=row, message="Listing added to the pool")


# ── Candidates + stage moves ──────────────────────────────────────────────────

class AddCandidateRequest(BaseModel):
    listing_id: Optional[str] = None
    name: Optional[str] = None
    kind: str = "human"
    source: str = "manual"
    profile: dict = {}


class ScoreRequest(BaseModel):
    score: float
    passed: bool
    notes: str = ""


class OfferRequest(BaseModel):
    terms: dict = {}  # provided values only - blanks are flagged, never guessed


class OnboardRequest(BaseModel):
    ramp_plan: str = ""
    first_task: str = ""


@router.post("/requisitions/{requisition_id}/candidates")
def add_candidate(
    body: AddCandidateRequest,
    requisition_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    svc = _svc()
    if body.listing_id:
        cand = svc.add_candidate_from_listing(requisition_id, body.listing_id)
    else:
        if not (body.name or "").strip():
            return error("name or listing_id required", status_code=400)
        cand = svc.add_candidate(_company(auth), requisition_id, name=body.name,
                                 kind=body.kind, source=body.source, profile=body.profile)
    if not cand:
        return error("Failed to add candidate", status_code=500)
    return success(data=cand, message="Candidate added")


@router.post("/candidates/{candidate_id}/screen")
def screen_candidate(
    body: ScoreRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    row = _svc().screen_candidate(candidate_id, score=body.score,
                                  passed=body.passed, notes=body.notes)
    return success(data=row)


@router.post("/candidates/{candidate_id}/interview")
def interview_candidate(
    body: ScoreRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    row = _svc().interview_candidate(candidate_id, score=body.score,
                                     passed=body.passed, notes=body.notes)
    return success(data=row)


@router.post("/candidates/{candidate_id}/offer")
def make_offer(
    body: OfferRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    row = _svc().make_offer(candidate_id, terms=body.terms, created_by="owner")
    return success(data=row, message="Offer recorded - hire approval raised")


@router.post("/candidates/{candidate_id}/deploy")
def deploy_hire(
    candidate_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    svc = _svc()
    # deploy_hire commits the hire (mark_hired) itself, but ONLY after the approval gate
    # passes - so a blocked deploy no longer strands the candidate in 'hired'.
    result = svc.deploy_hire(candidate_id)
    if result.get("blocked"):
        return error(result.get("reason") or "Deploy blocked", status_code=409)
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Hire deployed")


@router.post("/candidates/{candidate_id}/onboard")
def onboard_hire(
    body: OnboardRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    result = _svc().onboard_hire(candidate_id, ramp_plan=body.ramp_plan,
                                 first_task=body.first_task)
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Hire onboarded")


# ── Entitlements (paid external agents) ───────────────────────────────────────

class EntitlementStatusRequest(BaseModel):
    status: str  # active | paused


@router.get("/entitlements")
def list_entitlements(auth: dict = Depends(get_current_user_with_session)):
    return success(data=EntitlementRepository().list_for_company(_company(auth)))


@router.post("/external-agents/{employee_id}/status")
def set_external_status(
    body: EntitlementStatusRequest,
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    if body.status not in ("active", "paused"):
        return error("status must be 'active' or 'paused'", status_code=400)
    result = _svc().set_external_agent_status(employee_id, body.status)
    if result.get("error"):
        return error(result["error"], status_code=404)
    return success(data=result)


@router.delete("/external-agents/{employee_id}")
def remove_external_agent(
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Owner-only action by design: cancel the subscription, deactivate the agent,
    and purge every memory row it wrote - nothing learned is retained."""
    result = _svc().remove_external_agent(_company(auth), employee_id)
    return success(data=result, message="External agent removed; memory purged")
