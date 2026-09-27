"""Google Ads report builder — distinct structures + publish wiring."""

from __future__ import annotations

from app.services.analytics.google_ads_report_builder import (
    REPORT_TYPES, _campaign_health, _spec_ads, _spec_budget, _spec_campaigns,
    _spec_conversions, _spec_keywords, _spec_performance, _spec_search_terms,
    _spec_account_health, _waste_negatives, build_google_ads_report,
)


def test_all_report_types_are_registered():
    assert set(REPORT_TYPES) == {
        "performance", "campaigns", "keywords", "search_terms", "ads",
        "budget", "conversions", "account_health", "asset_groups", "changes",
    }


def test_each_report_spec_has_a_distinct_title_and_sections():
    camps = [{
        "name": "AI Employee", "status": "ENABLED", "type": "SEARCH",
        "daily_budget": 100, "period_budget": 700, "spend": 97, "impressions": 1000,
        "clicks": 80, "ctr": 8.0, "avg_cpc": 1.2, "conversions": 10, "cpa": 9.7,
        "conversion_value": 200, "roas": 2.0, "budget_utilization_pct": 97,
        "search_is": 40, "lost_is_budget": 20, "lost_is_rank": 10,
    }, {
        "name": "Enterprise", "status": "ENABLED", "type": "SEARCH",
        "daily_budget": 100, "period_budget": 700, "spend": 200, "impressions": 500,
        "clicks": 40, "ctr": 8.0, "avg_cpc": 5.0, "conversions": 0, "cpa": None,
        "conversion_value": 0, "roas": None, "budget_utilization_pct": 28,
        "search_is": 10, "lost_is_budget": 0, "lost_is_rank": 50,
    }]
    totals = {"spend": 297, "impressions": 1500, "clicks": 120, "ctr": 8,
              "avg_cpc": 2.5, "conversions": 10, "conversion_rate": 8.3,
              "cpa": 29.7, "conversion_value": 200, "roas": 0.67}
    keywords = [{
        "keyword": "ai employee", "campaign": "AI Employee", "ad_group": "Core",
        "match_type": "PHRASE", "status": "ENABLED", "impressions": 100,
        "clicks": 20, "ctr": 20, "avg_cpc": 1, "cost": 20, "conversions": 5,
        "cpa": 4, "conversion_rate": 25, "quality_score": 8,
    }, {
        "keyword": "ai jobs", "campaign": "AI Employee", "ad_group": "Core",
        "match_type": "BROAD", "status": "ENABLED", "impressions": 200,
        "clicks": 30, "ctr": 15, "avg_cpc": 2, "cost": 60, "conversions": 0,
        "cpa": None, "conversion_rate": None, "quality_score": 3,
    }]
    terms = [
        {"term": "ai employee software", "campaign": "AI Employee", "cost": 10,
         "clicks": 5, "impressions": 50, "conversions": 2},
        {"term": "ai employee jobs", "campaign": "AI Employee", "cost": 40,
         "clicks": 20, "impressions": 100, "conversions": 0},
        {"term": "ai employee salary", "campaign": "AI Employee", "cost": 25,
         "clicks": 10, "impressions": 80, "conversions": 0},
    ]
    ads = [{
        "ad_id": "1", "campaign": "AI Employee", "ad_group": "Core",
        "status": "ENABLED", "approval": "APPROVED", "impressions": 100,
        "clicks": 10, "ctr": 10, "cost": 20, "conversions": 3, "cpa": 6.6,
        "headlines": ["Hire AI staff", "AI employee software"],
    }]
    health = {
        "verdict": "configured_but_silent", "tracking_status": "ENABLED",
        "recording": 0, "silent": 2, "instruction": "Tags may be missing.",
        "actions": [
            {"name": "Purchase", "status": "ENABLED", "primary": True,
             "category": "PURCHASE", "conversions": 0},
            {"name": "Sign Up", "status": "ENABLED", "primary": True,
             "category": "SIGNUP", "conversions": 0},
        ],
    }
    findings = [{"severity": "critical", "rule": "spend_without_conversions",
                 "campaign": "Enterprise", "detail": "$200 spent, 0 conv",
                 "recommend": "Investigate search terms"}]

    specs = [
        _spec_performance(7, totals, camps, keywords, terms, False)[0],
        _spec_campaigns(7, camps, False, findings)[0],
        _spec_keywords(30, keywords)[0],
        _spec_search_terms(14, terms)[0],
        _spec_ads(30, ads)[0],
        _spec_budget(7, camps)[0],
        _spec_conversions(30, health)[0],
        _spec_account_health(30, health, findings, camps, totals)[0],
    ]
    titles = [s["title"] for s in specs]
    assert len(titles) == len(set(titles)), titles
    # Structures must differ — first section heading unique across reports.
    first_heads = [s["sections"][0]["heading"] for s in specs]
    assert len(first_heads) == len(set(first_heads)), first_heads
    for s in specs:
        assert s.get("sections"), s["title"]
        assert s.get("stats") is not None


