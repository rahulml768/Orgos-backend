"""Where Google Ads delivers a lead form submission - straight into OrgOS's lead table.

A lead form collects the person on Google itself, so there is no website form to capture
them. Google posts each submission here with the secret it was given when the form was
created; the lead lands tagged with the campaign and the click id, which is what lets the
Ads -> Lead -> Deal funnel join it back to the spend that bought it.
"""

import hmac

from fastapi import APIRouter, Body, Path, Query

from app.core.logger import get_logger
from app.core.response import error, success
from app.repositories.company_repository import CompanyRepository
from app.repositories.lead_repository import LeadRepository

router = APIRouter(prefix="/ads/google/lead-form", tags=["ads"])
log = get_logger(__name__)

_leads = LeadRepository()
_companies = CompanyRepository()


def lead_from_submission(body: dict, campaign: str = "") -> dict:
    """Google's column list as a lead record."""
    cols = {}
    for c in body.get("user_column_data") or []:
        key = str(c.get("column_id") or "").upper()
        if key and c.get("string_value"):
            cols[key] = str(c["string_value"]).strip()
    name = cols.get("FULL_NAME") or " ".join(
        x for x in (cols.get("FIRST_NAME"), cols.get("LAST_NAME")) if x)
    extra = [f"{k.replace('_', ' ').title()}: {v}" for k, v in cols.items()
             if k not in ("FULL_NAME", "FIRST_NAME", "LAST_NAME", "EMAIL", "WORK_EMAIL",
                          "PHONE_NUMBER", "WORK_PHONE", "COMPANY_NAME")]
    return {
        "email": cols.get("EMAIL") or cols.get("WORK_EMAIL"),
        "name": name,
        "phone": cols.get("PHONE_NUMBER") or cols.get("WORK_PHONE"),
        "company_name": cols.get("COMPANY_NAME"),
        "message": "; ".join(extra) or None,
        "source": "google_ads",
        "source_detail": "Google Ads lead form",
        "utm": {"source": "google", "medium": "cpc", "campaign": campaign or ""},
        "gclid": body.get("gcl_id") or body.get("gclid"),
        # Google retries a delivery it did not see acknowledged; the lead id makes that a
        # repeat of one lead rather than a second one.
        "social_ref": f"google_lead_form:{body.get('lead_id')}" if body.get("lead_id") else None,
    }


@router.post("/{company_id}")
async def receive(
    company_id: str = Path(...),
    campaign: str = Query(""),
    body: dict = Body(...),
):
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService

    expected = GoogleAdsApiService.lead_form_secret(company_id)
    if not hmac.compare_digest(str(body.get("google_key") or ""), expected):
        log.warning(f"google lead form delivery rejected for {company_id}")
        return error("unauthorised", status_code=401)
    if body.get("is_test"):
        # "Send test data" in Google Ads: proof the address works, not a person.
        log.info(f"google lead form test delivery received for {company_id}")
        return success(data={"received": True, "test": True})
    if not _companies.find_one(id=company_id):
        return error("Unknown workspace", code="NOT_FOUND", status_code=404)

    record = lead_from_submission(body, campaign)
    if not (record.get("email") or record.get("phone") or record.get("social_ref")):
        return success(data={"received": True, "stored": False,
                             "reason": "the submission carried no way to reach the person"})
    lead = _leads.capture(company_id, record)
    if not lead:
        # A 500 makes Google retry, and the lead id keeps the retry to one lead.
        return error("Could not save that", code="CAPTURE_FAILED", status_code=500)
    log.info(f"google lead form lead captured for {company_id} (campaign={campaign or '?'})")
    try:
        import asyncio
        from app.services.outreach.lead_sync_service import LeadSyncService
        asyncio.create_task(LeadSyncService().push(company_id, lead))
    except Exception as e:
        log.warning(f"CRM push not started for lead {lead.get('id')}: {e}")
    return success(data={"received": True, "stored": True})
