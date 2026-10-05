"""Campaign Guardian circuit-breaker logic - pure (no DB/network) + one integration test."""
import uuid
import pytest
from app.services.campaign_guardian import evaluate_guardrails


# ── pure breach evaluation ──

def test_no_breach_when_healthy():
    g = {"max_daily_spend": 1000, "max_cpa": 80, "min_roas": 1.0, "max_spend_no_conv": 200}
    m = {"spend_today": 500, "conversions": 12, "cpa": 40, "roas": 2.5}
    v = evaluate_guardrails(g, m)
    assert v["breach"] is False and v["severity"] == "ok"


def test_breach_daily_spend():
    v = evaluate_guardrails({"max_daily_spend": 1000}, {"spend_today": 1500, "conversions": 3})
    assert v["breach"] is True
    assert any("daily spend" in r for r in v["reasons"])


def test_breach_high_cpa():
    v = evaluate_guardrails({"max_cpa": 50}, {"cpa": 120, "conversions": 2})
    assert v["breach"] and any("CPA" in r for r in v["reasons"])


def test_breach_low_roas():
    v = evaluate_guardrails({"min_roas": 1.5}, {"roas": 0.4})
    assert v["breach"] and any("ROAS" in r for r in v["reasons"])


def test_breach_spend_no_conversions():
    # the classic "bleeding cash at night" case
    v = evaluate_guardrails({"max_spend_no_conv": 200}, {"spend_today": 350, "conversions": 0})
    assert v["breach"] and any("0 conversions" in r for r in v["reasons"])


def test_critical_when_multiple_breaches():
    g = {"max_daily_spend": 1000, "max_cpa": 50}
    m = {"spend_today": 2000, "cpa": 200, "conversions": 1}
    v = evaluate_guardrails(g, m)
    assert v["breach"] and v["severity"] == "critical"


def test_missing_metrics_no_false_positive():
    # if a metric isn't reported, don't fabricate a breach for it
    v = evaluate_guardrails({"max_cpa": 50, "min_roas": 1.0}, {"spend_today": 100})
    assert v["breach"] is False


# ── integration: create -> guardrails -> pause (real DB, self-cleaning) ──

@pytest.mark.integration
def test_campaign_lifecycle(own_company_id):
    from app.repositories.campaign_repository import CampaignRepository
    company_id = own_company_id
    from app.db.client import supabase
    repo = CampaignRepository()
    tag = uuid.uuid4().hex[:8]
    c = repo.create(company_id, name=f"guardtest-{tag}", platform="meta_ads", budget=5000,
                    guardrails={"max_spend_no_conv": 200})
    try:
        assert c and c["status"] == "active"
        assert any(x["id"] == c["id"] for x in repo.get_active(company_id))
        repo.pause(c["id"], company_id, "test bleed")
        active_ids = [x["id"] for x in repo.get_active(company_id)]
        assert c["id"] not in active_ids   # paused → no longer active
    finally:
        supabase.table("campaigns").delete().eq("id", c["id"]).execute()
