"""
Campaign Guardian — circuit breaker for paid campaigns (live metrics + platform pause).
"""

from app.repositories.campaign_repository import CampaignRepository
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.briefing_repository import BriefingRepository
from app.repositories.company_repository import CompanyRepository
from app.services.ads_platform_service import AdsPlatformService
from app.utils.provider_utils import is_provider_connected
from app.core.logger import get_logger

log = get_logger(__name__)


def evaluate_guardrails(guardrails: dict, metrics: dict) -> dict:
    """Pure breach check. Returns {breach: bool, reasons: [..], severity: str}."""
    reasons: list[str] = []
    g, m = guardrails or {}, metrics or {}

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    spend = num(m.get("spend_today"))
    conv = num(m.get("conversions"))
    cpa = num(m.get("cpa"))
    roas = num(m.get("roas"))

    max_daily = num(g.get("max_daily_spend"))
    if max_daily is not None and spend is not None and spend > max_daily:
        reasons.append(f"daily spend {spend:g} exceeded cap {max_daily:g}")

    max_cpa = num(g.get("max_cpa"))
    if max_cpa is not None and cpa is not None and cpa > max_cpa:
        reasons.append(f"CPA {cpa:g} above max {max_cpa:g}")

    min_roas = num(g.get("min_roas"))
    if min_roas is not None and roas is not None and roas < min_roas:
        reasons.append(f"ROAS {roas:g} below floor {min_roas:g}")

    no_conv_cap = num(g.get("max_spend_no_conv"))
    if (no_conv_cap is not None and spend is not None and conv is not None
            and conv <= 0 and spend >= no_conv_cap):
        reasons.append(f"spent {spend:g} with 0 conversions (cap {no_conv_cap:g})")

    severity = "critical" if len(reasons) >= 2 else ("warning" if reasons else "ok")
    return {"breach": bool(reasons), "reasons": reasons, "severity": severity}


class CampaignGuardian:

    def __init__(self):
        self._campaigns = CampaignRepository()
        self._integrations = IntegrationRepository()
        self._briefings = BriefingRepository()
        self._companies = CompanyRepository()
        self._ads = AdsPlatformService()

    def guard_company(self, company_id: str) -> dict:
        active = self._campaigns.get_active(company_id)
        paused, checked = [], 0
        for c in active:
            metrics = self._live_metrics(company_id, c)
            if metrics is None:
                continue
            checked += 1
            self._campaigns.record_metrics(c["id"], company_id, metrics)
            verdict = evaluate_guardrails(c.get("guardrails") or {}, metrics)
            if verdict["breach"]:
                reason = "; ".join(verdict["reasons"])
                self._campaigns.pause(c["id"], company_id, reason)
                platform_result = self._pause_on_platform(company_id, c)
                self._alert(company_id, c, reason, verdict["severity"], platform_result)
                paused.append({
                    "campaign": c.get("name"),
                    "reason": reason,
                    "platform_paused": platform_result.get("success"),
                })
                log.warning(f"[guardian] AUTO-PAUSED '{c.get('name')}' — {reason}")
        return {"checked": checked, "paused": paused}

    def guard_all_companies(self) -> int:
        total = 0
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"guardian: list companies failed: {e}")
            return 0
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                total += len(self.guard_company(cid).get("paused", []))
            except Exception as e:
                log.warning(f"guardian failed for {cid}: {str(e)[:60]}")
        if total:
            log.info(f"Guardian: auto-paused {total} bleeding campaign(s)")
        return total

    def _live_metrics(self, company_id: str, campaign: dict) -> dict | None:
        platform = campaign.get("platform")
        if not platform or not is_provider_connected(self._integrations, company_id, platform):
            return None
        live = self._ads.fetch_metrics_sync(company_id, campaign)
        if live:
            return live
        return campaign.get("last_metrics") or None

    def _pause_on_platform(self, company_id: str, campaign: dict) -> dict:
        return self._ads.pause_on_platform_sync(company_id, campaign)

    def _alert(
        self, company_id: str, campaign: dict, reason: str, severity: str,
        platform_result: dict | None = None,
    ) -> None:
        try:
            owner = (self._companies.get_by_id(company_id) or {}).get("owner_id")
            plat_note = ""
            if platform_result is not None:
                plat_note = (
                    " Platform pause confirmed."
                    if platform_result.get("success")
                    else f" Platform pause failed: {platform_result.get('error', 'unknown')}."
                )
            content = (
                f"⛔ AUTO-PAUSED campaign '{campaign.get('name')}' "
                f"({campaign.get('platform')}) — {reason}.{plat_note} "
                "Review before relaunching."
            )
            if owner:
                self._briefings.save(company_id, owner, content, approvals_count=0, tasks_count=0)
        except Exception as e:
            log.warning(f"guardian alert failed: {e}")
