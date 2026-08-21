"""
Ads platform bridge - live Meta / Google metrics + platform pause via Pipedream.

Action keys are resolved dynamically from the provider catalog (keyword match),
with a small preferred-order fallback list per platform.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.services.integrations.integration_action_service import IntegrationActionService
from app.services.integrations.integration_service import IntegrationService
from app.services.analytics.ads_metrics_parser import normalize_metrics
from app.utils.provider_utils import is_provider_connected, normalize_provider
from app.repositories.integration_repository import IntegrationRepository
from app.core.logger import get_logger

log = get_logger(__name__)

SUPPORTED = frozenset({"meta_ads", "google_ads", "linkedin_ads", "tiktok_ads"})

# Tried in order when dynamic discovery finds nothing useful.
PREFERRED: dict[str, dict[str, list[str]]] = {
    "meta_ads": {
        "metrics": [
            "facebook-developer-app-get-ad-account-insights",
            "facebook-developer-app-get-campaign-insights",
            "meta_ads-get-campaign-insights",
        ],
        "pause": [
            "facebook-developer-app-update-campaign",
            "meta_ads-update-campaign",
        ],
    },
    "google_ads": {
        "metrics": [
            "google_ads-get-campaign-performance",
            "google_ads-get-campaign-metrics",
            "google_ads-list-campaigns",
        ],
        "pause": [
            "google_ads-update-campaign",
            "google_ads-pause-campaign",
        ],
    },
    "linkedin_ads": {
        "metrics": [
            "linkedin_ads-get-campaign-analytics",
            "linkedin_ads-list-campaigns",
        ],
        "pause": [
            "linkedin_ads-update-campaign",
        ],
    },
    "tiktok_ads": {
        "metrics": [
            "tiktok-get-ad-metrics",
            "tiktok-list-campaigns",
        ],
        "pause": [
            "tiktok-update-ad-status",
        ],
    },
}

_METRIC_HINTS = ("insight", "metric", "performance", "report", "stat", "analytics")
_PAUSE_HINTS = ("pause", "update-campaign", "update_campaign", "status")


def _run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class AdsPlatformService:

    def __init__(self):
        self._actions = IntegrationActionService()
        self._integrations = IntegrationRepository()
        self._catalog = IntegrationService()
        self._action_cache: dict[str, dict[str, str]] = {}

    def is_connected(self, company_id: str, platform: str) -> bool:
        return is_provider_connected(self._integrations, company_id, normalize_provider(platform))

    # ── Public sync API (heartbeat + agents) ──────────────────────────────────

    def fetch_metrics_sync(self, company_id: str, campaign: dict) -> dict | None:
        return _run_async(self.fetch_metrics(company_id, campaign))

    def pause_on_platform_sync(self, company_id: str, campaign: dict) -> dict:
        return _run_async(self.pause_on_platform(company_id, campaign))

    def create_google_search_campaign_sync(self, company_id: str, **kwargs) -> dict:
        """Create Search + RSA via Google Ads API (approval path). Sync wrapper."""
        return _run_async(self.create_google_search_campaign(company_id, **kwargs))

    # ── Async API ─────────────────────────────────────────────────────────────

    async def create_google_search_campaign(self, company_id: str, **kwargs) -> dict:
        if not self.is_connected(company_id, "google_ads"):
            return {"success": False, "error": "google_ads not connected"}
        api = self._google_ads()
        if not api:
            return {"success": False, "error": "Google Ads API not configured (developer token)"}
        return await api.create_search_campaign(company_id, **kwargs)

    async def fetch_metrics(self, company_id: str, campaign: dict) -> dict | None:
        platform = normalize_provider(campaign.get("platform") or "")
        if platform not in SUPPORTED:
            return None
        if not self.is_connected(company_id, platform):
            return None

        # Google Ads has no working prebuilt component - go straight to its API through
        # the Connect Proxy instead of burning three retries on a 404.
        if platform == "google_ads":
            api = self._google_ads()
            if api:
                return await api.campaign_metrics(company_id, campaign.get("name") or "")

        # A failed pull returns None, never the stored `last_metrics`. Handing back stale
        # figures dressed as a fresh read is indistinguishable from a live pull to every
        # caller - it let a broken platform report "live" numbers that were days old.
        # Callers that can still use stale data fall back to `last_metrics` themselves,
        # and label it as such.
        action = await self._resolve_action(platform, "metrics")
        if not action:
            log.warning(f"No metrics action for {platform}")
            return None

        props = self._metrics_props(platform, campaign)
        result = await self._actions.execute(company_id, platform, action, props)
        if not result.get("success"):
            log.warning(f"Metrics pull failed [{platform}/{action}]: {result.get('error')}")
            return None

        metrics = normalize_metrics(result.get("data"))
        if metrics:
            metrics["source_action"] = action
            metrics["platform"] = platform
            return metrics
        return None

    async def pause_on_platform(self, company_id: str, campaign: dict) -> dict:
        platform = normalize_provider(campaign.get("platform") or "")
        if platform not in SUPPORTED:
            return {"success": False, "error": "unsupported platform"}
        if not self.is_connected(company_id, platform):
            return {"success": False, "error": "platform not connected"}

        if platform == "google_ads":
            api = self._google_ads()
            if api:
                result = await api.pause_campaign(company_id, campaign.get("name") or "")
                log.info(f"Platform pause via Google Ads API: {result}")
                return result

        action = await self._resolve_action(platform, "pause")
        if not action:
            return {"success": False, "error": f"no pause action for {platform}"}

        props = self._pause_props(platform, campaign)
        result = await self._actions.execute(company_id, platform, action, props)
        if result.get("success"):
            log.info(f"Platform pause OK: {campaign.get('name')} on {platform}")
        else:
            log.warning(f"Platform pause failed: {result.get('error')}")
        return result

    def _google_ads(self):
        """The direct Google Ads API path, or None if no developer token is configured."""
        try:
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            api = getattr(self, "_gads", None) or GoogleAdsApiService()
            self._gads = api
            return api if api.configured() else None
        except Exception as e:
            log.warning(f"google ads api unavailable: {e}")
            return None

    # ── Action resolution ─────────────────────────────────────────────────────

    async def _resolve_action(self, platform: str, purpose: str) -> str | None:
        cache_key = f"{platform}:{purpose}"
        if cache_key in self._action_cache:
            return self._action_cache[cache_key]

        hints = _METRIC_HINTS if purpose == "metrics" else _PAUSE_HINTS
        discovered: list[str] = []
        try:
            listed = await self._catalog.list_provider_actions(platform)
            for item in listed:
                aid = (item.get("id") or "").lower()
                name = (item.get("name") or "").lower()
                blob = f"{aid} {name}"
                if any(h in blob for h in hints):
                    discovered.append(item["id"])
        except Exception as e:
            log.warning(f"action discovery failed for {platform}: {e}")

        preferred = PREFERRED.get(platform, {}).get(purpose, [])
        for candidate in preferred + discovered:
            if candidate:
                self._action_cache[cache_key] = candidate
                return candidate
        return None

    @staticmethod
    def _metrics_props(platform: str, campaign: dict) -> dict[str, Any]:
        ref = campaign.get("external_ref")
        props: dict[str, Any] = {
            "datePreset": "today",
            "date_preset": "today",
            "timeRange": "TODAY",
            "date_range": "TODAY",
        }
        if ref:
            props.update({
                "campaignId": ref,
                "campaign_id": ref,
                "id": ref,
            })
        elif campaign.get("name"):
            props["campaignName"] = campaign["name"]
            props["campaign_name"] = campaign["name"]
        if platform == "meta_ads":
            props["fields"] = "spend,impressions,clicks,actions,cpc,ctr,cpm"
        return props

    @staticmethod
    def _pause_props(platform: str, campaign: dict) -> dict[str, Any]:
        ref = campaign.get("external_ref")
        props: dict[str, Any] = {
            "status": "PAUSED",
            "campaignStatus": "PAUSED",
            "effective_status": "PAUSED",
        }
        if ref:
            props.update({"campaignId": ref, "campaign_id": ref, "id": ref})
        elif campaign.get("name"):
            props["campaignName"] = campaign["name"]
            props["campaign_name"] = campaign["name"]
        return props
