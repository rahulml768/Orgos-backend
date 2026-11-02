"""Google Ads Search create: approval → API mutate, honest failures."""

from __future__ import annotations

import asyncio
import pytest

from app.services.workflow.approval_service import ApprovalService
from app.services.analytics.google_ads_api_service import GoogleAdsApiService


def test_budget_micros_uses_explicit_period():
    assert GoogleAdsApiService._budget_micros(3000) == 3_000_000_000
    assert GoogleAdsApiService._budget_micros(30) == 30_000_000
    with pytest.raises(ValueError):
        GoogleAdsApiService._budget_micros("bad")
    assert GoogleAdsApiService._budget_micros("$300") == 300_000_000
    assert GoogleAdsApiService._budget_micros(GoogleAdsApiService.daily_amount(3040, "monthly")) == 100_000_000


@pytest.fixture
def valid_preflight(monkeypatch):
    async def check(self, company_id, **kwargs):
        assert kwargs["budget_currency"] == "INR"
        return {"ready": True, "errors": [], "warnings": []}
    monkeypatch.setattr(GoogleAdsApiService, "preflight", check)


def test_execute_google_ads_missing_landing_url(monkeypatch):
    monkeypatch.setattr(
        "app.repositories.company_repository.CompanyRepository.find_one",
        lambda self, **kw: {},
    )
    out = ApprovalService()._execute_google_ads_create({
        "company_id": "co-1",
        "objective": "Demo bookings",
        "budget": 15000,
        "budget_period": "daily", "budget_currency": "INR",
    })
    assert out["status"] == "not_launched"
    assert out["error"] == "missing_landing_url"
    assert "landing" in out["message"].lower() or "website" in out["message"].lower()


def test_execute_google_ads_uses_company_website(monkeypatch, valid_preflight):
    monkeypatch.setattr(
        "app.repositories.company_repository.CompanyRepository.find_one",
        lambda self, **kw: {"website": "agentra.live"},
    )

    async def _fake_create(self, company_id, **kwargs):
        assert kwargs["final_url"] == "https://agentra.live"
        assert kwargs["status"] == "PAUSED"
        return {
            "success": True,
            "campaign_id": "111",
            "campaign_name": kwargs["name"],
            "customer_id": "999",
            "status": "PAUSED",
            "message": "ok",
        }

    monkeypatch.setattr(GoogleAdsApiService, "create_search_campaign", _fake_create)
    monkeypatch.setattr(
        "app.repositories.campaign_repository.CampaignRepository.create",
        lambda *a, **k: {"id": "c1"},
    )
    monkeypatch.setattr(
        "app.repositories.campaign_repository.CampaignRepository.find_by_name",
        lambda *a, **k: None,
    )

    out = ApprovalService()._execute_google_ads_create({
        "company_id": "co-1",
        "objective": "Demo bookings",
        "budget": 9000,
        "budget_period": "daily", "budget_currency": "INR",
        "keywords": ["ai employees"],
        "headlines": ["Hire AI staff", "Ship real work", "Try Agentra"],
        "descriptions": ["AI teammates that finish work.", "Approve and publish."],
    })
    assert out["status"] == "created"
    assert out["campaign_id"] == "111"
    assert out["ads_status"] == "PAUSED"


def test_execute_google_ads_api_error(monkeypatch, valid_preflight):
    async def _fail(self, company_id, **kwargs):
        return {"success": False, "error": "CUSTOMER_NOT_ENABLED"}

    monkeypatch.setattr(GoogleAdsApiService, "create_search_campaign", _fail)
    out = ApprovalService()._execute_google_ads_create({
        "company_id": "co-1",
        "objective": "Leads",
        "budget": 5000,
        "budget_period": "daily", "budget_currency": "INR",
        "landing_url": "https://example.com",
    })
    assert out["status"] == "not_launched"
    assert "CUSTOMER_NOT_ENABLED" in (out.get("error") or "")


def test_execute_ads_campaign_routes_google(monkeypatch):
    called = {}

    def _create(self, payload):
        called["payload"] = payload
        return {"status": "created", "platform": "google_ads"}

    monkeypatch.setattr(ApprovalService, "_execute_google_ads_create", _create)
    monkeypatch.setattr(
        "app.utils.provider_utils.is_provider_connected",
        lambda *a, **k: True,
    )

    class _G:
        def check_paid_spend(self, *a, **k):
            return {"allowed": True, "amount_inr": 1000}

        def log_paid_spend_approved(self, *a, **k):
            return None

    monkeypatch.setattr(
        "app.services.company.guardrail_service.GuardrailService",
        lambda: _G(),
    )

    out = ApprovalService()._execute_ads_campaign({
        "company_id": "co-1",
        "platform": "google_ads",
        "objective": "X",
        "budget": 1000,
        "landing_url": "https://x.com",
    })
    assert out["status"] == "created"
    assert called["payload"]["platform"] == "google_ads"


