"""The dashboard's website analytics: GA4 and Search Console in one read.

The founder connected Google Analytics and Search Console and still saw nothing - the
numbers only came out when they asked Alex in chat. This gathers what a dashboard shows:
headline totals against the previous period, a live count, daily traffic, where visitors
come from, which pages and searches bring them, devices and countries.

Each source is read once: the GA4 property is resolved a single time and seven reports go
in two batch requests; Search Console's queries run side by side. Nothing is estimated -
a source that is not connected, or has no data, says so and its numbers stay empty.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from app.core.logger import get_logger

log = get_logger(__name__)

CACHE_SECONDS = 180
#: Older than CACHE_SECONDS but younger than this, the last result is served AT ONCE and a
#: fresh one is fetched behind it. The tab used to sit blank for the whole round of Google
#: calls every time the cache had lapsed; the page re-reads every minute, so it catches up
#: on its next read.
STALE_SECONDS = 6 * 3600
_cache: dict[tuple[str, int], tuple[float, dict]] = {}
_refreshing: set[tuple[str, int]] = set()
_tasks: set = set()                  # keeps background refreshes referenced until they finish


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _rows(rep: dict) -> list[dict]:
    """GA4 report rows as {dimension/metric name: value} dicts."""
    dims = [d.get("name") for d in rep.get("dimensionHeaders") or []]
    mets = [m.get("name") for m in rep.get("metricHeaders") or []]
    out = []
    for r in rep.get("rows") or []:
        row = dict(zip(dims, [d.get("value") for d in r.get("dimensionValues") or []]))
        row.update(zip(mets, [_num(m.get("value")) for m in r.get("metricValues") or []]))
        out.append(row)
    return out


def _range(days: int, previous: bool = False) -> dict:
    """GA4 date range: the last `days` complete days, or the period before them."""
    if previous:
        return {"startDate": f"{2 * days}daysAgo", "endDate": f"{days + 1}daysAgo"}
    return {"startDate": f"{days}daysAgo", "endDate": "yesterday"}


def _totals(rows: list[dict], range_name: str) -> dict:
    row = next((r for r in rows if r.get("dateRange") == range_name), None) or {}
    return {
        "visitors": int(row.get("activeUsers", 0)),
        "sessions": int(row.get("sessions", 0)),
        "pageviews": int(row.get("screenPageViews", 0)),
        "key_events": int(row.get("keyEvents", 0)),
        "revenue": round(row.get("totalRevenue", 0.0), 2),
    }


class SiteAnalyticsService:
    def __init__(self, reports=None):
        from app.services.analytics.analytics_reports_service import AnalyticsReportsService
        self._r = reports or AnalyticsReportsService()

    async def overview(self, company_id: str, days: int = 7, *, fresh: bool = False) -> dict:
        days = 28 if days > 7 else 7
        key = (company_id, days)
        hit = _cache.get(key)
        if hit and not fresh:
            age = time.time() - hit[0]
            if age < CACHE_SECONDS:
                return hit[1]
            if age < STALE_SECONDS:
                if key not in _refreshing:
                    _refreshing.add(key)
                    task = asyncio.create_task(self._refresh(key, company_id, days))
                    _tasks.add(task)
                    task.add_done_callback(_tasks.discard)
                return hit[1]
        return await self._read(key, company_id, days)

    async def _refresh(self, key: tuple[str, int], company_id: str, days: int) -> None:
        try:
            await self._read(key, company_id, days)
        except Exception as e:  # noqa: BLE001 - the stale copy stays until the next try
            log.warning(f"site analytics background refresh failed: {type(e).__name__}: {e}")
        finally:
            _refreshing.discard(key)

    async def _read(self, key: tuple[str, int], company_id: str, days: int) -> dict:
        site = self._website(company_id)
        ga4, gsc = await asyncio.gather(self._ga4(company_id, days, site),
                                        self._gsc(company_id, days, site))
        out = {"days": days, "generated_at": datetime.now(timezone.utc).isoformat(),
               "website": site, "ga4": ga4, "gsc": gsc}
        _cache[key] = (time.time(), out)
        return out

    @staticmethod
    def _website(company_id: str) -> str | None:
        try:
            from app.repositories.company_repository import CompanyRepository
            return (CompanyRepository().get_by_id(company_id) or {}).get("website") or None
        except Exception:  # noqa: BLE001
            return None

    # ── GA4 ───────────────────────────────────────────────────────────────────

    async def _ga4(self, company_id: str, days: int, site: str | None) -> dict:
        import httpx

        from app.utils.provider_utils import is_provider_connected
        r = self._r
        if not is_provider_connected(r._integrations, company_id, "google_analytics"):
            return {"connected": False}
        account_id, eu = r._account(company_id, "google_analytics")
        if not account_id:
            return {"connected": False}
        try:
            async with httpx.AsyncClient(timeout=45) as c:
                token = await r._token(c, account_id)
                prop, prop_name, failure = await r._ga4_property(c, token, account_id, eu, site)
                if failure:
                    return {"connected": True, "error": failure.get("error"),
                            "reconnect_helps": failure.get("failure") == "scope"}
                base = f"https://analyticsdata.googleapis.com/v1beta/properties/{prop.split('/')[-1]}"
                cur = _range(days)

                def report(dims, metrics, limit=10, ranges=None, order=None):
                    body = {"dateRanges": ranges or [cur],
                            "dimensions": [{"name": d} for d in dims],
                            "metrics": [{"name": m} for m in metrics], "limit": limit}
                    if order:
                        body["orderBys"] = [{"metric": {"metricName": order}, "desc": True}]
                    return body

                batch_a = [
                    report([], ["activeUsers", "sessions", "screenPageViews", "keyEvents", "totalRevenue"],
                           ranges=[cur, _range(days, previous=True)]),
                    report(["date"], ["activeUsers", "sessions"], limit=100),
                    report(["sessionDefaultChannelGroup"], ["sessions", "activeUsers"], order="sessions"),
                    report(["sessionSource"], ["sessions"], order="sessions"),
                    report(["landingPage"], ["sessions"], order="sessions"),
                ]
                batch_b = [
                    report(["deviceCategory"], ["activeUsers"], order="activeUsers"),
                    report(["country"], ["activeUsers"], order="activeUsers"),
                ]
                (sa, a), (sb, b), (sr, rt) = await asyncio.gather(
                    r._proxy(c, token, account_id, eu, "POST", f"{base}:batchRunReports", {"requests": batch_a}),
                    r._proxy(c, token, account_id, eu, "POST", f"{base}:batchRunReports", {"requests": batch_b}),
                    r._proxy(c, token, account_id, eu, "POST", f"{base}:runRealtimeReport",
                             {"dimensions": [{"name": "minutesAgo"}], "metrics": [{"name": "activeUsers"}],
                              "limit": 60}),
                )
        except Exception as e:  # noqa: BLE001
            log.warning(f"site analytics GA4 failed [{company_id[:8]}]: {e}")
            return {"connected": True, "error": "Couldn't reach Google Analytics just now."}
        if sa >= 400:
            return {"connected": True, "error": r._api_error(a, "GA4"), "reconnect_helps": sa in (401, 403)}

        reps = [_rows(x) for x in (a.get("reports") or [])] + [[]] * 5
        more = [_rows(x) for x in (b.get("reports") or [])] if sb < 400 else []
        more += [[]] * 2
        totals_rows, daily, channels, sources, pages = reps[:5]
        devices, countries = more[:2]

        per_minute = [0] * 30
        if sr < 400:
            for row in _rows(rt):
                m = int(_num(row.get("minutesAgo")))
                if 0 <= m < 30:
                    per_minute[29 - m] = int(row.get("activeUsers", 0))

        def pick(rows, key, metric, label="name"):
            return [{label: row.get(key) or "(not set)", "value": int(row.get(metric, 0))} for row in rows]

        return {
            "connected": True,
            "property": prop_name or prop,
            "totals": _totals(totals_rows, "date_range_0"),
            "previous": _totals(totals_rows, "date_range_1"),
            "daily": sorted(({"date": row["date"], "visitors": int(row.get("activeUsers", 0)),
                              "sessions": int(row.get("sessions", 0))} for row in daily if row.get("date")),
                            key=lambda d: d["date"]),
            "channels": pick(channels, "sessionDefaultChannelGroup", "sessions"),
            "sources": pick(sources, "sessionSource", "sessions"),
            "landing_pages": pick(pages, "landingPage", "sessions", label="page"),
            "devices": pick(devices, "deviceCategory", "activeUsers"),
            "countries": pick(countries, "country", "activeUsers"),
            "realtime": {"active_now": sum(per_minute[-5:]) if sr < 400 else None,
                         "per_minute": per_minute if sr < 400 else []},
        }

    # ── Search Console ────────────────────────────────────────────────────────

    async def _gsc(self, company_id: str, days: int, site_hint: str | None) -> dict:
        import httpx

        from app.utils.provider_utils import is_provider_connected
        r = self._r
        if not is_provider_connected(r._integrations, company_id, "google_search_console"):
            return {"connected": False}
        account_id, eu = r._account(company_id, "google_search_console")
        if not account_id:
            return {"connected": False}
        # Search Console data lands two to three days late; a window ending today reads as
        # a fall in clicks that never happened.
        end = datetime.now(timezone.utc).date() - timedelta(days=2)
        start = end - timedelta(days=days - 1)
        p_end = start - timedelta(days=1)
        p_start = p_end - timedelta(days=days - 1)
        try:
            async with httpx.AsyncClient(timeout=45) as c:
                token = await r._token(c, account_id)
                st, body = await r._proxy(c, token, account_id, eu, "GET",
                                          "https://www.googleapis.com/webmasters/v3/sites")
                if st == 403:
                    return {"connected": True, "error": "Search Console needs to be reconnected.",
                            "reconnect_helps": True}
                site = r._pick_site(body, site_hint)
                if not site:
                    return {"connected": True,
                            "error": "No verified Search Console property matches your website yet."}
                target = f"https://www.googleapis.com/webmasters/v3/sites/{quote(site, safe='')}/searchAnalytics/query"

                def q(dims, s, e, limit=10):
                    return r._proxy(c, token, account_id, eu, "POST", target,
                                    {"startDate": s.isoformat(), "endDate": e.isoformat(),
                                     "dimensions": dims, "rowLimit": limit})

                results = await asyncio.gather(
                    q([], start, end), q([], p_start, p_end), q(["date"], start, end, 100),
                    q(["query"], start, end), q(["page"], start, end), q(["country"], start, end))
        except Exception as e:  # noqa: BLE001
            log.warning(f"site analytics GSC failed [{company_id[:8]}]: {e}")
            return {"connected": True, "error": "Couldn't reach Search Console just now."}
        if results[0][0] >= 400:
            return {"connected": True, "error": r._api_error(results[0][1], "Search Console"),
                    "reconnect_helps": results[0][0] in (401, 403)}

        def rows(i):
            st, rep = results[i]
            return rep.get("rows") or [] if st < 400 else []

        def total(i):
            row = (rows(i) or [{}])[0]
            return {"clicks": int(row.get("clicks", 0)), "impressions": int(row.get("impressions", 0)),
                    "ctr": round(_num(row.get("ctr")) * 100, 2),
                    "position": round(_num(row.get("position")), 1) if row.get("position") else None}

        def keyed(i, label):
            return [{label: (row.get("keys") or ["(not set)"])[0], "clicks": int(row.get("clicks", 0)),
                     "impressions": int(row.get("impressions", 0)),
                     "position": round(_num(row.get("position")), 1)} for row in rows(i)]

        return {
            "connected": True, "site": site,
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "totals": total(0), "previous": total(1),
            "daily": [{"date": (row.get("keys") or [""])[0], "clicks": int(row.get("clicks", 0)),
                       "impressions": int(row.get("impressions", 0))} for row in rows(2)],
            "queries": keyed(3, "query"),
            "pages": keyed(4, "page"),
            "countries": keyed(5, "country"),
        }
