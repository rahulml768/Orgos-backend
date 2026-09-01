"""Upload won-deal revenue back to Google Ads via click conversion (gclid).

When a lead arrived with a gclid and later becomes a won deal, Google's bidding
only learns if we tell it. This module does that upload - nothing else.

Requires:
  - google_ads connected
  - a conversion action the account already counts for offline/import
    (create via Logan create_conversion_action, or pass conversion_action_id)
  - lead.gclid (or utm.gclid) present

Failures are returned, never raised into the sales close path - a closed deal
must stay closed even when Google is briefly unreachable.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.services.analytics.ads_platform_service import _run_async
from app.services.analytics.gclid_capture import primary_gclid

log = get_logger(__name__)


def _fmt_ads_datetime(when: datetime | None = None) -> str:
    """Google wants 'yyyy-mm-dd hh:mm:ss+00:00' (space, not T)."""
    dt = when or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S+00:00")


async def upload_click_conversion(
    company_id: str,
    *,
    gclid: str,
    conversion_action_id: str,
    value: float | None = None,
    currency: str = "USD",
    occurred_at: datetime | None = None,
    order_id: str | None = None,
) -> dict:
    """POST customers:uploadClickConversions for one gclid."""
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService

    gclid = (gclid or "").strip()
    action_id = (conversion_action_id or "").strip()
    if not gclid:
        return {"success": False, "error": "gclid required"}
    if not action_id:
        return {"success": False, "error": "conversion_action_id required"}

    svc = GoogleAdsApiService()
    cid = await svc.customer_id(company_id)
    if not cid:
        return {"success": False, "error": "could not resolve Google Ads customer id"}

    conversion: dict = {
        "gclid": gclid,
        "conversionAction": f"customers/{cid}/conversionActions/{action_id}",
        "conversionDateTime": _fmt_ads_datetime(occurred_at),
    }
    if value is not None:
        try:
            conversion["conversionValue"] = float(value)
            conversion["currencyCode"] = (currency or "USD").upper()[:3]
        except (TypeError, ValueError):
            pass
    if order_id:
        conversion["orderId"] = str(order_id)[:128]

    status, body = await svc._call(
        company_id, "POST",
        f"customers/{cid}:uploadClickConversions",
        json_body={
            "conversions": [conversion],
            "partialFailure": True,
        },
    )
    if status and 200 <= status < 300:
        # partialFailureError can still mark the one conversion as failed
        pfe = body.get("partialFailureError") if isinstance(body, dict) else None
        if pfe:
            log.warning(f"offline conversion partial failure: {pfe}")
            return {"success": False, "error": str(pfe)[:300], "raw": body}
        return {"success": True, "customer_id": cid, "gclid": gclid[:12] + "…",
                "conversion_action_id": action_id, "raw": body}
    err = (body or {}).get("error") if isinstance(body, dict) else body
    return {"success": False, "error": str(err or f"HTTP {status}")[:300],
            "status": status, "raw": body}


def upload_won_deal_conversion(
    company_id: str,
    *,
    lead: dict,
    deal: dict,
    conversion_action_id: str | None = None,
) -> dict:
    """Sync wrapper used from AE close_deal. No-op when gclid or action missing."""
    gclid = primary_gclid(lead.get("utm"), gclid=lead.get("gclid"))
    if not gclid:
        return {"success": False, "skipped": True,
                "reason": "lead has no gclid — offline upload not possible"}

    action_id = (conversion_action_id or "").strip()
    if not action_id:
        # Prefer an env/company default later; for now require an explicit action or
        # one stored on the company preference. Skip cleanly rather than inventing.
        action_id = _default_offline_action_id(company_id) or ""
    if not action_id:
        return {"success": False, "skipped": True,
                "reason": "no offline conversion_action_id configured "
                          "(create one in Google Ads / Logan, then set "
                          "GOOGLE_ADS_OFFLINE_CONVERSION_ACTION_ID)"}

    value = deal.get("value")
    currency = deal.get("currency") or "USD"
    try:
        return _run_async(upload_click_conversion(
            company_id,
            gclid=gclid,
            conversion_action_id=action_id,
            value=float(value) if value is not None else None,
            currency=str(currency),
            order_id=str(deal.get("id") or "") or None,
        ))
    except Exception as e:
        log.warning(f"offline conversion upload failed: {e}")
        return {"success": False, "error": str(e)[:200]}


def _default_offline_action_id(company_id: str) -> str | None:
    import os
    env = (os.getenv("GOOGLE_ADS_OFFLINE_CONVERSION_ACTION_ID") or "").strip()
    return env or None
