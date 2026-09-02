"""IO facade for Ads → Lead → Revenue funnel reports.

Loads Google Ads campaign metrics and OrgOS CRM rows, then hands them to the
pure joiner in ads_funnel_attribution. Agents call this - they do not assemble
the join themselves.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.core.money import money, symbol
from app.services.analytics.ads_funnel_attribution import (
    FunnelReport,
    build_funnel_report,
    lead_in_window,
)
from app.services.analytics.ads_platform_service import _run_async

log = get_logger(__name__)


def _since(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=max(1, min(int(days), 365)))


def _load_leads(company_id: str, days: int) -> list[dict]:
    from app.repositories.lead_repository import LeadRepository

    since = _since(days)
    # Cap generously: attribution is window-filtered in memory; the repo has no
    # captured_at filter today and inventing one mid-flight would change capture paths.
    rows = LeadRepository().list_for_company(company_id, limit=5000)
    return [r for r in rows if lead_in_window(r, since=since)]


def _load_meetings(company_id: str, lead_ids: set[str]) -> list[dict]:
    if not lead_ids:
        return []
    from app.repositories.deal_repository import MeetingRepository

    return MeetingRepository().for_leads(company_id, list(lead_ids))


def _load_deals(company_id: str, lead_ids: set[str]) -> list[dict]:
    if not lead_ids:
        return []
    from app.repositories.deal_repository import DealRepository

    return DealRepository().for_leads(company_id, list(lead_ids))


def _load_ads_campaigns(company_id: str, days: int) -> tuple[list[dict], str | None]:
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService

    out = _run_async(
        GoogleAdsApiService().campaign_period_metrics(company_id, days=days)
    ) or {}
    if not out.get("success"):
        return [], (out.get("error") or "could not read Google Ads campaigns")
    return list(out.get("campaigns") or []), None


def build_ads_revenue_funnel(company_id: str, *, days: int = 30) -> dict:
    """End-to-end report dict for agents. Never invents spend or revenue."""
    days = max(1, min(int(days or 30), 365))
    ads_campaigns, ads_err = _load_ads_campaigns(company_id, days)
    if ads_err and not ads_campaigns:
        return {
            "success": False,
            "days": days,
            "error": ads_err,
            "instruction": (
                "Google Ads could not be read for this funnel. Say that plainly - "
                "do NOT invent spend, CPL, or revenue. If the account is disconnected, "
                "say so; if it is empty, that is a different finding."
            ),
        }

    leads = _load_leads(company_id, days)
    lead_ids = {str(l.get("id")) for l in leads if l.get("id")}
    meetings = _load_meetings(company_id, lead_ids)
    deals = _load_deals(company_id, lead_ids)

    report: FunnelReport = build_funnel_report(
        days=days,
        ads_campaigns=ads_campaigns,
        leads=leads,
        meetings=meetings,
        deals=deals,
    )
    payload = report.to_dict()
    totals = report.totals
    # What this account bills in. Asked once, here, because every figure below is a
    # figure the founder reads - and until now they were all stamped "$" whatever the
    # account actually charges in.
    currency = ""
    try:
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        currency = _run_async(GoogleAdsApiService().account_currency(company_id)) or ""
    except Exception as e:
        log.debug(f"funnel: account currency unavailable: {e}")

    instruction_parts = [
        f"Ads→Lead→Revenue funnel for the last {days} days "
        f"(attribution: {report.attribution_model}).",
        "ads_conv is Google's platform conversion count - NOT OrgOS leads. "
        "leads / conversations / meetings / deals_won / revenue are first-party.",
        f"Totals: spend {money(totals.spend, currency)}, clicks {totals.clicks}, "
        f"leads {totals.leads}, meetings {totals.meetings}, "
        f"deals won {totals.deals_won}, revenue "
        f"{money(totals.revenue, currency) if totals.revenue else 'unvalued'}.",
    ]
    if totals.cpl is not None:
        instruction_parts.append(f"Blended CPL {money(totals.cpl, currency)}.")
    if totals.revenue_roas is not None:
        instruction_parts.append(f"Revenue ROAS {totals.revenue_roas}x.")
    if report.gaps:
        instruction_parts.append("Gaps: " + " ".join(report.gaps))
    if not report.rows:
        instruction_parts.append(
            "No campaigns and no Google-attributed leads in this window - say the "
            "funnel is empty, do not invent a channel mix."
        )

    if currency:
        # Said once, plainly, so a summary written from this cannot quietly re-denominate
        # it: every figure above is already in this currency and none may be converted.
        instruction_parts.append(
            f"All money here is {currency} - this account bills in {currency}. Use that "
            f"currency when you report these figures; never restate them in another.")

    return {
        "success": True,
        "currency": currency or None,
        **payload,
        "table": {
            "title": f"Ads → Revenue funnel — last {days} days",
            "headers": [f"{h} ({symbol(currency)})"
                        if currency and h in ("spend", "revenue", "CPL", "cost/meeting")
                        else h
                        for h in report.table_headers()],
            "rows": report.table_rows(),
        },
        "instruction": " ".join(instruction_parts),
    }
