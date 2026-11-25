"""
Analytics reports - real Google Analytics (GA4) and Search Console numbers, pulled by
calling Google's own APIs directly through Pipedream's Connect Proxy.

Why not Pipedream's prebuilt GA/GSC action components: they crash headless
("Cannot read properties of undefined") - a bug on their side that a competitor hit too.
The Connect Proxy is different: it forwards a raw request to Google and injects the
connection's OAuth token, so we talk to the GA4 Data API / Search Console API ourselves
(reliable, versioned, documented) while Pipedream still manages the auth. No raw token is
ever exported.

Every outcome is turned into something the founder can act on:
  - not connected            → connect the integration.
  - connected, no property   → the linked Google account has no GA4 property / no verified
                               site; connect an account that has one (or set one up).
  - connected, has data      → the real rows, handed to the model to chart and read.
Nothing is ever fabricated, and a raw error is never returned as if it were data.
"""

from __future__ import annotations

import base64

from app.core.config import (
    PIPEDREAM_CLIENT_ID, PIPEDREAM_CLIENT_SECRET,
    PIPEDREAM_PROJECT_ID, PIPEDREAM_ENVIRONMENT,
)
from app.core.logger import get_logger
from app.utils.provider_utils import is_provider_connected, resolve_connected_integration

log = get_logger(__name__)

_PD = "https://api.pipedream.com/v1"
#: Stands in for a Pipedream account id on a connection we authorised ourselves.
_DIRECT = "direct"


def _u64(url: str) -> str:
    return base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")


