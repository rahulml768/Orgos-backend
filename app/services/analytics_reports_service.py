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

    # Signatures of a crash INSIDE the Pipedream component's own code (a bug on their
    # side), as opposed to an auth/scope problem on ours. When we see these, telling the
    # founder to reconnect is wrong — reconnecting cannot fix someone else's broken
    # component. This is exactly the failure a competitor also hit on the same GA4 chain.
    _PLATFORM_CRASH_SIGNS = (
        "cannot read properties of undefined", "is not a function",
        "is not defined", "internal_error", "component_internal",
        "unexpected token", "referenceerror",
    )

    @classmethod
    def _component_error(cls, data) -> dict | None:
        """Pipedream returns HTTP success even when the component's own JS threw — the real
        error hides in data.os[] as an observation with k == 'error'. Classify it:
          kind='platform' → the component itself crashed (their bug); a reconnect won't help.
          kind='empty'    → it ran but the account had nothing to return (property/scope).
        Either way it is a FAILURE, never data — we never hand a stack trace back as if it
        were a report."""
        if not isinstance(data, dict):
            return None
        for obs in (data.get("os") or []):
            if isinstance(obs, dict) and obs.get("k") == "error":
                err = obs.get("err") or {}
                msg = (err.get("message") if isinstance(err, dict) else str(err)) or ""
                low = msg.lower()
                kind = "platform" if any(s in low for s in cls._PLATFORM_CRASH_SIGNS) else "empty"
                return {"kind": kind, "message": msg or "the connected account returned no data"}
        return None

    @classmethod
    def _shape(cls, res: dict, provider: str, days: int) -> dict:
        label = "Google Analytics" if provider == "google_analytics" else "Search Console"
        if res.get("success"):
            data = res.get("data")
            comp_err = cls._component_error(data)
            if comp_err:
                attempted = res.get("action")
                if comp_err["kind"] == "platform":
                    # Their component crashed before returning anything — reconnect is useless.
                    return {
                        "connected": True, "provider": provider, "resolved": True,
                        "failure": "platform", "reconnect_helps": False,
                        "attempted": attempted, "blocker": comp_err["message"],
                        "error": (f"The {label} action crashed inside Pipedream's own component "
                                  f"before returning data — a platform-side bug, not an auth or "
                                  f"scope problem. Reconnecting will NOT fix it; the Pipedream "
                                  f"component has to be fixed upstream."),
                    }
                return {
                    "connected": True, "provider": provider, "resolved": True,
                    "failure": "empty", "reconnect_helps": True,
                    "attempted": attempted, "blocker": comp_err["message"],
                    "error": (f"{label} is connected but returned no usable data — usually a "
                              f"missing property/site behind the login, or the read scope wasn't "
                              f"granted. Reconnect and grant read access, choosing an account "
                              f"that has a {label} property with data."),
                }
            return {"connected": True, "provider": provider, "resolved": True,
                    "window_days": days, "action": res.get("action"), "data": data}
        # Hard failure before/without a component result.
        if res.get("no_action"):
            return {"connected": True, "provider": provider, "resolved": False,
                    "failure": "no_action", "reconnect_helps": False,
                    "error": (f"Couldn't find a usable {label} action to run for this — the "
                              f"provider may not expose it, or the component is unavailable.")}
        return {"connected": True, "provider": provider, "resolved": True,
                "failure": "error", "reconnect_helps": res.get("needs_reconnect", False),
                "error": res.get("error"), "needs_reconnect": res.get("needs_reconnect", False)}
