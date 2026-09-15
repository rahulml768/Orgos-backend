"""Budget / USD parsing used by ads launch + create."""

from app.utils.money import parse_usd, parse_inr
from app.services.analytics.google_ads_api_service import GoogleAdsApiService


def test_parse_usd_currency_strings():
    assert parse_usd("$500") == 500.0
    assert parse_usd("1.5k") == 1500.0
    assert parse_usd("500/month") == 500.0
    assert parse_usd("$ 1,200 per month") == 1200.0
    assert parse_usd(120) == 120.0
    assert parse_usd("") is None
    assert parse_usd(None) is None
    # Rupees must not silently become USD.
    assert parse_usd("₹500") is None
    assert parse_usd("500 INR") is None
    assert parse_usd("Rs 500") is None


def test_parse_inr_still_works_for_guardrails():
    assert parse_inr("₹75,000") == 75000.0
    assert parse_inr("Rs 15k") == 15000.0


def test_budget_micros_accepts_dollar_string():
    # The amount is daily; monthly conversion happens explicitly before this call.
    assert GoogleAdsApiService._budget_micros("$300") == 300_000_000
    assert GoogleAdsApiService._budget_micros("$30") == 30_000_000  # daily (< $100)
    assert GoogleAdsApiService._budget_micros(50) == 50_000_000