class AnalyticsReportsService:

    def __init__(self):
        from app.repositories.integration_repository import IntegrationRepository
        self._integrations = IntegrationRepository()

    # ── Pipedream Connect plumbing ─────────────────────────────────────────────

    async def _token(self, client, account_id: str | None = None) -> str:
        if account_id == _DIRECT:
            return ""          # our own connection: the Google token is fetched per request
        r = await client.post(f"{_PD}/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": PIPEDREAM_CLIENT_ID, "client_secret": PIPEDREAM_CLIENT_SECRET,
        })
        r.raise_for_status()
        return r.json()["access_token"]

    def _account(self, company_id: str, provider: str) -> tuple[str | None, str]:
        """(pipedream account id, external_user_id) for a connected provider - or
        (_DIRECT, "<company>|<provider>") for a connection we authorised ourselves."""
        from app.services.analytics.google_site_data_oauth_service import is_direct
        name, integ = resolve_connected_integration(self._integrations, company_id, provider)
        if not integ:
            return None, company_id
        if is_direct(integ):
            return _DIRECT, f"{company_id}|{name or provider}"
        cfg = integ.get("config") or {}
        eu = cfg.get("pipedream_external_user_id") or company_id
        return integ.get("connection_id"), eu

    async def _proxy(self, client, token: str, account_id: str, external_user_id: str,
                     method: str, target_url: str, json_body: dict | None = None) -> tuple[int, dict]:
        """One request to a Google API through Pipedream's Connect Proxy - Pipedream
        injects the connection's OAuth token. Returns (status, parsed_json). A connection
        we authorised ourselves goes straight to Google with our own token instead."""
        if account_id == _DIRECT:
            from app.services.analytics.google_site_data_oauth_service import GoogleSiteDataOAuthService
            company_id, _, provider = external_user_id.partition("|")
            google = await GoogleSiteDataOAuthService().access_token(company_id, provider)
            if not google:
                return 401, {"error": {"message": "Google connection expired - connect again."}}
            resp = await client.request(method, target_url, json=json_body,
                                        headers={"Authorization": f"Bearer {google}"})
            try:
                body = resp.json() if resp.content else {}
            except Exception:
                body = {"_raw": resp.text[:500]}
            return resp.status_code, (body if isinstance(body, dict) else {"_list": body})
        url = f"{_PD}/connect/{PIPEDREAM_PROJECT_ID}/proxy/{_u64(target_url)}"
        headers = {"Authorization": f"Bearer {token}", "x-pd-environment": PIPEDREAM_ENVIRONMENT}
        params = {"external_user_id": external_user_id, "account_id": account_id}
        resp = await client.request(method, url, params=params, headers=headers, json=json_body)
        try:
            body = resp.json() if resp.content else {}
        except Exception:
            body = {"_raw": resp.text[:500]}
        return resp.status_code, (body if isinstance(body, dict) else {"_list": body})

    # ── Google Analytics (GA4) ────────────────────────────────────────────────

    async def _ga4_property(self, c, token: str, account_id: str, eu: str,
                            site_hint: str | None) -> tuple[str | None, str | None, dict | None]:
        """(property, display name, None) - or (None, None, the failure to return). With a
        site hint, only a property whose web stream is that site counts. Shared by the single
        report and the dashboard overview, which must agree on which property is 'ours'."""
        provider = "google_analytics"
        st, body = await self._proxy(
            c, token, account_id, eu, "GET",
            "https://analyticsadmin.googleapis.com/v1beta/accountSummaries")
        if st == 403:
            return None, None, self._scope_failure(provider, body)
        prop, prop_name = self._first_property(body)
        seen: list[str] = []   # stream sites we found, so a mismatch can be named
        host = ""
        if site_hint:
            from urllib.parse import urlparse
            host = (urlparse(site_hint if '://' in site_hint else 'https://' + site_hint).hostname or '').lower().removeprefix('www.')
            prop, prop_name = None, None
            candidates = [p for a in body.get('accountSummaries') or [] for p in a.get('propertySummaries') or []]
            for candidate in candidates[:10]:
                pid = candidate.get('property')
                if not pid:
                    continue
                status, streams = await self._proxy(c, token, account_id, eu, 'GET',
                    f'https://analyticsadmin.googleapis.com/v1beta/{pid}/dataStreams')
                if status >= 400:
                    continue
                domains = [(urlparse(s.get('webStreamData', {}).get('defaultUri') or '').hostname or '').lower().removeprefix('www.')
                           for s in streams.get('dataStreams') or []]
                seen += [d for d in domains if d and d not in seen]
                if host and host in domains:
                    prop, prop_name = pid, candidate.get('displayName')
                    break
        if not prop:
            if site_hint and seen:
                # Name both sides. "No stream matched" sent the founder looking for a broken
                # connection; the actual fix was renaming one URL in GA4 after a domain move.
                error = (f"Google Analytics is connected, but its web stream is set up for "
                         f"{', '.join(seen[:3])} and your website is {host}. In GA4 open Admin > "
                         f"Data streams and change the stream URL to {host}.")
            elif site_hint:
                error = "No readable GA4 web stream matched the company website; no GA4 metrics were used."
            else:
                error = ("The connected Google account has no GA4 property, so there's "
                         "nothing to report on yet. Connect a Google account that owns a "
                         "GA4 property, or create one at analytics.google.com and add this "
                         "site to it.")
            return None, None, {"connected": True, "provider": provider, "resolved": True,
                                "failure": "no_property", "error": error,
                                **({"stream_sites": seen[:3]} if seen else {})}
        return prop, prop_name, None

    async def ga4_report(
        self, company_id: str, *, days: int = 28,
        metrics: list[str] | None = None, dimensions: list[str] | None = None,
        offset_days: int = 0, complete_days: bool = False, site_hint: str | None = None,
    ) -> dict:
        import httpx
        provider = "google_analytics"
        if not is_provider_connected(self._integrations, company_id, provider):
            return {"connected": False, "provider": provider}
        account_id, eu = self._account(company_id, provider)
        if not account_id:
            return {"connected": False, "provider": provider}

        metric_names = metrics or ["activeUsers", "sessions", "screenPageViews"]
        dim_names = dimensions if dimensions is not None else ["date"]

        async with httpx.AsyncClient(timeout=45) as c:
            try:
                token = await self._token(c, account_id)
            except Exception as e:
                log.warning(f"GA4: pipedream token failed: {e}")
                return {"connected": True, "provider": provider, "resolved": False,
                        "failure": "error", "error": "Couldn't reach the analytics service."}

            # 1. Resolve a property id from the account's own GA4 properties.
            prop, prop_name, failure = await self._ga4_property(c, token, account_id, eu, site_hint)
            if failure:
                return failure

            # 2. Run the report directly against the GA4 Data API.
            pid = prop.split("/")[-1]
            payload = {
                "dateRanges": [{"startDate": f"{days + offset_days}daysAgo",
                                "endDate": f"{offset_days + 1}daysAgo" if complete_days else (f"{offset_days}daysAgo" if offset_days else 'today')}],
                "dimensions": [{"name": d} for d in dim_names],
                "metrics": [{"name": m} for m in metric_names],
                "limit": 100,
            }
            st, rep = await self._proxy(
                c, token, account_id, eu, "POST",
                f"https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport", payload)
            if st >= 400:
                return {"connected": True, "provider": provider, "resolved": True,
                        "failure": "error", "reconnect_helps": st in (401, 403),
                        "error": self._api_error(rep, "GA4")}
            return {"connected": True, "provider": provider, "resolved": True,
                    "window_days": days, "property": prop_name or prop, "property_id": prop,
                    "data": self._format_ga4(rep)}

    async def ga4_funnel(self, company_id: str, *, days: int = 30,
                         steps: list[tuple[str, str]] | None = None) -> dict:
        """A GA4 funnel from the SAME connected property - no extra API or credential, just
        the Data API's runFunnelReport (v1alpha). Defaults to an engagement funnel built from
        auto-collected events (session_start → page_view → user_engagement → scroll), so it
        works without any custom event setup; pass `steps` to define a real conversion funnel
        once the site tracks those events."""
        import httpx
        provider = "google_analytics"
        if not is_provider_connected(self._integrations, company_id, provider):
            return {"connected": False, "provider": provider}
        account_id, eu = self._account(company_id, provider)
        if not account_id:
            return {"connected": False, "provider": provider}
        steps = steps or [
            ("Session start", "session_start"),
            ("Viewed a page", "page_view"),
            ("Engaged", "user_engagement"),
            ("Scrolled", "scroll"),
        ]
        async with httpx.AsyncClient(timeout=45) as c:
            try:
                token = await self._token(c, account_id)
            except Exception as e:
                log.warning(f"GA4 funnel: pipedream token failed: {e}")
                return {"connected": True, "provider": provider, "resolved": False,
                        "failure": "error", "error": "Couldn't reach the analytics service."}
            st, body = await self._proxy(
                c, token, account_id, eu, "GET",
                "https://analyticsadmin.googleapis.com/v1beta/accountSummaries")
            if st == 403:
                return self._scope_failure(provider, body)
            prop, prop_name = self._first_property(body)
            if not prop:
                return {"connected": True, "provider": provider, "resolved": True,
                        "failure": "no_property", "error": "No GA4 property on the connected account."}
            pid = prop.split("/")[-1]
            payload = {
                "dateRanges": [{"startDate": f"{days}daysAgo", "endDate": "today"}],
                "funnel": {"steps": [
                    {"name": name, "filterExpression": {"funnelEventFilter": {"eventName": ev}}}
                    for name, ev in steps
                ]},
            }
            st, rep = await self._proxy(
                c, token, account_id, eu, "POST",
                f"https://analyticsdata.googleapis.com/v1alpha/properties/{pid}:runFunnelReport", payload)
            if st >= 400:
                return {"connected": True, "provider": provider, "resolved": True,
                        "failure": "error", "reconnect_helps": st in (401, 403),
                        "error": self._api_error(rep, "GA4 funnel")}
            return {"connected": True, "provider": provider, "resolved": True,
                    "window_days": days, "property": prop_name or prop,
                    "data": self._format_funnel(rep)}

    @staticmethod
    def _format_funnel(rep: dict) -> dict:
        table = rep.get("funnelTable") or {}
        dim_h = [d.get("name") for d in table.get("dimensionHeaders", [])]
        met_h = [m.get("name") for m in table.get("metricHeaders", [])]
        steps = []
        for r in table.get("rows", []):
            dvals = [d.get("value") for d in r.get("dimensionValues", [])]
            mvals = [m.get("value") for m in r.get("metricValues", [])]
            row = {**dict(zip(dim_h, dvals)), **dict(zip(met_h, mvals))}
            name = row.get("funnelStepName") or (dvals[0] if dvals else "")
            try:
                users = int(float((mvals[0] if mvals else 0) or 0))
            except Exception:
                users = 0
            order = 0
            try:
                order = int(float(row.get("funnelStepNumber") or 0))
            except Exception:
                order = 0
            steps.append({"step": name, "users": users, "_order": order})
        # GA4 returns rows in step order, but sort defensively if a step number is present.
        if any(s["_order"] for s in steps):
            steps.sort(key=lambda s: s["_order"])
        for s in steps:
            s.pop("_order", None)
        return {"steps": steps, "step_count": len(steps)}

    # ── Search Console ────────────────────────────────────────────────────────

    async def search_console_report(
        self, company_id: str, *, days: int = 28,
        dimensions: list[str] | None = None, row_limit: int = 10,
        site_hint: str | None = None, offset_days: int = 0,
        complete_days: bool = False,
    ) -> dict:
        import httpx
        from datetime import datetime, timezone, timedelta
        provider = "google_search_console"
        if not is_provider_connected(self._integrations, company_id, provider):
            return {"connected": False, "provider": provider}
        account_id, eu = self._account(company_id, provider)
        if not account_id:
            return {"connected": False, "provider": provider}

        dims = dimensions if dimensions is not None else ["query"]
        # offset_days shifts the whole window back, so a previous period can be pulled for
        # period-over-period comparison (winning / declining keywords).
        end = datetime.now(timezone.utc).date() - timedelta(days=offset_days)
        start = end - timedelta(days=days)
        if complete_days:
            end -= timedelta(days=1)

        async with httpx.AsyncClient(timeout=45) as c:
            try:
                token = await self._token(c, account_id)
            except Exception as e:
                log.warning(f"GSC: pipedream token failed: {e}")
                return {"connected": True, "provider": provider, "resolved": False,
                        "failure": "error", "error": "Couldn't reach the analytics service."}

            # 1. Resolve a verified site.
            st, body = await self._proxy(
                c, token, account_id, eu, "GET",
                "https://www.googleapis.com/webmasters/v3/sites")
            if st == 403:
                return self._scope_failure(provider, body)
            site = self._pick_site(body, site_hint)
            if not site:
                error = (
                    "The connected Google account has no verified Search Console "
                    "site, so there's nothing to report on yet. Verify this site in "
                    "Search Console, or connect an account that already has it."
                )
                if site_hint and ((body.get("siteEntry") or body.get("_list") or [])):
                    error = (
                        "Search Console is connected, but it has no verified property "
                        "matching this audit domain. No Search Console metrics were used."
                    )
                return {"connected": True, "provider": provider, "resolved": True,
                        "failure": "no_property",
                        "error": error}

            # 2. Query search analytics directly.
            from urllib.parse import quote
            target = (f"https://www.googleapis.com/webmasters/v3/sites/"
                      f"{quote(site, safe='')}/searchAnalytics/query")
            payload = {"startDate": start.isoformat(), "endDate": end.isoformat(),
                       "dimensions": dims, "rowLimit": row_limit}
            st, rep = await self._proxy(c, token, account_id, eu, "POST", target, payload)
            if st >= 400:
                return {"connected": True, "provider": provider, "resolved": True,
                        "failure": "error", "reconnect_helps": st in (401, 403),
                        "error": self._api_error(rep, "Search Console")}
            return {"connected": True, "provider": provider, "resolved": True,
                    "window_days": days, "site": site,
                    "data": self._format_gsc(rep, dims)}

    async def search_console_seo(self, company_id: str, *, site_hint: str, urls: list[str] = (),
                                 days: int = 28, inspect: int = 8) -> dict:
        """What Google itself reports for the site: the searches and pages that earned impressions,
        and its index verdict for each of `urls` (the pages the crawl read). One site resolution
        for all of it. A part Google refuses is left empty; the rest is still returned."""
        import httpx
        from datetime import datetime, timezone, timedelta
        from urllib.parse import quote
        provider = "google_search_console"
        if not is_provider_connected(self._integrations, company_id, provider):
            return {"connected": False}
        account_id, eu = self._account(company_id, provider)
        if not account_id:
            return {"connected": False}
        async with httpx.AsyncClient(timeout=45) as c:
            try:
                token = await self._token(c, account_id)
            except Exception as e:
                log.warning(f"GSC: token failed: {e}")
                return {"connected": True, "error": "Search Console could not be reached."}
            st, body = await self._proxy(c, token, account_id, eu, "GET",
                                         "https://www.googleapis.com/webmasters/v3/sites")
            if st >= 400:
                return {"connected": True, "error": self._api_error(body, "Search Console")}
            site = self._pick_site(body, site_hint)
            if not site:
                return {"connected": True, "error": "The connected account has no verified "
                                                    "Search Console property for this site."}
            # Search data settles over a couple of days; the last full day is the window's end.
            end = datetime.now(timezone.utc).date() - timedelta(days=2)
            out: dict = {"connected": True, "site": site, "window_days": days}
            target = f"https://www.googleapis.com/webmasters/v3/sites/{quote(site, safe='')}/searchAnalytics/query"
            for dim, limit, key in (("query", 25, "top_queries"), ("page", 15, "top_pages")):
                st, rep = await self._proxy(c, token, account_id, eu, "POST", target, {
                    "startDate": (end - timedelta(days=days)).isoformat(), "endDate": end.isoformat(),
                    "dimensions": [dim], "rowLimit": limit})
                out[key] = self._format_gsc(rep, [dim])["rows"] if st < 400 else []
            index = []
            for url in list(urls)[:inspect]:
                st, rep = await self._proxy(
                    c, token, account_id, eu, "POST",
                    "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
                    {"inspectionUrl": url, "siteUrl": site})
                found = ((rep.get("inspectionResult") or {}).get("indexStatusResult") or {}) if st < 400 else {}
                if found:
                    index.append({"url": url, "verdict": found.get("verdict"),
                                  "coverage": found.get("coverageState"),
                                  "last_crawled": (found.get("lastCrawlTime") or "")[:10] or None,
                                  "google_canonical": found.get("googleCanonical")})
            out["index_status"] = index
            return out

    # ── Parsing / formatting (compact, for the model) ──────────────────────────

    @staticmethod
    def _first_property(body: dict) -> tuple[str | None, str | None]:
        for acc in (body.get("accountSummaries") or []):
            for ps in (acc.get("propertySummaries") or []):
                if ps.get("property"):
                    return ps["property"], ps.get("displayName")
        return None, None

    @staticmethod
    def _pick_site(body: dict, hint: str | None) -> str | None:
        entries = body.get("siteEntry") or body.get("_list") or []
        sites = [e.get("siteUrl") for e in entries
                 if isinstance(e, dict) and e.get("siteUrl")
                 and (e.get("permissionLevel") != "siteUnverifiedUser")]
        if not sites:
            return None
        if hint:
            from urllib.parse import urlparse
            raw_hint = hint if "://" in hint else f"https://{hint}"
            h = (urlparse(raw_hint).hostname or "").lower().removeprefix("www.")
            for s in sites:
                raw_site = s.replace("sc-domain:", "https://", 1)
                site_host = (urlparse(raw_site).hostname or "").lower().removeprefix("www.")
                if h and site_host == h:
                    return s
            # A connected account is not evidence for an unrelated audit target. Falling
            # back to the first verified property leaked the workspace's own GSC numbers
            # into third-party site audits.
            return None
        return sites[0]

    @staticmethod
    def _format_ga4(rep: dict) -> dict:
        dim_h = [d.get("name") for d in rep.get("dimensionHeaders", [])]
        met_h = [m.get("name") for m in rep.get("metricHeaders", [])]
        rows = []
        for r in rep.get("rows", []):
            dvals = [d.get("value") for d in r.get("dimensionValues", [])]
            mvals = [m.get("value") for m in r.get("metricValues", [])]
            rows.append({**dict(zip(dim_h, dvals)), **dict(zip(met_h, mvals))})
        totals = {}
        for t in rep.get("totals", []):
            totals = dict(zip(met_h, [m.get("value") for m in t.get("metricValues", [])]))
        return {"dimensions": dim_h, "metrics": met_h, "totals": totals,
                "rows": rows, "row_count": len(rows)}

    @staticmethod
    def _format_gsc(rep: dict, dims: list[str]) -> dict:
        rows = []
        for r in rep.get("rows", []):
            keys = r.get("keys", [])
            rows.append({
                **dict(zip(dims, keys)),
                "clicks": r.get("clicks"), "impressions": r.get("impressions"),
                "ctr": r.get("ctr"), "position": r.get("position"),
            })
        agg = {
            "clicks": sum((r.get("clicks") or 0) for r in rows),
            "impressions": sum((r.get("impressions") or 0) for r in rows),
        }
        return {"dimensions": dims, "totals": agg, "rows": rows, "row_count": len(rows)}

    @staticmethod
    def _api_error(body: dict, label: str) -> str:
        err = body.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        return f"The {label} API rejected the request: {msg or 'unknown error'}"

    @staticmethod
    def _scope_failure(provider: str, body: dict) -> dict:
        label = "Google Analytics" if provider == "google_analytics" else "Search Console"
        return {"connected": True, "provider": provider, "resolved": True,
                "failure": "empty", "reconnect_helps": True,
                "error": (f"{label} is connected but read access wasn't granted. Reconnect and "
                          f"allow the 'view your {label} data' permission.")}
