"""Ads → Lead → Revenue attribution - pure join, no network."""

from __future__ import annotations

from app.services.analytics.ads_funnel_attribution import (
    UNMATCHED_KEY,
    build_funnel_report,
    is_google_ads_touch,
    normalize_campaign_key,
    normalize_utm,
)


def test_normalize_campaign_key_collapses_noise():
    assert normalize_campaign_key("AI Agents - India") == normalize_campaign_key(
        "ai-agents-india")
    assert normalize_campaign_key("  Hello__World  ") == "hello-world"
    assert normalize_campaign_key("") == ""


def test_normalize_utm_accepts_both_key_shapes():
    a = normalize_utm({"source": "google", "medium": "cpc", "campaign": "Brand Search"})
    b = normalize_utm({
        "utm_source": "google", "utm_medium": "cpc", "utm_campaign": "Brand Search",
    })
    assert a.source == "google" and a.medium == "cpc"
    assert a.campaign_key == b.campaign_key == normalize_campaign_key("Brand Search")


def test_is_google_ads_touch_gclid_and_cpc():
    assert is_google_ads_touch(normalize_utm({"gclid": "abc123"}))
    assert is_google_ads_touch(normalize_utm({"source": "google", "medium": "cpc"}))
    assert not is_google_ads_touch(normalize_utm({"source": "linkedin", "medium": "social"}))
    assert not is_google_ads_touch(normalize_utm({}), source="form")


def test_funnel_joins_spend_to_lead_meeting_revenue():
    ads = [{
        "name": "Brand Search", "status": "ENABLED",
        "spend": 100.0, "clicks": 50, "conversions": 8,
    }]
    leads = [
        {
            "id": "l1", "status": "meeting",
            "source": "landing_page",
            "utm": {"source": "google", "medium": "cpc", "campaign": "brand-search"},
            "captured_at": "2026-08-20T12:00:00+00:00",
        },
        {
            "id": "l2", "status": "contacted",
            "utm": {"utm_source": "google", "utm_medium": "cpc",
                    "utm_campaign": "Brand Search"},
            "captured_at": "2026-08-21T12:00:00+00:00",
        },
        {
            "id": "l3", "status": "new",
            "utm": {"source": "linkedin", "medium": "social", "campaign": "other"},
            "captured_at": "2026-08-21T12:00:00+00:00",
        },
    ]
    meetings = [{"lead_id": "l1", "status": "booked"}]
    deals = [{"lead_id": "l1", "stage": "won", "value": 2500}]

    report = build_funnel_report(
        days=30, ads_campaigns=ads, leads=leads, meetings=meetings, deals=deals,
    )
    assert report.non_google_leads_excluded == 1
    assert report.google_leads_matched == 2
    assert len(report.rows) == 1
    row = report.rows[0]
    assert row.spend == 100.0
    assert row.leads == 2
    assert row.conversations == 2  # meeting + contacted
    assert row.meetings == 1
    assert row.deals_won == 1
    assert row.revenue == 2500.0
    assert row.cpl == 50.0
    assert row.revenue_roas == 25.0


def test_unmatched_google_touch_without_campaign_utm():
    ads = [{"name": "Search", "status": "ENABLED", "spend": 10, "clicks": 5,
            "conversions": 0}]
    leads = [{
        "id": "x", "status": "new",
        "utm": {"source": "google", "medium": "cpc"},  # no campaign
        "captured_at": "2026-08-20T12:00:00+00:00",
    }]
    report = build_funnel_report(
        days=30, ads_campaigns=ads, leads=leads, meetings=[], deals=[],
    )
    assert report.google_leads_unmatched == 1
    unmatched = next(r for r in report.rows if r.campaign_key == UNMATCHED_KEY)
    assert unmatched.leads == 1
    assert any("utm_campaign" in g for g in report.gaps)


def test_does_not_invent_revenue_on_unvalued_win():
    ads = [{"name": "X", "status": "ENABLED", "spend": 20, "clicks": 2, "conversions": 1}]
    leads = [{
        "id": "w", "status": "won",
        "utm": {"source": "google", "medium": "cpc", "campaign": "X"},
        "captured_at": "2026-08-20T12:00:00+00:00",
    }]
    report = build_funnel_report(
        days=30, ads_campaigns=ads, leads=leads, meetings=[], deals=[],
    )
    row = report.rows[0]
    assert row.deals_won == 1
    assert row.revenue == 0.0
    assert row.unvalued_wins == 1
    assert row.revenue_roas is None


def test_attribution_model_is_explicit():
    report = build_funnel_report(
        days=7, ads_campaigns=[], leads=[], meetings=[], deals=[],
    )
    assert "utm_campaign" in report.attribution_model
    assert "gclid" in report.attribution_model.lower()

