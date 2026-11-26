"""Dashboard website analytics: GA4 and Search Console read once, parsed, never invented."""

import asyncio

import pytest

from app.services.analytics import site_analytics_service as sas


def _ga_report(dims, mets, rows):
    return {"dimensionHeaders": [{"name": d} for d in dims], "metricHeaders": [{"name": m} for m in mets],
            "rows": [{"dimensionValues": [{"value": v} for v in r[:len(dims)]],
                      "metricValues": [{"value": str(v)} for v in r[len(dims):]]} for r in rows]}


class FakeReports:
    """Stands in for AnalyticsReportsService: the same private surface the overview uses."""

    def __init__(self, connected=("google_analytics", "google_search_console")):
        self.connected = set(connected)
        self._integrations = object()
        self.calls = []

    def _account(self, company_id, provider):
        return ("acct", "eu") if provider in self.connected else (None, company_id)

    async def _token(self, c, account_id):
        return "tok"

    async def _ga4_property(self, c, token, account_id, eu, site_hint):
        return "properties/1", "Agentra", None

    def _pick_site(self, body, hint):
        return "https://agentra.live/"

    @staticmethod
    def _api_error(body, label):
        return f"{label} error"

    async def _proxy(self, c, token, account_id, eu, method, url, body=None):
        self.calls.append(url)
        if url.endswith(":batchRunReports") and len(body["requests"]) == 5:
            return 200, {"reports": [
                _ga_report(["dateRange"], ["activeUsers", "sessions", "screenPageViews", "keyEvents", "totalRevenue"],
                           [["date_range_0", 120, 150, 400, 6, 0], ["date_range_1", 100, 130, 350, 4, 0]]),
                _ga_report(["date"], ["activeUsers", "sessions"], [["20261120", 20, 25], ["20261119", 15, 18]]),
                _ga_report(["sessionDefaultChannelGroup"], ["sessions", "activeUsers"], [["Organic Search", 90, 80]]),
                _ga_report(["sessionSource"], ["sessions"], [["google", 90]]),
                _ga_report(["landingPage"], ["sessions"], [["/", 110]]),
            ]}
        if url.endswith(":batchRunReports"):
            return 200, {"reports": [_ga_report(["deviceCategory"], ["activeUsers"], [["desktop", 90]]),
                                     _ga_report(["country"], ["activeUsers"], [["India", 70]])]}
        if url.endswith(":runRealtimeReport"):
            return 200, _ga_report(["minutesAgo"], ["activeUsers"], [["00", 2], ["03", 1], ["20", 5]])
        if url.endswith("/sites"):
            return 200, {"siteEntry": [{"siteUrl": "https://agentra.live/"}]}
        if url.endswith("searchAnalytics/query"):
            dims = body["dimensions"]
            if not dims:
                # The current window ends two days ago (Search Console's lag); the previous
                # window ends before the current one starts.
                from datetime import datetime, timedelta, timezone
                current_end = (datetime.now(timezone.utc).date() - timedelta(days=2)).isoformat()
                prev = body["endDate"] != current_end
                return 200, {"rows": [{"clicks": 4 if prev else 9, "impressions": 30, "ctr": 0.3, "position": 3.25}]}
            return 200, {"rows": [{"keys": ["agentra"], "clicks": 3, "impressions": 10, "ctr": 0.3, "position": 2.0}]}
        return 404, {}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    sas._cache.clear()
    monkeypatch.setattr(sas.SiteAnalyticsService, "_website", staticmethod(lambda cid: "https://agentra.live"))
    import app.utils.provider_utils as pu
    monkeypatch.setattr(pu, "is_provider_connected",
                        lambda integ, cid, provider: provider in _CONNECTED)


_CONNECTED: set = set()


def _overview(reports, days=7):
    _CONNECTED.clear()
    _CONNECTED.update(reports.connected)
    return asyncio.run(sas.SiteAnalyticsService(reports).overview("c1", days))


def test_ga4_totals_compare_with_the_previous_period_and_lists_are_parsed():
    ga4 = _overview(FakeReports())["ga4"]
    assert ga4["totals"] == {"visitors": 120, "sessions": 150, "pageviews": 400, "key_events": 6, "revenue": 0}
    assert ga4["previous"]["visitors"] == 100
    assert [d["date"] for d in ga4["daily"]] == ["20261119", "20261120"]          # oldest first
    assert ga4["channels"] == [{"name": "Organic Search", "value": 90}]
    assert ga4["landing_pages"] == [{"page": "/", "value": 110}]
    assert ga4["devices"][0]["name"] == "desktop" and ga4["countries"][0]["name"] == "India"


def test_realtime_counts_the_last_five_minutes_and_keeps_thirty_points():
    rt = _overview(FakeReports())["ga4"]["realtime"]
    assert len(rt["per_minute"]) == 30 and rt["per_minute"][-1] == 2   # minutesAgo 0 is the last point
    assert rt["active_now"] == 3                                        # minutes 0 and 3, not 20


def test_search_console_totals_previous_and_queries():
    gsc = _overview(FakeReports())["gsc"]
    assert gsc["site"] == "https://agentra.live/"
    assert gsc["totals"]["clicks"] == 9 and gsc["previous"]["clicks"] == 4
    assert gsc["totals"]["ctr"] == 30.0 and gsc["totals"]["position"] == 3.2
    assert gsc["queries"][0] == {"query": "agentra", "clicks": 3, "impressions": 10, "position": 2.0}


def test_a_source_that_is_not_connected_reports_nothing():
    out = _overview(FakeReports(connected=("google_search_console",)))
    assert out["ga4"] == {"connected": False}
    assert out["gsc"]["connected"] is True


def test_results_are_cached_per_company_and_window():
    r = FakeReports()
    _overview(r)
    n = len(r.calls)
    _overview(r)
    assert len(r.calls) == n            # second read served from cache
    _overview(r, days=28)
    assert len(r.calls) > n             # a different window is its own read


def test_an_aged_result_is_served_at_once_and_refreshed_behind_it(monkeypatch):
    """The tab sat blank through every round of Google calls once the cache lapsed."""
    r = FakeReports()
    first = _overview(r)
    n = len(r.calls)
    key = ("c1", 7)
    sas._cache[key] = (sas._cache[key][0] - sas.CACHE_SECONDS - 5, first)     # lapsed, not stale

    async def read_twice():
        svc = sas.SiteAnalyticsService(r)
        served = await svc.overview("c1", 7)                  # no wait on Google
        calls_when_served = len(r.calls)
        await asyncio.gather(*list(sas._tasks))               # let the refresh behind it finish
        return served, calls_when_served

    served, calls_when_served = asyncio.run(read_twice())
    assert served is first and calls_when_served == n         # answered from the old copy
    assert len(r.calls) > n                                   # ...and a fresh read went out
    assert sas._cache[key][1] is not first and key not in sas._refreshing


def test_a_result_older_than_the_stale_window_is_read_fresh():
    r = FakeReports()
    first = _overview(r)
    sas._cache[("c1", 7)] = (sas._cache[("c1", 7)][0] - sas.STALE_SECONDS - 5, first)
    n = len(r.calls)
    assert _overview(r) is not first and len(r.calls) > n
