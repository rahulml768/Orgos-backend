"""Hiring pipeline API - requisitions, candidates, listings, entitlements.

Thin HTTP layer over HiringService (the same engine the HR agents drive).
Stage-moving endpoints exist so the OWNER can also run the pipeline by hand
from the hiring board; the risky transitions keep their guards (deploy stays
blocked until the offer approval is approved - enforced in the service).
"""

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from app.core.dependencies import authed_with, get_current_user_with_session  # noqa: F401
from app.core.response import success, error
from app.core.logger import get_logger
from app.services.hiring.hiring_service import HiringService
from app.repositories.entitlement_repository import EntitlementRepository
from app.repositories.company_repository import CompanyRepository
from app.repositories.requisition_repository import RequisitionRepository

router = APIRouter(prefix="/hiring", tags=["hiring"])
log = get_logger(__name__)


def _svc() -> HiringService:
    return HiringService()


def _company(auth: dict) -> str:
    return auth["session"]["active_company_id"]


def _stage_result(row, message: str | None = None):
    """A stage move, or the reason it was refused - as a 400 rather than a 200 with nothing.

    A refusal returned as success is a button that appears to work: the board does not move,
    no error appears, and the person clicks it again. The reason names the missing step, so
    it can be read straight off the screen.
    """
    if isinstance(row, dict) and row.get("error"):
        return error(row["error"], code="STAGE_REFUSED", status_code=400)
    if row is None:
        return error("candidate not found", code="NOT_FOUND", status_code=404)
    return success(data=row, message=message) if message else success(data=row)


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
    auth: dict = Depends(authed_with("hiring.view")),
):
    return success(data=_svc().list_requisitions(_company(auth), status))


@router.post("/requisitions")
def create_requisition(
    body: CreateRequisitionRequest,
    auth: dict = Depends(authed_with("hiring.manage")),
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
    auth: dict = Depends(authed_with("hiring.view")),
):
    return success(data=_svc().pipeline(requisition_id))


