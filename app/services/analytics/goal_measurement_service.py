"""
Goal measurement - read a goal's CURRENT real value from whatever data source can
actually measure it, chosen dynamically.

The point is that there is NO metric→tool map. A hardcoded "traffic → GA4, revenue →
Stripe" table would rot the moment a new integration is connected. Instead: look at what
this company actually has connected, and let the model decide which of those sources can
measure THIS goal, and how. Connect Stripe and revenue goals start measuring themselves;
connect HubSpot and lead goals do - with no code change here.

Flow: resolve a source (judgement over the connected integrations) → pull the number from
it (the reliable proxy for Google Analytics/Search Console, discovery for anything else) →
read the current value out of whatever came back. Every step degrades honestly: if nothing
connected can measure the goal, it says so rather than guessing a number.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)


class GoalMeasurementService:

    def __init__(self):
        from app.repositories.integration_repository import IntegrationRepository
        self._integrations = IntegrationRepository()

    # ── Public ─────────────────────────────────────────────────────────────────

    def measure(self, company_id: str, metric: str, *, unit: str = "",
                window_days: int = 28) -> dict:
        """Measure `metric` (a goal/KR description, e.g. 'organic search traffic',
        'MRR', 'new leads') from a connected source chosen by judgement.

        Returns one of:
          {"measured": True,  "value": float, "source": provider, "detail": str}
          {"measured": False, "reason": "no_source"|"no_data"|"error", "note": str,
           "candidates": [connected providers]}
        """
        connected = self._connected_with_descriptions(company_id)
        if not connected:
            return {"measured": False, "reason": "no_source",
                    "note": "No data sources are connected yet.", "candidates": []}

        pick = self._resolve_source(metric, unit, connected)
        provider = (pick or {}).get("provider")
        if not provider or provider not in {c["provider"] for c in connected}:
            return {"measured": False, "reason": "no_source",
                    "note": ("None of the connected sources can measure this goal - it needs "
                             "manual input or the right integration connected."),
                    "candidates": [c["provider"] for c in connected]}

        pull_goal = (pick or {}).get("pull_goal") or f"current value of {metric} (last {window_days} days)"
        raw, err = self._pull(company_id, provider, pull_goal, window_days)
        if raw is None:
            return {"measured": False, "reason": "no_data", "source": provider,
                    "note": err or f"{provider} returned no usable data."}

        value = self._extract_value(metric, unit, raw)
        if value is None:
            return {"measured": False, "reason": "no_data", "source": provider,
                    "note": f"Couldn't read a {metric} figure from {provider}'s response."}
        return {"measured": True, "value": value, "source": provider,
                "detail": f"{metric} = {value}{(' ' + unit) if unit else ''} via {provider}"}

    # ── Source resolution (dynamic, no static map) ─────────────────────────────

    def _connected_with_descriptions(self, company_id: str) -> list[dict]:
        try:
            active = self._integrations.get_active(company_id) or []
        except Exception as e:
            log.warning(f"goal measure: list integrations failed: {e}")
            return []
        from app.data.integration_catalog import CONNECTOR_CATALOG as CATALOG
        by_id = {c.get("id"): c for c in CATALOG} if isinstance(CATALOG, list) else {}
        out = []
        seen = set()
        for row in active:
            p = row.get("provider")
            if not p or p in seen:
                continue
            seen.add(p)
            desc = (by_id.get(p) or {}).get("description") or ""
            out.append({"provider": p, "description": desc})
        return out

    def _resolve_source(self, metric: str, unit: str, connected: list[dict]) -> dict | None:
        """LLM judgement: which connected source can measure this metric, and what to pull.
        No keyword rules - the model reads each source's description and matches by meaning."""
        catalog = "\n".join(f"- {c['provider']}: {c['description']}" for c in connected)
        from app.agents.ceo.agent import _llm_call, GROQ_MODEL
        try:
            # Groq's llama is used for the JSON classify (not the primary reasoning model):
            # a reasoning model burns the whole token budget thinking and returns empty.
            resp = _llm_call(
                False, model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "You match a business goal to the ONE connected data source that can "
                        "measure its current real value. Read each source's description and "
                        "decide by meaning - do not assume a source exists if it isn't listed. "
                        "If none of the connected sources can genuinely measure this metric, "
                        "return provider null. When one fits, also write a short plain-language "
                        "'pull_goal' describing exactly what to fetch from it.\n"
                        'Return ONLY JSON: {"provider": "<slug or null>", "pull_goal": "<text>"}'
                    )},
                    {"role": "user", "content": (
                        f"Goal metric: {metric}" + (f" (unit: {unit})" if unit else "") + "\n\n"
                        f"Connected sources:\n{catalog}"
                    )},
                ],
                temperature=0, max_tokens=160,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(m.group(0)) if m else {}
            prov = data.get("provider")
            return {"provider": prov if prov and str(prov).lower() != "null" else None,
                    "pull_goal": data.get("pull_goal")}
        except Exception as e:
            log.warning(f"goal measure: source resolution failed: {e}")
            return None

    # ── Pull (reliable path per source) ────────────────────────────────────────

    def _pull(self, company_id: str, provider: str, pull_goal: str, window_days: int):
        """Fetch raw data from the chosen source. Google Analytics / Search Console go
        through the reliable Connect Proxy (their prebuilt components crash); everything
        else goes through generic discovery, which finds a working action for the goal."""
        import asyncio
        try:
            if provider == "google_analytics":
                from app.services.analytics.analytics_reports_service import AnalyticsReportsService
                r = asyncio.run(AnalyticsReportsService().ga4_report(company_id, days=window_days))
                return (r.get("data"), None) if r.get("data") else (None, r.get("error"))
            if provider == "google_search_console":
                from app.services.analytics.analytics_reports_service import AnalyticsReportsService
                r = asyncio.run(AnalyticsReportsService().search_console_report(
                    company_id, days=window_days))
                return (r.get("data"), None) if r.get("data") else (None, r.get("error"))
            from app.services.integrations.integration_discovery_service import IntegrationDiscoveryService
            res = IntegrationDiscoveryService().run_for_goal(company_id, provider, pull_goal)
            if res.get("success"):
                return (res.get("data") or res.get("message"), None)
            return (None, res.get("error"))
        except Exception as e:
            log.warning(f"goal measure: pull from {provider} failed: {e}")
            return (None, str(e))

    def _extract_value(self, metric: str, unit: str, raw) -> float | None:
        """Read the single current number for `metric` out of whatever the source returned.
        LLM parse (the response shapes vary per provider), with a numeric guard."""
        from app.agents.ceo.agent import _llm_call, GROQ_MODEL
        blob = json.dumps(raw, default=str)[:4000] if not isinstance(raw, str) else raw[:4000]
        try:
            resp = _llm_call(
                False, model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "Extract the single CURRENT numeric value for the requested metric from "
                        "this data source response. Return the number only, no unit, no commas. "
                        "If the response has a total, use the total; if it's a time series, sum "
                        "or take the latest as fits the metric. If there is genuinely no such "
                        "number in the data, return null.\n"
                        'Return ONLY JSON: {"value": <number or null>}'
                    )},
                    {"role": "user", "content": f"Metric: {metric} (unit: {unit})\n\nData:\n{blob}"},
                ],
                temperature=0, max_tokens=60,
            )
            out = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", out, re.S)
            val = json.loads(m.group(0)).get("value") if m else None
            if val is None:
                return None
            return float(val)
        except Exception as e:
            log.warning(f"goal measure: value extraction failed: {e}")
            return None
