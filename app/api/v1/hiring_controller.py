"""Hiring pipeline API - requisitions, candidates, listings, entitlements.

Thin HTTP layer over HiringService (the same engine the HR agents drive).
Stage-moving endpoints exist so the OWNER can also run the pipeline by hand
from the hiring board; the risky transitions keep their guards (deploy stays
blocked until the offer approval is approved - enforced in the service).
"""

from typing import Optional

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from pydantic import BaseModel

from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.core.logger import get_logger
from app.services.hiring_service import HiringService
from app.repositories.entitlement_repository import EntitlementRepository
from app.repositories.company_repository import CompanyRepository

router = APIRouter(prefix="/hiring", tags=["hiring"])
log = get_logger(__name__)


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


# ── Careers page: publishing (owner) ──────────────────────────────────────────

class PublishRequisitionRequest(BaseModel):
    description: Optional[str] = None       # the copy a candidate reads
    location: Optional[str] = None
    employment_type: Optional[str] = None   # e.g. Full-time, Contract - free text, shown as given
    slug: Optional[str] = None              # only used the first time a role is published


@router.post("/requisitions/{requisition_id}/publish")
def publish_requisition(
    body: PublishRequisitionRequest,
    requisition_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Put a role on the public careers page. Deliberately separate from opening the
    requisition: 'we are hiring for this' and 'this text is ready to be read by the
    internet' are two different decisions, and only the second one is irreversible."""
    result = _svc().publish_requisition(
        _company(auth), requisition_id,
        description=body.description, location=body.location,
        employment_type=body.employment_type, slug=body.slug,
    )
    if result.get("error"):
        return error(result["error"], status_code=400)

    # The company's own public address is minted here rather than at signup: it only has
    # to exist the moment something of this company's becomes public, and that is now.
    company = _companies.find_one(id=_company(auth))
    company_slug = _companies.ensure_public_slug(company) if company else None
    result["company_slug"] = company_slug
    result["careers_path"] = (f"/careers/{company_slug}/{result['slug']}"
                              if company_slug and result.get("slug") else None)
    return success(data=result, message="Role is live on your careers page")


@router.delete("/requisitions/{requisition_id}/publish")
def unpublish_requisition(
    requisition_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    result = _svc().unpublish_requisition(_company(auth), requisition_id)
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Role removed from the careers page")


# ── Careers page: public (no auth) ────────────────────────────────────────────
# Everything here is reachable by anyone with the workspace id, so it serves only
# published roles and only the fields _public_job_view names.

# A public form invites junk, so the same two cheap guards the lead endpoint uses: a
# honeypot field a real applicant never sees, and a per-IP ceiling. Neither stops a
# determined attacker - they stop the noise that would otherwise bury real applicants.
_MAX_APPLIES_PER_IP_PER_HOUR = 10
_recent_applies: dict[str, list[float]] = {}
_companies = CompanyRepository()


def _rate_limited(ip: str) -> bool:
    import time
    now = time.time()
    hits = [t for t in _recent_applies.get(ip, []) if now - t < 3600]
    hits.append(now)
    _recent_applies[ip] = hits[-100:]
    return len(hits) > _MAX_APPLIES_PER_IP_PER_HOUR


def _resolve_company(ref: str) -> dict | None:
    """A careers URL names the company by its public slug (/careers/acme-inc). The raw
    workspace id still resolves, because the blog and the demo form already address this
    company that way and a public route that only half-works is worse than either."""
    ref = (ref or "").strip()
    if not ref:
        return None
    company = _companies.get_by_public_slug(ref)
    if company:
        return company
    try:
        return _companies.find_one(id=ref)
    except Exception:
        # A slug that is not a uuid makes Postgres reject the id comparison outright.
        return None


def _company_brand(company: dict) -> dict:
    """What a careers page may say about the company. Named field by field: the row also
    holds the owner id, internal knowledge and guardrails."""
    return {
        "slug": company.get("public_slug"),
        "name": company.get("name"),
        "description": company.get("description"),
        "website": company.get("website"),
        "industry": company.get("industry"),
    }


@router.get("/public/{company_ref}/jobs")
def list_public_jobs(company_ref: str = Path(...)):
    """Everything a careers page needs in one call: whose page it is, and what is open."""
    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)
    return success(data={"company": _company_brand(company),
                         "jobs": _svc().public_jobs(company["id"])})


@router.get("/public/{company_ref}/jobs/{slug}")
def get_public_job(company_ref: str = Path(...), slug: str = Path(...)):
    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)
    job = _svc().public_job(company["id"], slug)
    if not job:
        return error("Role not found", code="NOT_FOUND", status_code=404)
    return success(data={"company": _company_brand(company), "job": job})


@router.post("/public/{company_ref}/jobs/{slug}/apply")
def apply_to_public_job(
    request: Request,
    company_ref: str = Path(...),
    slug: str = Path(...),
    body: dict = Body(...),
):
    """Careers-page form → a candidate in that company's hiring pipeline. No auth by design."""
    if body.get("website") or body.get("_hp"):        # honeypot - people leave it empty
        return success(data={"applied": True})        # look successful; store nothing
    ip = (request.client.host if request.client else "") or "unknown"
    if _rate_limited(ip):
        return error("Too many applications from here, try again later",
                     code="RATE_LIMITED", status_code=429)
    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)

    result = _svc().apply_to_job(company["id"], slug, body)
    if result.get("error"):
        return error(result["error"], code="APPLY_FAILED", status_code=400)
    # A duplicate reads as success to the applicant - they did apply, and telling them
    # otherwise only invites a third attempt.
    return success(data={"applied": True})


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
