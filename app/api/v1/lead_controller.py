from fastapi import APIRouter, Body, Depends, Path, Query, Request

from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.core.logger import get_logger
from app.repositories.lead_repository import LeadRepository
from app.repositories.company_repository import CompanyRepository

router = APIRouter(prefix="/leads", tags=["leads"])
log = get_logger(__name__)

_leads = LeadRepository()
_companies = CompanyRepository()

# A public endpoint invites junk, so two cheap guards: a honeypot field real people
# never see (bots fill everything), and a per-IP ceiling. Neither blocks a determined
# attacker - they stop the noise that would otherwise bury genuine leads.
_MAX_PER_IP_PER_HOUR = 20
_recent: dict[str, list[float]] = {}


def _rate_limited(ip: str) -> bool:
    import time
    now = time.time()
    hits = [t for t in _recent.get(ip, []) if now - t < 3600]
    hits.append(now)
    _recent[ip] = hits[-100:]
    return len(hits) > _MAX_PER_IP_PER_HOUR


@router.post("/public/{company_id}")
async def capture_public_lead(
    request: Request,
    company_id: str = Path(...),
    body: dict = Body(...),
):
    """Website form → a lead row. No auth: this is called from a public page."""
    if body.get("website") or body.get("_hp"):        # honeypot - humans leave it empty
        return success(data={"captured": True})       # look successful; store nothing
    ip = (request.client.host if request.client else "") or "unknown"
    if _rate_limited(ip):
        return error("Too many submissions, try again later",
                     code="RATE_LIMITED", status_code=429)

    email = (body.get("email") or "").strip()
    if "@" not in email or "." not in email.split("@")[-1]:
        return error("A valid email is required", code="INVALID_EMAIL", status_code=400)
    if not _companies.find_one(id=company_id):
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)

    lead = _leads.capture(company_id, {
        "email": email,
        "name": body.get("name"),
        "phone": body.get("phone"),
        "company_name": body.get("company_name") or body.get("company"),
        "message": body.get("message"),
        "source": body.get("source") or "form",
        "source_detail": body.get("source_detail") or body.get("page"),
        "utm": body.get("utm") or {},
        # Click ids may arrive top-level (hidden fields) or inside utm — capture merges both.
        "gclid": body.get("gclid") or body.get("gbraid") or body.get("wbraid"),
        "gbraid": body.get("gbraid"),
        "wbraid": body.get("wbraid"),
    })
    if not lead:
        return error("Could not save that", code="CAPTURE_FAILED", status_code=500)
    log.info(f"Lead captured for {company_id}: {email}")

    # Hand it to the CRM where the sales team actually works - but only after the row
    # is safely stored. If the CRM is down or absent the lead is still ours to retry,
    # and the person filling the form never waits on someone else's API.
    try:
        import asyncio
        from app.services.outreach.lead_sync_service import LeadSyncService
        asyncio.create_task(LeadSyncService().push(company_id, lead))
    except Exception as e:
        log.warning(f"CRM push not started for lead {lead.get('id')}: {e}")
    # Never echo the stored row back on a public endpoint - it would leak whatever
    # the company already knows about this person to anyone who submits their email.
    return success(data={"captured": True})


@router.get("/")
def list_leads(
    status: str | None = Query(None, description="new|qualified|contacted|converted|disqualified|open"),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    return success(data={
        "leads": _leads.list_for_company(company_id, status=status),
        "counts": _leads.counts_by_status(company_id),
    })


@router.post("/")
def add_lead(
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Add a lead by hand - from a call, an event, a referral."""
    company_id = auth["session"]["active_company_id"]
    lead = _leads.capture(company_id, {**body, "source": body.get("source") or "manual"})
    if not lead:
        return error("Could not save that", code="CAPTURE_FAILED", status_code=500)
    return success(data=lead)


@router.patch("/{lead_id}")
def update_lead(
    lead_id: str = Path(...),
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    allowed = {k: v for k, v in body.items() if k in {
        "status", "score", "qualification", "assigned_to", "notes",
        "name", "phone", "company_name",
    }}
    updated = _leads.update(lead_id, company_id, allowed)
    if not updated:
        return error("Lead not found", code="NOT_FOUND", status_code=404)
    return success(data=updated)


@router.get("/automation/settings")
def sales_automation_status(auth: dict = Depends(get_current_user_with_session)):
    from app.services.outreach.sales_automation_service import SalesAutomationService
    return success(data=SalesAutomationService().status(auth['session']['active_company_id']))


@router.put("/automation/settings")
def configure_sales_automation(body: dict = Body(...),
                               auth: dict = Depends(get_current_user_with_session)):
    from app.services.outreach.sales_automation_service import SalesAutomationService
    try:
        result = SalesAutomationService().configure(auth['session']['active_company_id'], body)
    except ValueError as exc:
        return error(str(exc), code='INVALID_AUTOMATION', status_code=400)
    return success(data=result)
