"""Google click-id helpers + offline conversion skip paths."""

from __future__ import annotations

from app.services.analytics.ads_funnel_attribution import build_funnel_report
from app.services.analytics.gclid_capture import (
    extract_click_ids, merge_click_ids_into_utm, primary_gclid,
)
from app.services.analytics.google_ads_offline_conversions import (
    upload_won_deal_conversion,
)


def test_extract_and_merge_click_ids():
    utm = merge_click_ids_into_utm(
        {"source": "google", "campaign": "Brand"},
        {"gclid": "Cj0KCQjw_demo"},
    )
    assert utm["gclid"] == "Cj0KCQjw_demo"
    assert utm["source"] == "google"
    assert extract_click_ids({"gbraid": "gb1"}, {"gclid": "gc1"})["gclid"] == "gc1"
    assert primary_gclid(utm) == "Cj0KCQjw_demo"
    assert primary_gclid({"gbraid": "only_b"}) == "only_b"


def test_funnel_counts_gclid_leads():
    ads = [{"name": "Brand", "status": "ENABLED", "spend": 10, "clicks": 2,
            "conversions": 0}]
    leads = [{
        "id": "1", "status": "new", "gclid": "abc",
        "utm": {"source": "google", "medium": "cpc", "campaign": "Brand",
                "gclid": "abc"},
        "captured_at": "2026-08-20T12:00:00+00:00",
    }]
    report = build_funnel_report(
        days=30, ads_campaigns=ads, leads=leads, meetings=[], deals=[],
    )
    assert report.google_leads_with_gclid == 1
    assert "gclid" in report.attribution_model.lower()


def test_offline_upload_skips_without_gclid():
    out = upload_won_deal_conversion(
        "co",
        lead={"utm": {}, "email": "a@b.com"},
        deal={"id": "d1", "value": 100},
    )
    assert out.get("skipped") is True
    assert "gclid" in (out.get("reason") or "").lower()


def test_offline_upload_skips_without_action_id(monkeypatch):
    monkeypatch.delenv("GOOGLE_ADS_OFFLINE_CONVERSION_ACTION_ID", raising=False)
    out = upload_won_deal_conversion(
        "co",
        lead={"gclid": "Cj0KCQ", "utm": {"gclid": "Cj0KCQ"}},
        deal={"id": "d1", "value": 100},
    )
    assert out.get("skipped") is True
    assert "conversion_action" in (out.get("reason") or "").lower()
