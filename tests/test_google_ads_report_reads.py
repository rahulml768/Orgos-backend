"""Report reads must preserve dates, attribution and actual API failures."""

import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.analytics.google_ads_api_service import GoogleAdsApiService
from app.services.analytics.google_ads_report_builder import _spec_asset_groups, _spec_changes, build_google_ads_report


@pytest.fixture
def svc():
    service = GoogleAdsApiService()
    service.customer_id = AsyncMock(return_value="123")
    service.account_currency = AsyncMock(return_value="INR")
    service._call = AsyncMock(return_value=(200, {"_list": [{"results": []}]}))
    return service


@pytest.mark.parametrize("days", [1, 10, 90])
def test_asset_group_custom_date_ranges_and_omitted_metrics(svc, days):
    svc._call.return_value = (200, {"_list": [{"results": [{
        "assetGroup": {"name": "New group"}, "campaign": {"name": "PMax"},
    }]}]})
    result = asyncio.run(svc.asset_groups("co", days=days))
    query = svc._call.await_args.args[3]["query"]
    assert f"LAST_{days}_DAYS" not in query
    assert f"'{date.today() - timedelta(days=days)}'" in query
    assert "BETWEEN" in query
    assert result["success"]
    group = result["asset_groups"][0]
    assert group["cost"] == group["conversions_value"] == group["clicks"] == 0


@pytest.mark.parametrize("method", ["asset_groups", "change_history"])
@pytest.mark.parametrize("error", ["google_ads not connected", {"message": "permission denied"}])
def test_failed_read_is_not_reported_as_empty_success(svc, method, error):
    svc._call.return_value = (403, {"error": error})
    result = asyncio.run(getattr(svc, method)("co"))
    assert result["success"] is False
    assert result["error"] == (error if isinstance(error, str) else error["message"])


def test_change_history_does_not_claim_other_api_clients_as_orgos(svc):
    svc._call.return_value = (200, {"_list": [{"results": [
        {"changeEvent": {"clientType": "GOOGLE_ADS_API"}},
        {"changeEvent": {"clientType": "GOOGLE_ADS_AUTOMATED_RULE"}},
    ]}]})
    result = asyncio.run(svc.change_history("co", days=10, limit=2))
    query = svc._call.await_args.args[3]["query"]
    assert "LAST_10_DAYS" not in query
    assert f"change_event.change_date_time >= '{date.today() - timedelta(days=10)}'" in query
    assert result["by_api"] == result["by_other"] == 1
    assert "by_us" not in result
    assert result["possibly_truncated"] is True
    spec, _, rows = _spec_changes(10, result)
    assert rows[0][5] == "through the Google Ads API"
    assert "Through OrgOS" not in str(spec)
    assert "made by hand" not in str(spec)
    assert any(s["heading"] == "Result limit reached" for s in spec["sections"])


def test_empty_history_does_not_prove_no_changes(svc):
    result = asyncio.run(svc.change_history("co"))
    spec, _, _ = _spec_changes(14, result)
    assert "account was not touched" not in str(spec)
    assert "not covered" in str(spec)


@pytest.mark.parametrize("url,wrong", [
    ("https://example.com/", False),
    ("https://www.example.com/product", False),
    ("https://shop.example.com/", False),
    ("https://example.com.evil.test/", True),
    ("https://evil.test/example.com", True),
    ("https://notexample.com/", True),
])
def test_landing_domain_comparison_uses_hostname(url, wrong):
    spec, _, _ = _spec_asset_groups(30, {"asset_groups": [{
        "name": "PMax", "campaign_status": "ENABLED", "final_url": url,
    }]}, "example.com")
    item = spec["sections"][0]["items"][0]
    assert (item["status"] == "issue") is wrong


@pytest.mark.parametrize("kind", ["changes", "asset_groups"])
def test_new_report_types_publish_real_rows_and_correct_window(svc, monkeypatch, kind):
    monkeypatch.setattr("app.services.analytics.google_ads_api_service.GoogleAdsApiService", lambda: svc)
    svc.change_history = AsyncMock(return_value={"success": True, "events": [{"via": "GOOGLE_ADS_API"}]})
    svc.asset_groups = AsyncMock(return_value={"success": True, "asset_groups": [{"name": "PMax"}]})
    agent = MagicMock(company_id="co", ROLE="google_ads_manager")
    agent._require_connected.return_value = None
    agent._company_website.return_value = "https://example.com"
    result, action = build_google_ads_report(agent, kind, days=90)
    assert result["connected"] is True
    assert result["days"] == (30 if kind == "changes" else 90)
    agent._publish_report.assert_called_once()
    agent._publish_table.assert_called_once()


@pytest.mark.parametrize("failed", ["campaign_period_metrics", "campaign_guardian", "conversion_tracking_health"])
def test_account_health_never_publishes_when_a_required_read_failed(svc, monkeypatch, failed):
    monkeypatch.setattr("app.services.analytics.google_ads_api_service.GoogleAdsApiService", lambda: svc)
    for method in ("campaign_period_metrics", "campaign_guardian", "conversion_tracking_health"):
        setattr(svc, method, AsyncMock(return_value={"success": method != failed}))
    agent = MagicMock(company_id="co", ROLE="google_ads_manager")
    agent._require_connected.return_value = None
    build_google_ads_report(agent, "account_health")
    agent._err.assert_called_once()
    agent._publish_report.assert_not_called()