def test_create_search_campaign_builds_mutate(monkeypatch):
    svc = GoogleAdsApiService()

    async def _cid(self, company_id):
        return "1234567890"

    captured = {}
    calls = []

    async def _call(self, company_id, method, path, body=None, login_customer_id=None):
        calls.append(path)
        # The create is followed by a read-back that verifies the campaign against Google,
        # so the LAST call is no longer the mutate. Keep the mutate's own body.
        if path.endswith("googleAds:mutate"):
            captured["path"] = path
            captured["body"] = body
            captured["login"] = login_customer_id
        return 200, {
            "mutateOperationResponses": [
                {"campaignBudgetResult": {"resourceName": "customers/1234567890/campaignBudgets/1"}},
                {"campaignResult": {"resourceName": "customers/1234567890/campaigns/42"}},
                {"adGroupResult": {"resourceName": "customers/1234567890/adGroups/7"}},
            ]
        }

    monkeypatch.setattr(GoogleAdsApiService, "customer_id", _cid)
    monkeypatch.setattr(GoogleAdsApiService, "_call", _call)

    res = asyncio.run(svc.create_search_campaign(
        "co-1",
        name="Demo Search",
        daily_budget=3000,
        final_url="https://example.com/demo",
        objective="Book demos",
        keywords=["ai workforce", "hire ai team"],
        headlines=["Hire AI staff", "Ship real work", "Try free"],
        descriptions=["AI teammates finish work.", "Approve then publish."],
        status="PAUSED",
    ))
    assert res["success"] is True
    assert res["campaign_id"] == "42"
    assert captured["path"].endswith("googleAds:mutate")
    # and the campaign was actually read back afterwards, not merely reported
    assert any(p.endswith("googleAds:searchStream") for p in calls)
    assert "verified" in res
    ops = captured["body"]["mutateOperations"]
    kinds = [next(iter(o)) for o in ops]
    assert "campaignBudgetOperation" in kinds
    assert "campaignOperation" in kinds
    assert "adGroupOperation" in kinds
    assert "adGroupCriterionOperation" in kinds
    assert "adGroupAdOperation" in kinds
    camp = next(o["campaignOperation"]["create"] for o in ops if "campaignOperation" in o)
    assert camp["status"] == "PAUSED"
    assert camp["advertisingChannelType"] == "SEARCH"
    assert camp["containsEuPoliticalAdvertising"] == "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"


def test_execute_google_ads_honors_edited_landing(monkeypatch, valid_preflight):
    async def _fake_create(self, company_id, **kwargs):
        assert kwargs["final_url"] == "https://edited.example/landing"
        assert kwargs["keywords"] == ["edited kw"]
        return {
            "success": True,
            "campaign_id": "55",
            "campaign_name": "Edited",
            "customer_id": "1",
            "status": "PAUSED",
            "message": "ok",
        }

    monkeypatch.setattr(GoogleAdsApiService, "create_search_campaign", _fake_create)
    monkeypatch.setattr(
        "app.repositories.campaign_repository.CampaignRepository.find_by_name",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "app.repositories.campaign_repository.CampaignRepository.create",
        lambda *a, **k: {"id": "c1"},
    )

    # Simulate review_approval merge: edited fields already on payload.
    out = ApprovalService()._execute_google_ads_create({
        "company_id": "co-1",
        "objective": "Leads",
        "budget": 5000,
        "budget_period": "daily", "budget_currency": "INR",
        "landing_url": "https://edited.example/landing",
        "keywords": ["edited kw"],
        "headlines": ["A", "B", "C"],
        "descriptions": ["D1", "D2"],
    })
    assert out["status"] == "created"
    assert out["campaign_id"] == "55"


def test_create_search_campaign_rejects_bad_url():
    res = asyncio.run(GoogleAdsApiService().create_search_campaign(
        "co-1",
        name="X",
        daily_budget=10,
        final_url="not-a-url",
    ))
    assert res["success"] is False
    assert "final_url" in res["error"]