def test_campaign_health_marks_zero_conv_spend_critical_when_tracking_ok():
    label, st = _campaign_health(
        {"status": "ENABLED", "spend": 200, "conversions": 0}, tracking_ok=True)
    assert "Critical" in label and st == "issue"


def test_waste_negatives_from_jobs_salary_terms():
    negs = _waste_negatives([
        {"term": "ai employee jobs", "cost": 40, "conversions": 0},
        {"term": "ai employee salary", "cost": 25, "conversions": 0},
        {"term": "ai employee software", "cost": 10, "conversions": 2},
    ])
    assert "jobs" in negs and "salary" in negs
    assert "software" not in negs


def test_build_publishes_html_and_excel(monkeypatch):
    published = {"reports": [], "tables": []}

    class FakeAgent:
        ROLE = "google_ads_manager"
        company_id = "co1"

        def _require_connected(self):
            return None

        def _err(self, tool, msg):
            return {"error": msg}, {"type": "error", "tool": tool}

        def _publish_report(self, title, spec):
            published["reports"].append((title, spec))

        def _publish_table(self, title, headers, rows):
            published["tables"].append((title, headers, rows))

    class FakeSvc:
        async def campaign_period_metrics(self, *a, **k):
            return {"success": True, "campaigns": [{
                "name": "Brand", "status": "ENABLED", "type": "SEARCH",
                "daily_budget": 50, "period_budget": 350, "spend": 40, "impressions": 100,
                "clicks": 10, "ctr": 10, "avg_cpc": 4, "conversions": 2, "cpa": 20,
                "conversion_value": 80, "roas": 2, "budget_utilization_pct": 80,
                "search_is": 50, "lost_is_budget": 5, "lost_is_rank": 10,
            }], "totals": {
                "spend": 40, "impressions": 100, "clicks": 10, "ctr": 10,
                "avg_cpc": 4, "conversions": 2, "conversion_rate": 20,
                "cpa": 20, "conversion_value": 80, "roas": 2,
            }}

        async def keyword_performance(self, *a, **k):
            return {"success": True, "keywords": []}

        async def search_terms(self, *a, **k):
            return {"success": True, "terms": []}

        async def conversion_tracking_health(self, *a, **k):
            return {"success": True, "verdict": "recording", "actions": [],
                    "recording": 1, "silent": 0}

    monkeypatch.setattr(
        "app.services.analytics.google_ads_api_service.GoogleAdsApiService", FakeSvc)

    out, action = build_google_ads_report(FakeAgent(), "performance", days=7)
    assert out.get("connected") is True
    assert action.get("type") == "google_ads_report"
    assert published["reports"], "HTML report must publish"
    assert published["tables"], "Excel sidecar must publish"
    title, spec = published["reports"][0]
    assert "Performance" in title
    assert any("What happened" in (s.get("heading") or "") for s in spec["sections"])


def test_unknown_report_type_errors():
    class FakeAgent:
        ROLE = "google_ads_manager"
        company_id = "co1"

        def _require_connected(self):
            return None

        def _err(self, tool, msg):
            return {"error": msg}, {"type": "error", "tool": tool}

    out, action = build_google_ads_report(FakeAgent(), "seo_audit")
    assert "error" in out
    assert action["type"] == "error"