@router.get("/board-stats")
def board_stats(
    days: int = Query(7, ge=1, le=90, description="length of the comparison window"),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """The board's five headline numbers, each with its movement over the last `days`.

    A delta is None where the previous window had nothing to compare against, rather
    than a percentage computed off zero.
    """
    return success(data=_svc().board_stats(_company(auth), days=days))


@router.get("/candidates/{candidate_id}/score")
def candidate_score(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """How this candidate's score was arrived at - checklist arithmetic and AI judgement
    kept apart, so nobody reads the match percentage as a model's opinion."""
    data = _svc().candidate_score(candidate_id)
    if not data:
        return error("candidate not found", code="NOT_FOUND", status_code=404)
    return success(data=data)


# ── Compliance: bias audit, retention, erasure ────────────────────────────────

@router.get("/bias-audit")
def bias_audit(
    days: int = Query(365, ge=30, le=1825, description="look-back window"),
    requisition_id: Optional[str] = Query(None),
    auth: dict = Depends(authed_with("hiring.audit")),
):
    """Selection rates by group at each automated decision point, with the four-fifths
    impact ratio. Groups too small to measure are reported as counts with no rate -
    a percentage over eleven people is noise wearing a decimal point."""
    from app.services.company.bias_audit_service import BiasAuditService
    return success(data=BiasAuditService().report(
        _company(auth), days=days, requisition_id=requisition_id))


@router.post("/candidates/{candidate_id}/repair-intake")
def repair_intake(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """Finish an application whose post-submit steps failed.

    Taking an application spans three systems that share no transaction, so a step can
    fail after the candidate row exists. This retries what is still owed; it is safe to
    call repeatedly, and it says what it could not recover rather than reporting success.
    """
    from app.services.hiring.intake import ApplicationIntake
    result = ApplicationIntake().resume_pending(_company(auth), candidate_id)
    if result.get("error"):
        return error(result["error"], code="NOT_FOUND", status_code=404)
    return success(data=result)


@router.get("/retention")
def retention_policy(auth: dict = Depends(authed_with("hiring.audit"))):
    """How long candidate data is kept here, and who is currently past that."""
    from app.services.hiring.candidate_privacy_service import CandidatePrivacyService
    svc = CandidatePrivacyService()
    company_id = _company(auth)
    return success(data={**svc.policy(company_id), "due": svc.due_for_erasure(company_id)})


@router.post("/retention/sweep")
def retention_sweep(auth: dict = Depends(authed_with("hiring.data.erase"))):
    """Erase everyone past the retention clock. Irreversible; safe to run repeatedly."""
    from app.services.hiring.candidate_privacy_service import CandidatePrivacyService
    return success(data=CandidatePrivacyService().sweep(_company(auth)),
                   message="Retention sweep complete")


@router.post("/candidates/{candidate_id}/erase")
def erase_candidate(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.data.erase")),
):
    """Destroy one candidate's personal data on request.

    Irreversible. The stage they reached and their scores survive as an anonymous
    tombstone, so fairness reporting published earlier does not change retroactively.
    """
    from app.services.hiring.candidate_privacy_service import CandidatePrivacyService
    result = CandidatePrivacyService().erase(
        _company(auth), candidate_id, reason="request",
        requested_by=(auth.get("user") or {}).get("email") or "owner")
    if result.get("error"):
        return error(result["error"], code="ERASE_FAILED", status_code=400)
    return success(data=result, message="Personal data erased")


@router.get("/report")
def company_report(auth: dict = Depends(authed_with("hiring.view"))):
    return success(data=_svc().company_report(_company(auth)))


@router.get("/analytics")
def hiring_analytics(
    requisition_id: Optional[str] = Query(None, description="narrow to one role"),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """Funnel, time-to-hire and source effectiveness - measured, never estimated.
    Every figure carries the sample it came from."""
    from app.services.hiring.hiring_analytics_service import HiringAnalyticsService
    return success(data=HiringAnalyticsService().report(_company(auth), requisition_id))


# ── Hiring process: the steps this company runs ───────────────────────────────
# The board and the settings screen both need to read and write these; the chat card
# writes the same thing through /chat/hiring-process-intake. One service underneath all
# three, so a step saved from the board is the same shape as one saved from chat.


class HiringProcessRequest(BaseModel):
    name: Optional[str] = ""
    steps: list = []
    hire_type: Optional[str] = None
    department_id: Optional[str] = None
    process_id: Optional[str] = None
    make_default: bool = True


@router.get("/processes")
def list_hiring_processes(auth: dict = Depends(authed_with("hiring.view"))):
    """Saved processes, plus everything a UI needs to offer real choices.

    `starter` and `agents` are here so the editor never has to invent either. A company
    with no saved process gets the same skeleton the chat card falls back to rather than an
    empty screen that explains nothing, and the owner picker lists agents that exist in
    this workspace instead of a free-text box where any name can be typed.
    """
    from app.services.hiring.process import (
        CONFIGURABLE_STAGES, INTERVIEW_MODES, STEP_OWNER_TYPES,
    )
    from app.agents.hr.hiring_process_form import STAGE_LABELS
    from app.services.hiring.automation import action_catalog
    from app.services.hiring.process_suggest import spine_starter_steps

    company_id = _company(auth)
    try:
        from app.repositories.agent_repository import AgentRepository

        agents = [{"role": a.get("role"), "name": a.get("name")}
                  for a in (AgentRepository().get_all_by_company(company_id) or [])
                  if a.get("role")]
    except Exception as e:
        log.info(f"agent list for the process editor is unavailable: {e}")
        agents = []

    return success(data={
        "processes": _svc().list_hiring_processes(company_id),
        "starter": spine_starter_steps({"hire_type": "human"}),
        "agents": agents[:60],
        "stages": list(STAGE_LABELS),
        "stage_options": list(CONFIGURABLE_STAGES),
        "interview_modes": list(INTERVIEW_MODES),
        "owner_options": list(STEP_OWNER_TYPES),
        "actions": action_catalog(),
    })


@router.post("/processes")
def save_hiring_process(
    body: HiringProcessRequest,
    auth: dict = Depends(authed_with("hiring.manage")),
):
    result = _svc().save_hiring_process(
        _company(auth), name=body.name or "", steps=body.steps or [],
        hire_type=body.hire_type, department_id=body.department_id,
        process_id=body.process_id, make_default=body.make_default,
        created_by="owner",
    )
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Hiring process saved")


@router.get("/requisitions/{requisition_id}/process")
def get_requisition_process(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    from app.services.hiring.process import HiringProcessService

    req = _svc().get_requisition(requisition_id)
    if not req or req.get("company_id") != _company(auth):
        return error("requisition not found", code="NOT_FOUND", status_code=404)
    return success(data={
        "requisition_id": requisition_id,
        "process": HiringProcessService.process_for(req) or None,
        "required": HiringProcessService.requires_process(req),
        "missing": HiringProcessService.missing_process(req),
    })


@router.put("/requisitions/{requisition_id}/process")
def set_requisition_process(
    body: HiringProcessRequest,
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """Attach steps to ONE role. Kept separate from saving a company process because a
    role that is already running must not be re-cut every time the template changes."""
    req = _svc().get_requisition(requisition_id)
    if not req or req.get("company_id") != _company(auth):
        return error("requisition not found", code="NOT_FOUND", status_code=404)
    result = _svc().attach_hiring_process(
        requisition_id, steps=body.steps or [], name=body.name or "",
        process_id=body.process_id, by="owner")
    if result.get("error"):
        return error(result["error"], status_code=400)
    if body.make_default and body.process_id is None:
        _svc().save_hiring_process(
            _company(auth), name=body.name or "", steps=result["process"]["steps"],
            hire_type=req.get("hire_type"), department_id=req.get("target_department_id"),
            created_by="owner")
    return success(data=result, message="Hiring steps saved")


class CompleteStepRequest(BaseModel):
    step_key: Optional[str] = ""
    #: passed | failed | hold - or the company's own word, which is treated as "carry on".
    #: `hold` keeps them exactly where they are; it is a decision, not an omission.
    outcome: str = "passed"
    notes: Optional[str] = ""
    #: Proceed even though the round's write-ups are not all in. Deliberate and recorded,
    #: rather than a gate that quietly does not apply.
    force: bool = False


@router.post("/candidates/{candidate_id}/step")
def complete_candidate_step(
    body: CompleteStepRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """Mark where a candidate got to in the company's own steps, and move them on."""
    result = _svc().complete_process_step(
        candidate_id, step_key=body.step_key or "", outcome=body.outcome,
        notes=body.notes or "", by="owner", force=body.force)
    if result.get("error"):
        return error(result["error"], code=result.get("code") or "STEP_REFUSED",
                     status_code=400)
    return success(data=result)


@router.post("/candidates/{candidate_id}/lift-hold")
def lift_candidate_hold(
    candidate_id: str = Path(...),
    notes: Optional[str] = Body(None, embed=True),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """Take a candidate off hold, leaving them at the same step.

    Deliberately not "advance". A hold is lifted because the reason for it went away; what
    happens in the round is still a decision somebody has to make.
    """
    result = _svc().lift_process_hold(candidate_id, notes=notes or "", by="owner")
    if result.get("error"):
        return error(result["error"], code=result.get("code") or "LIFT_FAILED",
                     status_code=400)
    return success(data=result, message="Hold lifted")


# ── When this company can interview ──────────────────────────────────────────
# Recorded once, used by everything that proposes a time. Without it, scheduling stays a
# task for a person - the alternative is guessing a time zone on a candidate's behalf.


class SchedulingRequest(BaseModel):
    timezone: Optional[str] = None          # IANA, e.g. Asia/Kolkata
    work_days: Optional[list] = None        # 0 = Monday … 6 = Sunday
    work_start: Optional[str] = None        # "10:00"
    work_end: Optional[str] = None          # "18:00"
    slot_minutes: Optional[int] = None
    lead_time_hours: Optional[int] = None
    horizon_days: Optional[int] = None
    options_offered: Optional[int] = None


@router.get("/scheduling")
def get_scheduling(auth: dict = Depends(authed_with("hiring.view"))):
    from app.services.hiring.scheduling import HiringSchedulingService

    return success(data=HiringSchedulingService().get(_company(auth)))


@router.put("/scheduling")
def save_scheduling(
    body: SchedulingRequest,
    auth: dict = Depends(authed_with("hiring.manage")),
):
    from app.services.hiring.scheduling import HiringSchedulingService

    result = HiringSchedulingService().save(
        _company(auth), body.model_dump(exclude_none=True), by="owner")
    if result.get("error"):
        return error(result["error"], code="SCHEDULING_INVALID", status_code=400)
    return success(data=result, message="Interview hours saved")


@router.get("/scheduling/preview")
def preview_scheduling(
    duration_minutes: int = Query(45, ge=15, le=480),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """The times a candidate would actually be offered, before anyone is sent any."""
    from app.services.hiring.scheduling import HiringSchedulingService

    result = HiringSchedulingService().propose_slots(
        _company(auth), duration_minutes=duration_minutes)
    if result.get("error"):
        return error(result["error"], code=result.get("code"), status_code=400)
    return success(data=result)


# ── Telling the people who already applied ───────────────────────────────────
# Never fires on publish. Somebody chooses it, having first been shown how many people it
# would reach - "we emailed 400 people" is not a thing to find out afterwards.


@router.get("/requisitions/{requisition_id}/talent-pool-alert")
def preview_talent_pool_alert(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """Who this role would be sent to, and who it would skip, before anything is sent."""
    from app.services.hiring.talent_pool_alerts import TalentPoolAlerts

    result = TalentPoolAlerts().send(_company(auth), requisition_id, dry_run=True)
    if result.get("error"):
        return error(result["error"], code=result.get("code"), status_code=400)
    # The addresses themselves are not the point of a preview, and a list of every past
    # applicant's email is not something a count endpoint should hand out.
    result.pop("recipients", None)
    return success(data=result)


@router.post("/requisitions/{requisition_id}/talent-pool-alert")
def send_talent_pool_alert(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.publish")),
):
    """Tell past applicants - not anyone mid-process, not anyone erased - about this role."""
    from app.services.hiring.talent_pool_alerts import TalentPoolAlerts

    company_id = _company(auth)
    company = _companies.find_one(id=company_id) or {}
    slug = _companies.ensure_public_slug(company) if company else None
    req = _svc().get_requisition(requisition_id) or {}
    from app.core.config import FRONTEND_URL

    careers_url = (f"{FRONTEND_URL}/careers/{slug}/{req.get('public_slug')}"
                   if slug and req.get("public_slug") else "")
    result = TalentPoolAlerts().send(
        company_id, requisition_id,
        company_name=company.get("name") or "", careers_url=careers_url)
    if result.get("error"):
        return error(result["error"], code=result.get("code"), status_code=400)
    return success(data=result, message=f"Told {result.get('sent', 0)} past applicants")


# ── The weekly team roster ───────────────────────────────────────────────────

@router.post("/team-report/send")
async def send_team_report(auth: dict = Depends(authed_with("hiring.view"))):
    """Send this week's roster now, rather than waiting for the weekly run."""
    from app.services.team_report_service import TeamReportService

    result = await TeamReportService().send_weekly(_company(auth))
    if not result.get("sent"):
        return error(result.get("reason") or "could not send the roster",
                     code="REPORT_NOT_SENT", status_code=400)
    return success(data=result, message=f"Roster sent to {result.get('to')}")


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
    auth: dict = Depends(authed_with("hiring.publish")),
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
        # The code matters here: a UI that sees PROCESS_REQUIRED can open the steps card
        # instead of showing a sentence and leaving the owner to find it.
        return error(result["error"], code=result.get("code"), status_code=400)

    # The company's own public address is minted here rather than at signup: it only has
    # to exist the moment something of this company's becomes public, and that is now.
    company = _companies.find_one(id=_company(auth))
    company_slug = _companies.ensure_public_slug(company) if company else None
    result["company_slug"] = company_slug
    result["careers_path"] = (f"/careers/{company_slug}/{result['slug']}"
                              if company_slug and result.get("slug") else None)

    # Reaching people who are not already on this company's website. Best-effort on
    # purpose: a job board having a bad afternoon must not stop a role going live on the
    # careers page, which is the one piece of this the company actually owns.
    result["distribution"] = _distribute(company, result.get("requisition"))
    return success(data=result, message="Role is live on your careers page")


def _distribute(company: dict | None, req: dict | None, *, withdraw: bool = False) -> list:
    if not company or not req:
        return []
    try:
        from app.services.distribution import DistributionService

        svc = DistributionService()
        return svc.withdraw(company, req) if withdraw else svc.distribute(company, req)
    except Exception as e:
        log.warning(f"job distribution skipped for {req.get('id')}: {e}")
        return []


@router.delete("/requisitions/{requisition_id}/publish")
def unpublish_requisition(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.publish")),
):
    result = _svc().unpublish_requisition(_company(auth), requisition_id)
    if result.get("error"):
        return error(result["error"], status_code=400)
    company = _companies.find_one(id=_company(auth))
    result["distribution"] = _distribute(company, result.get("requisition"), withdraw=True)
    return success(data=result, message="Role removed from the careers page")


@router.get("/distribution")
def distribution_channels(auth: dict = Depends(authed_with("hiring.view"))):
    """Where roles can go, and the feed addresses to hand to each board."""
    from app.services.distribution import DistributionService

    company = _companies.find_one(id=_company(auth)) or {}
    return success(data=DistributionService().channels(
        _company(auth), company.get("public_slug")))


@router.get("/requisitions/{requisition_id}/distribution")
def distribution_status(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """Where this specific role has been sent, and how far each channel got."""
    from app.services.distribution import DistributionService

    return success(data=DistributionService().status_for(requisition_id))


@router.post("/requisitions/{requisition_id}/distribution/retry")
def distribution_retry(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.publish")),
):
    """Re-run distribution for a role that is already published.

    For the channel that was down when the role went live, and for the board that was
    connected afterwards - neither of which should need unpublishing and republishing.
    """
    company = _companies.find_one(id=_company(auth))
    req = _svc().get_requisition(requisition_id)
    if not req or req.get("company_id") != _company(auth):
        return error("requisition not found", code="NOT_FOUND", status_code=404)
    if not req.get("published_at"):
        return error("publish the role before distributing it", code="NOT_PUBLISHED",
                     status_code=400)
    return success(data=_distribute(company, req), message="Distribution re-run")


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
    return success(data={"company": _company_brand(company), "job": job,
                         "ai_notice": _ai_notice_for(company, slug)})


def _ai_notice_for(company: dict, slug: str) -> dict | None:
    """The automated-screening notice for this role, or None if it cannot be built.

    Served with the job rather than behind its own click, because "before use" is the
    only timing the law accepts and the application form is on this page.
    """
    from app.services.content.ai_notice_service import notice_for_role
    try:
        req = RequisitionRepository().get_by_slug(company["id"], slug)
        return notice_for_role(req, company_name=company.get("name")) if req else None
    except Exception as e:
        log.warning(f"AI notice not built for {slug}: {e}")
        return None


@router.get("/public/{company_ref}/feed.xml")
def public_feed_xml(company_ref: str = Path(...)):
    """The job feed aggregators crawl. Public and unauthenticated by necessity - Indeed
    and Google cannot log in, and that is the entire delivery model.

    Serves exactly what the careers page serves: published, still-hiring roles, through
    the same serializer. There is no second path to job data here that could drift.
    """
    from app.services.distribution import DistributionService

    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)
    xml = DistributionService().feed(company, "xml")
    # Crawlers re-fetch on their own schedule; a short cache keeps a popular feed from
    # being rebuilt per request without letting a taken-down role linger for long.
    return Response(content=xml, media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=600"})


@router.get("/public/{company_ref}/feed.json")
def public_feed_json(company_ref: str = Path(...)):
    """The same feed as JSON, for boards that would rather not parse XML."""
    from app.services.distribution import DistributionService

    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)
    return success(data=DistributionService().feed(company, "json"))


@router.get("/public/{company_ref}/jobs/{slug}/ai-notice")
def public_ai_notice(company_ref: str = Path(...), slug: str = Path(...)):
    """The automated-screening notice on its own, for linking to or printing."""
    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)
    notice = _ai_notice_for(company, slug)
    if not notice:
        return error("Role not found", code="NOT_FOUND", status_code=404)
    return success(data=notice)


_MAX_RESUME_BYTES = 10 * 1024 * 1024


async def _read_application(request: Request) -> tuple[dict, tuple[str, bytes] | None, str | None]:
    """Read an application sent either as a form (with a résumé attached) or as JSON.

    Both are supported because they are genuinely two callers: a careers page posts a
    form because that is how a browser sends a file, while an agent or an importer posts
    JSON. A form without a file is urlencoded rather than multipart, and that is still a
    person applying - reading only multipart would reject them with a parser error.
    Returns (fields, resume, error)."""
    content_type = (request.headers.get("content-type") or "").lower()
    is_form = content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded"))
    if not is_form:
        try:
            body = await request.json()
        except Exception:
            return {}, None, "Could not read that application"
        return (body if isinstance(body, dict) else {}), None, None

    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    # Sent as repeated fields by the browser; JSON callers send a list.
    links = [v for v in form.getlist("links") if isinstance(v, str) and v.strip()]
    if links:
        fields["links"] = links

    # Voluntary self-identification arrives as flat form fields and is lifted into its
    # own object here, so it travels through the service as a separate thing all the way
    # to a separate table - never as loose keys that could be merged into a profile.
    demographics = {key: fields.pop(f"demographic_{key}")
                    for key in ("gender", "race_ethnicity", "disability", "veteran_status")
                    if fields.get(f"demographic_{key}")}
    if demographics:
        fields["demographics"] = demographics

    upload = form.get("resume")
    if upload is None or isinstance(upload, str):
        return fields, None, None
    data = await upload.read()
    if len(data) > _MAX_RESUME_BYTES:
        # Checked here as well as in the storage service: this one keeps an oversized
        # file from being carried any further into the request.
        return fields, None, f"Résumé must be under {_MAX_RESUME_BYTES // (1024 * 1024)} MB"
    if not data:
        return fields, None, None
    from app.services.hiring.candidate_document_service import validate_resume_bytes
    bad = validate_resume_bytes(upload.filename or "resume", data)
    if bad:
        # Refuse BEFORE creating a candidate so a bad attachment doesn't leave a
        # half-finished application the person then can't fix with the same email.
        return fields, None, bad
    return fields, (upload.filename or "resume", data), None


@router.post("/public/{company_ref}/jobs/{slug}/apply")
async def apply_to_public_job(
    request: Request,
    background_tasks: BackgroundTasks,
    company_ref: str = Path(...),
    slug: str = Path(...),
):
    """Careers-page form → a candidate in that company's hiring pipeline. No auth by design."""
    body, resume, read_error = await _read_application(request)
    if read_error:
        return error(read_error, code="APPLY_FAILED", status_code=400)
    if body.get("website") or body.get("_hp"):        # honeypot - people leave it empty
        return success(data={"applied": True})        # look successful; store nothing
    ip = (request.client.host if request.client else "") or "unknown"
    if _rate_limited(ip):
        return error("Too many applications from here, try again later",
                     code="RATE_LIMITED", status_code=429)
    company = _resolve_company(company_ref)
    if not company:
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)

    result = _svc().apply_to_job(company["id"], slug, body, resume=resume)
    if result.get("error"):
        return error(result["error"], code="APPLY_FAILED", status_code=400)

    # Duplicate with a new résumé: still screen (bytes just landed / hold cleared).
    if result.get("duplicate") and not result.get("candidate_id"):
        return success(data={"applied": True, "duplicate": True, "receipt_email": "already"})

    if result.get("duplicate") and not result.get("resume_updated"):
        return success(data={"applied": True, "duplicate": True, "receipt_email": "already"})

    receipt_status = "skipped"
    # Re-apply that only refreshed the résumé: no second confirmation email.
    send_receipt = bool(
        result.get("candidate_id")
        and result.get("applicant_email")
        and not result.get("duplicate")
    )
    # Send the receipt before responding. BackgroundTasks + nested async was silently
    # dropping mail on some hosts; awaiting here makes the UI honest about delivery.
    if send_receipt:
        try:
            import asyncio
            from app.core.email import send_application_received_email

            sent = await asyncio.wait_for(
                send_application_received_email(
                    to=result["applicant_email"],
                    applicant_name=result.get("applicant_name") or "there",
                    role_title=result.get("role_title") or "the role",
                    company_name=company.get("name") or "the company",
                ),
                timeout=12.0,
            )
            receipt_status = "sent" if sent else "failed"
        except Exception as e:
            receipt_status = "failed"
            log.warning(f"application receipt not sent: {e}")
            # Last chance: queue a sync-style retry after the response so a slow SMTP
            # blip does not permanently lose the confirmation.
            try:
                from app.core.email import send_application_received_email as _send

                async def _retry_receipt():
                    await _send(
                        to=result["applicant_email"],
                        applicant_name=result.get("applicant_name") or "there",
                        role_title=result.get("role_title") or "the role",
                        company_name=company.get("name") or "the company",
                    )

                background_tasks.add_task(_retry_receipt)
            except Exception as e2:
                log.warning(f"application receipt retry not queued: {e2}")
        # The receipt is the first thing on the thread, so a reply to it has something to
        # sit under - a message with nothing before it reads as a stranger writing in.
        try:
            from app.repositories.candidate_message_repository import (
                OUTBOUND, CandidateMessageRepository)
            CandidateMessageRepository().record(
                company["id"], result["candidate_id"], direction=OUTBOUND,
                kind="application_received", address=result["applicant_email"],
                subject=f"We received your application - {result.get('role_title') or ''}",
                body="(application receipt)")
        except Exception as e:
            log.warning(f"application receipt not threaded: {e}")

    # Don't make a real applicant wait up to 30 min for the heartbeat. Screen as soon
    # as the row exists; the scheduled tick remains the backstop for anything this
    # misses (worker restart mid-task, model blip, etc.).
    if result.get("candidate_id"):
        def _screen_now(company_id: str = company["id"]) -> None:
            try:
                from app.services.hiring.hiring_tick_service import HiringTick
                out = HiringTick().run_for_company(company_id)
                if out.get("screened") or out.get("held") or out.get("failed"):
                    log.info(f"post-apply hiring screen: {out}")
            except Exception as e:
                log.warning(f"post-apply hiring screen failed: {e}")

        background_tasks.add_task(_screen_now)

    return success(data={
        "applied": True,
        "duplicate": bool(result.get("duplicate")),
        "resume_updated": bool(result.get("resume_updated")),
        "receipt_email": receipt_status if send_receipt or not result.get("duplicate")
        else "already",
    })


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
    auth: dict = Depends(authed_with("hiring.view")),
):
    return success(data=_svc().list_pool(_company(auth), kind))


@router.post("/listings")
def create_listing(
    body: CreateListingRequest,
    auth: dict = Depends(authed_with("hiring.manage")),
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


# ── Talent pool (people, across every role) ───────────────────────────────────

@router.get("/talent")
def search_talent(
    q: Optional[str] = Query(None, description="name, email, location or résumé text"),
    skill: Optional[str] = Query(None, description="a skill from the parsed résumé"),
    min_experience_years: Optional[float] = Query(
        None, ge=0, le=60, description="years of experience, stated or parsed"),
    limit: int = Query(50, ge=1, le=200),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """Everyone this company has ever met, not just who is in a pipeline right now.

    The text search runs in the database; `skill` and `min_experience_years` filter on the
    structured fields the résumé parser writes, so a pool of any size can be narrowed
    without reading it into this process first.
    """
    return success(data=_svc().search_talent(
        _company(auth), q or "", limit=limit,
        skill=skill, min_experience_years=min_experience_years))


@router.get("/talent/{listing_id}")
def talent_history(
    listing_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """One person's whole history: every role they applied to and how far they got."""
    result = _svc().talent_history(_company(auth), listing_id)
    if result.get("error"):
        return error(result["error"], code="NOT_FOUND", status_code=404)
    return success(data=result)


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
    auth: dict = Depends(authed_with("hiring.manage")),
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


class OfferTimesRequest(BaseModel):
    times: list = []
    duration_minutes: int = 45
    note: str = ""


@router.post("/candidates/{candidate_id}/interview-times")
def offer_interview_times(
    body: OfferTimesRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """Offer a candidate some times and let them pick one."""
    from app.services.hiring.interview_invite_service import InterviewInviteService

    res = InterviewInviteService().offer(
        _company(auth), candidate_id, times=body.times,
        duration_minutes=body.duration_minutes, note=body.note, created_by="owner")
    if res.get("error"):
        return error(res["error"], code="OFFER_FAILED", status_code=400)
    return success(data=res, message="Times offered - the candidate picks one")


# ── The candidate's side: no account, one link ────────────────────────────────

@router.get("/public/interview/{token}")
def view_interview_invite(token: str = Path(...)):
    """What the invitation shows. No auth by design - the token is the whole address."""
    from app.services.hiring.interview_invite_service import InterviewInviteService

    res = InterviewInviteService().view(token)
    if res.get("error"):
        return error("This invitation is not valid", code="NOT_FOUND", status_code=404)
    return success(data=res)


class ChooseSlotRequest(BaseModel):
    slot: str


@router.post("/public/interview/{token}/choose")
def choose_interview_slot(body: ChooseSlotRequest, token: str = Path(...)):
    from app.services.hiring.interview_invite_service import InterviewInviteService

    res = InterviewInviteService().choose(token, body.slot)
    if res.get("error"):
        return error(res["error"], code="CHOOSE_FAILED", status_code=400)
    return success(data=res, message="Booked")


@router.get("/candidates/{candidate_id}/thread")
def candidate_thread(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """Everything said to this candidate and back, oldest first."""
    from app.repositories.candidate_message_repository import CandidateMessageRepository

    cand = _svc()._cands.get_by_id(candidate_id)
    if not cand or str(cand.get("company_id")) != str(_company(auth)):
        return error("candidate not found", code="NOT_FOUND", status_code=404)
    return success(data={
        "messages": CandidateMessageRepository().thread(candidate_id),
        "awaiting_reply_since": cand.get("awaiting_reply_since"),
    })


@router.get("/candidates/{candidate_id}/resume")
def download_resume(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """A candidate's résumé. Behind auth and scoped to the company that received the
    application - it is a stranger's personal data, not workspace content, and the public
    routes must never be able to reach it."""
    from fastapi.responses import Response

    svc = _svc()
    cand = svc._cands.get_by_id(candidate_id)
    if not cand or cand.get("company_id") != _company(auth):
        return error("Candidate not found", code="NOT_FOUND", status_code=404)
    stored = ((cand.get("profile") or {}) if isinstance(cand.get("profile"), dict) else {}).get("resume_file")
    if not isinstance(stored, dict) or not stored.get("name"):
        return error("No résumé on this application", code="NOT_FOUND", status_code=404)

    from app.services.hiring.candidate_document_service import CandidateDocumentService, mime_for
    data = CandidateDocumentService.read_bytes(cand["company_id"], candidate_id, stored)
    if not data:
        return error(
            "Résumé file is missing — the applicant may need to re-apply with the PDF. "
            "Older uploads were lost when the server restarted.",
            code="NOT_FOUND", status_code=404,
        )
    name = stored["name"]
    # Correct MIME so the browser can open a PDF; disposition=attachment forces download
    # rather than a blank tab when the blob type was previously octet-stream.
    return Response(
        content=data,
        media_type=mime_for(name),
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/candidates/{candidate_id}/screen")
def screen_candidate(
    body: ScoreRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    row = _svc().screen_candidate(candidate_id, score=body.score,
                                  passed=body.passed, notes=body.notes)
    return _stage_result(row)


@router.post("/candidates/{candidate_id}/interview")
def interview_candidate(
    body: ScoreRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    row = _svc().interview_candidate(candidate_id, score=body.score,
                                     passed=body.passed, notes=body.notes)
    return _stage_result(row)


@router.post("/candidates/{candidate_id}/offer")
def make_offer(
    body: OfferRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    row = _svc().make_offer(candidate_id, terms=body.terms, created_by="owner")
    return _stage_result(row, "Offer recorded - hire approval raised")


# ── Interview feedback (a panel, not one opinion) ─────────────────────────────

class InterviewKitRequest(BaseModel):
    competencies: list = []      # [{name, description}]
    questions: list = []


class FeedbackRequest(BaseModel):
    interviewer: str
    interviewer_type: str = "human"
    round: Optional[str] = None
    overall_score: Optional[float] = None
    recommendation: Optional[str] = None    # strong_yes | yes | no | strong_no
    competencies: list = []                 # [{name, score, notes}]
    notes: str = ""


def _interviews():
    from app.services.hiring.interview_service import InterviewService
    return InterviewService()


@router.put("/requisitions/{requisition_id}/interview-kit")
def set_interview_kit(
    body: InterviewKitRequest,
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """What this role is assessed on - the bar belongs to the role, not to one panel."""
    result = _interviews().set_interview_kit(
        _company(auth), requisition_id,
        competencies=body.competencies, questions=body.questions)
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Interview kit saved")


@router.get("/requisitions/{requisition_id}/interview-kit")
def get_interview_kit(
    requisition_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.interview")),
):
    return success(data=_interviews().get_interview_kit(requisition_id))


@router.post("/candidates/{candidate_id}/feedback")
def submit_feedback(
    body: FeedbackRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.interview")),
):
    result = _interviews().submit_feedback(
        _company(auth), candidate_id,
        interviewer=body.interviewer, interviewer_type=body.interviewer_type,
        round_name=body.round, overall_score=body.overall_score,
        recommendation=body.recommendation, competencies=body.competencies,
        notes=body.notes)
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Feedback recorded")


@router.get("/candidates/{candidate_id}/feedback")
def list_feedback(
    candidate_id: str = Path(...),
    as_interviewer: Optional[str] = Query(
        None, description="hides the panel's feedback until this interviewer has submitted theirs"),
    auth: dict = Depends(authed_with("hiring.interview")),
):
    result = _interviews().list_feedback(_company(auth), candidate_id,
                                         as_interviewer=as_interviewer)
    if result.get("error"):
        return error(result["error"], code="NOT_FOUND", status_code=404)
    return success(data=result)


# ── Offer letters ─────────────────────────────────────────────────────────────

class DraftOfferRequest(BaseModel):
    terms: dict = {}       # only what a human supplied - blanks stay blank


class OfferResponseRequest(BaseModel):
    accepted: bool
    note: str = ""


def _offers():
    from app.services.hiring.offer_service import OfferService
    return OfferService()


@router.post("/candidates/{candidate_id}/offer-letter")
def draft_offer_letter(
    body: DraftOfferRequest,
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    """Draft the letter. Terms left out are reported as missing, never filled in."""
    result = _offers().draft_offer(_company(auth), candidate_id, body.terms,
                                   created_by="owner")
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message=result.get("note"))


@router.get("/candidates/{candidate_id}/offer-letters")
def list_offer_letters(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    return success(data=_offers().list_offers(_company(auth), candidate_id))


@router.get("/offer-letters/{offer_id}/preview", response_class=HTMLResponse)
def preview_offer_letter(
    offer_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.view")),
):
    """The letter as the candidate would read it."""
    offer = _offers().get_offer(_company(auth), offer_id)
    if not offer:
        raise HTTPException(404, "Offer not found")
    return HTMLResponse(offer.get("body_html") or "<p>This offer has no letter body.</p>")


@router.post("/offer-letters/{offer_id}/send")
def mark_offer_sent(
    offer_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    result = _offers().mark_sent(_company(auth), offer_id)
    if result.get("error"):
        return error(result["error"], status_code=409)
    return success(data=result, message=result.get("next"))


@router.post("/offer-letters/{offer_id}/response")
def record_offer_response(
    body: OfferResponseRequest,
    offer_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    result = _offers().record_response(_company(auth), offer_id, body.accepted, body.note)
    if result.get("error"):
        return error(result["error"], status_code=409)
    return success(data=result, message=result.get("next"))


@router.post("/offer-letters/{offer_id}/withdraw")
def withdraw_offer(
    offer_id: str = Path(...),
    reason: str = Query(""),
    auth: dict = Depends(authed_with("hiring.manage")),
):
    result = _offers().withdraw(_company(auth), offer_id, reason)
    if result.get("error"):
        return error(result["error"], status_code=409)
    return success(data=result, message="Offer withdrawn")


@router.post("/candidates/{candidate_id}/deploy")
def deploy_hire(
    candidate_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.deploy")),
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
    auth: dict = Depends(authed_with("hiring.deploy")),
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
def list_entitlements(auth: dict = Depends(authed_with("hiring.view"))):
    return success(data=EntitlementRepository().list_for_company(_company(auth)))


@router.post("/external-agents/{employee_id}/status")
def set_external_status(
    body: EntitlementStatusRequest,
    employee_id: str = Path(...),
    auth: dict = Depends(authed_with("hiring.deploy")),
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
    auth: dict = Depends(authed_with("hiring.deploy")),
):
    """Owner-only action by design: cancel the subscription, deactivate the agent,
    and purge every memory row it wrote - nothing learned is retained."""
    result = _svc().remove_external_agent(_company(auth), employee_id)
    return success(data=result, message="External agent removed; memory purged")
