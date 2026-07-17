"""
Analytics reports — pull real Google Analytics (GA4) and Search Console numbers
through the existing Pipedream connection, so Alex can report on traffic and search
performance in chat instead of guessing.

Routing is deliberately through IntegrationDiscoveryService.run_for_goal, not hardcoded
Pipedream action slugs: the exact component keys vary per account (a hardcoded
'google_analytics-list-accounts' comes back "Saved component not found"), so discovery
finds the working component for a plain-language goal and fills its props. This is the
same path the social/email execution already uses on this project — proven, and robust to
Pipedream's registry changing under us. What comes back is handed to the model as-is; we
don't force it into a fixed schema.
"""

from __future__ import annotations

import asyncio

from app.core.logger import get_logger
from app.utils.provider_utils import is_provider_connected

log = get_logger(__name__)


class AnalyticsReportsService:

    def __init__(self):
        from app.repositories.integration_repository import IntegrationRepository
        self._integrations = IntegrationRepository()

    def _connected(self, company_id: str, provider: str) -> bool:
        return is_provider_connected(self._integrations, company_id, provider)

    async def _discover(self, company_id: str, provider: str, goal: str) -> dict:
        """run_for_goal is sync (it manages its own event loop internally), so run it off
        the loop to stay await-friendly for callers."""
        from app.services.integration_discovery_service import IntegrationDiscoveryService
        return await asyncio.to_thread(
            IntegrationDiscoveryService().run_for_goal, company_id, provider, goal,
        )

    # ── Google Analytics (GA4) ────────────────────────────────────────────────

    async def ga4_report(
        self, company_id: str, *, days: int = 28,
        metrics: list[str] | None = None, dimensions: list[str] | None = None,
    ) -> dict:
        provider = "google_analytics"
        if not self._connected(company_id, provider):
            return {"connected": False, "provider": provider}

        breakdown = ", ".join(dimensions) if dimensions else "date"
        want = ", ".join(metrics) if metrics else "active users, sessions, page views and conversions"
        goal = (
            f"Run a GA4 report of website traffic for the last {days} days. "
            f"Return these metrics: {want}. Break it down by {breakdown}. "
            "Use the account's default property."
        )
        res = await self._discover(company_id, provider, goal)
        return self._shape(res, provider, days)

    # ── Search Console ────────────────────────────────────────────────────────

    async def search_console_report(
        self, company_id: str, *, days: int = 28,
        dimensions: list[str] | None = None, row_limit: int = 10,
        site_hint: str | None = None,
    ) -> dict:
        provider = "google_search_console"
        if not self._connected(company_id, provider):
            return {"connected": False, "provider": provider}

        breakdown = ", ".join(dimensions) if dimensions else "query"
        site = f" for the site {site_hint}" if site_hint else ""
        goal = (
            f"Query Search Console search analytics{site} for the last {days} days. "
            f"Return clicks, impressions, CTR and average position, broken down by "
            f"{breakdown}, top {row_limit} rows."
        )
        res = await self._discover(company_id, provider, goal)
        return self._shape(res, provider, days)

    # ── Shared shaping ─────────────────────────────────────────────────────────

    @staticmethod
    def _component_error(data) -> str | None:
        """Pipedream returns HTTP success even when the component's own JS threw — the
        real error is buried in data.os[] as an observation with k == 'error'. Surface it
        so a broken connection reports honestly instead of handing the model a stack trace
        as if it were data. A component that reads 'undefined' from Google almost always
        means the connection lacks data/scope, not that our call was wrong."""
        if not isinstance(data, dict):
            return None
        for obs in (data.get("os") or []):
            if isinstance(obs, dict) and obs.get("k") == "error":
                err = obs.get("err") or {}
                msg = err.get("message") if isinstance(err, dict) else str(err)
                return msg or "the connected account returned no data"
        return None

    @classmethod
    def _shape(cls, res: dict, provider: str, days: int) -> dict:
        if res.get("success"):
            data = res.get("data")
            comp_err = cls._component_error(data)
            if comp_err:
                # Ran, but the account gave nothing back — treat as an honest failure,
                # never as data. Reads like a missing GA4 property / missing read scope.
                return {"connected": True, "provider": provider, "resolved": True,
                        "action": res.get("action"), "empty": True,
                        "error": ("The connected account returned no usable data "
                                  "(often a missing property/site or a read-only scope "
                                  "not granted). Reconnect and grant read access."),
                        "needs_reconnect": True}
            return {"connected": True, "provider": provider, "resolved": True,
                    "window_days": days, "action": res.get("action"),
                    "data": data}
        # no_action = discovery couldn't find a usable component for this provider.
        return {"connected": True, "provider": provider,
                "resolved": not res.get("no_action"),
                "error": res.get("error"),
                "needs_reconnect": res.get("needs_reconnect", False)}
