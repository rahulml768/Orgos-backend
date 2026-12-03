"""
Campaign Guardian - circuit breaker for paid campaigns (live metrics + platform pause).
"""

from app.repositories.campaign_repository import CampaignRepository
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.briefing_repository import BriefingRepository
from app.repositories.company_repository import CompanyRepository
from app.services.analytics.ads_platform_service import AdsPlatformService
from app.utils.provider_utils import is_provider_connected
from app.core.logger import get_logger

log = get_logger(__name__)


def _platform_console(platform: str) -> str:
    """Where a human goes to stop the spend themselves."""
    return {
        "google_ads": "https://ads.google.com/aw/campaigns",
        "meta_ads": "https://adsmanager.facebook.com/adsmanager/manage/campaigns",
        "linkedin_ads": "https://www.linkedin.com/campaignmanager/accounts",
        "tiktok_ads": "https://ads.tiktok.com/i18n/perf/campaign",
    }.get((platform or "").lower(), "your ad platform's campaign dashboard")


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

    def enforce(self, company_id: str, campaign: dict, metrics: dict,
                *, source: str = "live") -> dict:
        """Judge one campaign against its guardrails and act. The single place where a
        breach turns into a pause + alert, so numbers a human typed in are policed
        exactly like numbers pulled from the platform.

        `source` is how the metrics arrived: "live", "last_recorded" or "manual".
        """
        verdict = evaluate_guardrails(campaign.get("guardrails") or {}, metrics)
        if not verdict["breach"]:
            return {"breach": False, "severity": verdict["severity"], "reasons": []}

        reason = "; ".join(verdict["reasons"])
        if source == "last_recorded":
            reason += " (based on the last recorded figures - live pull unavailable)"
        elif source == "manual":
            reason += " (based on figures entered by the account owner)"

        self._campaigns.pause(campaign["id"], company_id, reason)
        platform_result = self._pause_on_platform(company_id, campaign)
        self._alert(company_id, campaign, reason, verdict["severity"], platform_result)
        log.warning(f"[guardian] AUTO-PAUSED '{campaign.get('name')}' - {reason}")
        return {
            "breach": True,
            "severity": verdict["severity"],
            "reasons": verdict["reasons"],
            "reason": reason,
            "platform_paused": bool(platform_result.get("success")),
            "platform_error": platform_result.get("error"),
        }

    def guard_company(self, company_id: str) -> dict:
        active = self._campaigns.get_active(company_id)
        paused, checked = [], 0
        for c in active:
            metrics, fresh = self._live_metrics(company_id, c)
            if metrics is None:
                continue
            checked += 1
            if fresh:
                self._campaigns.record_metrics(c["id"], company_id, metrics)
            outcome = self.enforce(company_id, c, metrics,
                                   source="live" if fresh else "last_recorded")
            if outcome["breach"]:
                paused.append({
                    "campaign": c.get("name"),
                    "reason": outcome["reason"],
                    "platform_paused": outcome["platform_paused"],
                })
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

    def _live_metrics(self, company_id: str, campaign: dict) -> tuple[dict | None, bool]:
        """(metrics, fresh). Stale figures still guard spend, but are flagged as stale."""
        platform = campaign.get("platform")
        if not platform or not is_provider_connected(self._integrations, company_id, platform):
            return None, False
        live = self._ads.fetch_metrics_sync(company_id, campaign)
        if live:
            return live, True
        return (campaign.get("last_metrics") or None), False

    def _pause_on_platform(self, company_id: str, campaign: dict) -> dict:
        return self._ads.pause_on_platform_sync(company_id, campaign)

    def _alert(
        self, company_id: str, campaign: dict, reason: str, severity: str,
        platform_result: dict | None = None,
    ) -> None:
        name = campaign.get("name")
        platform = campaign.get("platform") or ""
        stopped = bool(platform_result and platform_result.get("success"))
        try:
            owner = (self._companies.get_by_id(company_id) or {}).get("owner_id")

            if stopped:
                content = (
                    f"⛔ AUTO-PAUSED campaign '{name}' ({platform}) - {reason}. "
                    "Spend is stopped on the platform. Review before relaunching."
                )
            else:
                # The dangerous case: our records say paused, the ad account says running.
                # Money is still going out and only the founder can stop it, so this must
                # not read like the resolved case above - it is a call to act, now.
                err = (platform_result or {}).get("error", "no ad-platform connection")
                content = (
                    f"🚨 MONEY STILL BURNING - '{name}' ({platform}) breached its safety limits "
                    f"({reason}), but Agentra could NOT stop it on the platform: {err}.\n\n"
                    f"👉 Pause it manually now: {_platform_console(platform)}\n\n"
                    "It is marked paused in Agentra, so nothing here will spend against it again - "
                    "but the ad account keeps charging until you pause it there."
                )

            if owner:
                # Tag it with the campaign so the dashboard can drop this alert once
                # the campaign is gone, instead of reporting spend on a dead campaign.
                self._briefings.save(company_id, owner, content, approvals_count=0,
                                     tasks_count=0, kind="campaign_alert",
                                     subject_id=campaign.get("id"))

            # A breach we could not stop is worth interrupting someone for: push it to
            # Slack and email as well, not just the in-app briefing.
            if not stopped:
                self._escalate(company_id, owner, name, content)
        except Exception as e:
            log.warning(f"guardian alert failed: {e}")

    def _escalate(self, company_id: str, owner: str | None, campaign_name: str, content: str) -> None:
        try:
            from app.services.social.slack_service import notify
            from app.core.config import SLACK_BRIEFING_CHANNEL
            notify(company_id, content, channel=SLACK_BRIEFING_CHANNEL)
        except Exception as e:
            log.debug(f"guardian slack escalation skipped: {e}")
        if not owner:
            return
        try:
            from app.services.social.digest_delivery import chosen_updates_email
            email = chosen_updates_email(self._companies.find_one(id=company_id) or {})   # the updates address when set
            if not email:
                rows = (self._companies._db.table("users_profile")
                        .select("email").eq("id", owner).limit(1).execute().data or [])
                email = (rows[0].get("email") if rows else "") or ""
            if not email:
                return
            import asyncio
            from app.core.email import send_digest_email
            asyncio.run(send_digest_email(
                email, f"🚨 Ad spend not stopped - {campaign_name}", content,
                company_id=company_id))
        except Exception as e:
            log.debug(f"guardian owner email skipped: {e}")
