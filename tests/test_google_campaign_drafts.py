"""Campaign draft contracts, with Google and persistence replaced by local fakes."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.marketing.google_ads_manager import GoogleAdsManager
from app.services.ads_launch import launch_ads_campaign
from app.services.analytics.google_ads_api_service import GoogleAdsApiService
from app.services.workflow.approval_service import ApprovalService
from app.utils.money import parse_money


GROUPS = [
    {"name": "Hair care", "keywords": [{"text": "hair care", "match_type": "EXACT"}],
     "headlines": ["Healthy Hair", "Shop Hair Care", "Explore Our Range"],
     "descriptions": ["Explore products for your hair.", "Find your hair care routine."],
     "final_url": "https://example.com/hair"},
    {"name": "Skin care", "keywords": [{"text": "skin care", "match_type": "PHRASE"}],
     "headlines": ["Shop Skin Care", "Discover Our Products", "Care For Your Skin"],
     "descriptions": ["Explore our skin care products.", "Find your daily skin routine."],
     "final_url": "https://example.com/skin"},
]
FORM = {"fields": ["FULL_NAME", "EMAIL"], "privacy_policy_url": "https://example.com/privacy",
        "headline": "Find Your Routine", "description": "Ask about our care products.",
        "business_name": "Example Care"}


@pytest.mark.parametrize("value,amount,currency", [
    ("₹2,000/day", 2000, "INR"), ("INR 1.5k per month", 1500, "INR"),
    ("$30", 30, "USD"), ("CAD $25", 25, "CAD"), ("SGD 40", 40, "SGD"),
    ("Rs. 2 lakh monthly", 200000, "INR"), (0.5, 0.5, None),
])
def test_currency_parser(value, amount, currency):
    assert parse_money(value) == (amount, currency)


@pytest.mark.parametrize("value", ["500-1000", "500 or 1000", "500 weekly", "USD INR 100",
                                   "₹100 dollars", "₹$100", float("inf"), float("nan"), True])
def test_ambiguous_money_is_not_extracted(value):
    assert parse_money(value)[0] is None


@pytest.fixture
def queue(monkeypatch):
    captured = {}
    async def currency(self, company_id):
        return "INR"
    async def preflight(self, company_id, **kw):
        captured["checked"] = kw
        return {"ready": True, "errors": [], "warnings": []}
    def approve(self, **kw):
        captured.update(kw)
        return {"id": "draft-1", "title": kw["title"]}
    monkeypatch.setattr(GoogleAdsApiService, "account_currency", currency)
    monkeypatch.setattr(GoogleAdsApiService, "preflight", preflight)
    monkeypatch.setattr(ApprovalService, "request_approval", approve)
    return captured


def draft(**extra):
    return {"platform": "google_ads", "objective": "Get leads", "budget": "₹2000 daily",
            "landing_url": "https://example.com", "ad_groups": GROUPS,
            "sitelinks": [{"text": "Hair products", "final_url": "https://example.com/hair"}],
            "callouts": ["Made for daily care"], "lead_form": FORM, **extra}


def test_queue_preserves_grouped_draft_and_daily_rupees(queue):
    out, _ = launch_ads_campaign(company_id="co", args=draft())
    assert out["success"]
    p = queue["payload"]
    assert (p["budget"], p["budget_currency"], p["budget_period"]) == (2000, "INR", "daily")
    for field in ("ad_groups", "sitelinks", "callouts", "lead_form"):
        assert p[field] == draft()[field] == queue["checked"][field]
    assert queue["checked"]["daily_budget"] == 2000


def test_monthly_budget_is_converted_once(queue):
    out, _ = launch_ads_campaign(company_id="co", args=draft(budget="INR 3040 monthly"))
    assert out["success"]
    assert queue["payload"]["budget"] == 3040
    assert queue["checked"]["daily_budget"] == 100


@pytest.mark.parametrize("overrides", [{"budget": "$2000 daily"}, {"budget": "2000"},
                                       {"budget": "-100 daily"}, {"budget": "0 daily"},
                                       {"budget_period": "monthly"}, {"budget_currency": "USD"}])
def test_bad_or_ambiguous_budget_never_queues(queue, overrides):
    out, _ = launch_ads_campaign(company_id="co", args=draft(**overrides))
    assert not out.get("success")
    assert "payload" not in queue


def test_preflight_exception_never_queues(queue, monkeypatch):
    async def unavailable(*args, **kw):
        raise RuntimeError("unavailable")
    monkeypatch.setattr(GoogleAdsApiService, "preflight", unavailable)
    out, _ = launch_ads_campaign(company_id="co", args=draft())
    assert out["blocked_by_preflight"]
    assert "payload" not in queue


def test_missing_currency_never_queues(queue, monkeypatch):
    monkeypatch.setattr(GoogleAdsApiService, "account_currency", AsyncMock(return_value=""))
    out, _ = launch_ads_campaign(company_id="co", args=draft())
    assert "currency" in out["error"]
    assert "payload" not in queue


def test_logan_exposes_the_same_draft_fields_to_launch_and_check():
    agent = object.__new__(GoogleAdsManager)
    schemas = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in agent._extra_tools()}
    for field in ("ad_groups", "sitelinks", "callouts", "lead_form", "site_images", "budget_currency"):
        assert schemas["launch_ads_campaign"][field] == schemas["preflight_campaign"][field]
    assert "budget_period" in schemas["launch_ads_campaign"]
    assert "read_website" in agent._capability_families()["BUILD"][1]


def test_logan_uses_company_website_and_proposes_images(monkeypatch):
    agent = object.__new__(GoogleAdsManager)
    agent.company_id = "co"
    agent._agents = SimpleNamespace(get_company=lambda _: {"website": "https://example.com"})
    from app.services.analytics import site_reader
    seen = []
    monkeypatch.setattr(site_reader, "read_site", lambda url: seen.append(url) or {"success": True})
    monkeypatch.setattr(site_reader, "propose_images", lambda site: {"square": {"url": "https://example.com/image.jpg"}, "logo": None})
    out, _ = agent._execute_extra_inner("read_website", {"include_images": True})
    assert seen == ["https://example.com"]
    assert list(out["proposed_images"]) == ["square"]


def test_grouped_mutation_links_each_ad_to_its_own_keywords_and_url(monkeypatch):
    bodies = []
    monkeypatch.setattr(GoogleAdsApiService, "customer_id", AsyncMock(return_value="123"))
    monkeypatch.setattr(GoogleAdsApiService, "resolve_language", AsyncMock(return_value="1000"))
    async def call(self, company_id, method, path, body=None, **kw):
        bodies.append((path, body))
        return 200, {}
    monkeypatch.setattr(GoogleAdsApiService, "_call", call)
    out = asyncio.run(GoogleAdsApiService().create_search_campaign("co", name="Care", daily_budget=2000,
        final_url="https://example.com", ad_groups=GROUPS, callouts=["Daily care"],
        sitelinks=[{"text": "Our story", "final_url": "https://example.com/about"}], validate_only=True))
    assert out["validated"] and out["ad_groups"] == 2
    assert len(bodies) == 1 and bodies[0][1]["validateOnly"] is True
    ops = bodies[0][1]["mutateOperations"]
    groups = [op["adGroupOperation"]["create"] for op in ops if "adGroupOperation" in op]
    ads = [op["adGroupAdOperation"]["create"] for op in ops if "adGroupAdOperation" in op]
    keywords = [op["adGroupCriterionOperation"]["create"] for op in ops if "adGroupCriterionOperation" in op]
    for i, expected in enumerate(GROUPS):
        assert groups[i]["resourceName"] == ads[i]["adGroup"] == keywords[i]["adGroup"]
        assert ads[i]["ad"]["finalUrls"] == [expected["final_url"]]
        assert keywords[i]["keyword"]["matchType"] == expected["keywords"][0]["match_type"]
    assert {op["campaignAssetOperation"]["create"]["fieldType"] for op in ops if "campaignAssetOperation" in op} == {"SITELINK", "CALLOUT"}


def test_long_group_copy_is_rejected_without_truncating():
    groups = [{**GROUPS[0], "headlines": ["x" * 31, "Good headline", "Another headline"]}]
    specs, error = GoogleAdsApiService._ad_group_specs(groups, None, None, None, "https://example.com", "Care")
    assert not specs and "30 characters" in error


def test_lead_form_rejects_unsupported_questions(monkeypatch):
    form, error = GoogleAdsApiService()._lead_form_asset("co", {**FORM, "fields": ["EMAIL", "MADE_UP"]}, "https://example.com", "Care", "Campaign")
    assert form is None and "MADE_UP" in error


def test_lead_form_has_delivery_and_privacy_policy(monkeypatch):
    monkeypatch.setattr("app.core.config.PUBLIC_BACKEND_URL", "https://api.example.com")
    form, error = GoogleAdsApiService()._lead_form_asset("co", FORM, "https://example.com", "Care", "Hair Care")
    assert error is None
    body = form["leadFormAsset"]
    assert body["privacyPolicyUrl"] == FORM["privacy_policy_url"]
    assert [f["inputType"] for f in body["fields"]] == FORM["fields"]
    assert body["deliveryMethods"][0]["webhook"]["advertiserWebhookUrl"].endswith("/co?campaign=Hair%20Care")


def test_edited_campaign_is_revalidated_before_creation(monkeypatch):
    seen = []
    async def check(self, company_id, **kw):
        seen.append(kw)
        return {"ready": False, "errors": ["Edited privacy URL is unavailable"]}
    monkeypatch.setattr(GoogleAdsApiService, "preflight", check)
    create = AsyncMock(side_effect=AssertionError("must not mutate"))
    monkeypatch.setattr(GoogleAdsApiService, "create_search_campaign", create)
    out = ApprovalService()._execute_google_ads_create({**draft(), "company_id": "co",
        "budget": 3040, "budget_period": "monthly", "budget_currency": "INR"})
    assert out["status"] == "not_launched" and "privacy" in out["error"]
    assert seen[0]["daily_budget"] == 100 and seen[0]["ad_groups"] == GROUPS
    create.assert_not_called()


def test_site_image_selection_overrides_account_library(monkeypatch):
    from app.services.analytics import site_reader
    monkeypatch.setattr(site_reader, "image_for_slot", lambda url, slot: (b"image", 600, 314))
    async def call(*args, **kw):
        return 200, {"results": [{"resourceName": "customers/123/assets/new"}]}
    monkeypatch.setattr(GoogleAdsApiService, "_call", call)
    out, error = asyncio.run(GoogleAdsApiService()._site_images("co", "123",
        {"landscape": {"url": "https://example.com/image.jpg"}},
        {"landscape": [{"rn": "customers/123/assets/old"}]}, ("landscape",), "Care"))
    assert error is None and out["landscape"][0]["rn"].endswith("/new")


def test_search_images_are_validated_without_uploading(monkeypatch):
    from app.services.analytics import site_reader
    monkeypatch.setattr(site_reader, "image_for_slot", lambda url, slot: (b"image", 600, 314))
    monkeypatch.setattr(GoogleAdsApiService, "customer_id", AsyncMock(return_value="123"))
    monkeypatch.setattr(GoogleAdsApiService, "resolve_language", AsyncMock(return_value="1000"))
    calls = []
    async def call(self, company_id, method, path, body=None, **kw):
        calls.append((path, body))
        return 200, {}
    monkeypatch.setattr(GoogleAdsApiService, "_call", call)
    out = asyncio.run(GoogleAdsApiService().create_search_campaign("co", name="Care", daily_budget=2000,
        final_url="https://example.com", ad_groups=GROUPS,
        site_images={"square": {"url": "https://example.com/care.jpg"}}, validate_only=True))
    assert out["validated"] and len(calls) == 1
    assert calls[0][1]["validateOnly"] is True
    links = [o["campaignAssetOperation"]["create"] for o in calls[0][1]["mutateOperations"] if "campaignAssetOperation" in o]
    assert links[0]["fieldType"] == "AD_IMAGE"


def test_live_account_currency_mismatch_blocks_preflight(monkeypatch):
    monkeypatch.setattr(GoogleAdsApiService, "customer_id", AsyncMock(return_value="123"))
    monkeypatch.setattr(GoogleAdsApiService, "_call", AsyncMock(return_value=(200, {
        "results": [{"customer": {"currencyCode": "INR", "status": "ENABLED"}}]})))
    monkeypatch.setattr(GoogleAdsApiService, "list_conversion_actions", AsyncMock(return_value={"success": True, "enabled": 1, "primary": []}))
    monkeypatch.setattr(GoogleAdsApiService, "_landing_check", staticmethod(lambda url: (None, None)))
    create = AsyncMock(side_effect=AssertionError("Currency mismatch must stop validation"))
    monkeypatch.setattr(GoogleAdsApiService, "create_search_campaign", create)
    out = asyncio.run(GoogleAdsApiService().preflight("co", name="Care", daily_budget=2000,
        final_url="https://example.com", ad_groups=GROUPS, budget_currency="USD"))
    assert not out["ready"] and any("account bills in INR" in e for e in out["errors"])
    create.assert_not_called()


def test_page_reader_includes_product_claims_but_not_scripts():
    from app.services.analytics.site_reader import _Page
    page = _Page("https://example.com")
    page.feed('<h1>Hair care</h1><p>Made for <b>daily</b> use.</p><script>invent claims</script><a href="/privacy">Privacy</a>')
    assert page.text_blocks == ["Made for daily use."]
    assert page.links == [{"text": "Privacy", "url": "https://example.com/privacy"}]


def test_bid_draft_uses_account_currency_and_rejects_dollars(queue, monkeypatch):
    from app.services.ads_bid_change import request_bid_changes
    monkeypatch.setattr(GoogleAdsApiService, "keyword_performance", AsyncMock(return_value={
        "success": True, "keywords": [{"keyword": "hair care", "bid": 10, "cost": 100,
                                      "conversions": 2, "match_type": "EXACT"}]}))
    out, _ = request_bid_changes(company_id="co", args={"campaign_name": "Care", "changes": [
        {"keyword": "hair care", "new_bid": "₹12"},
        {"keyword": "hair care", "new_bid": "$12"},
    ]})
    assert out["success"] and out["currency"] == "INR"
    assert queue["payload"]["currency"] == "INR"
    assert len(queue["payload"]["changes"]) == 1
    assert queue["payload"]["changes"][0]["new_bid"] == 12
    assert "USD" in out["rejected"][0]["reason"]


def test_site_reader_blocks_redirect_to_private_address(monkeypatch):
    import httpx
    from app.services.analytics import site_reader
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(site_reader, "get_client", lambda: client)
    monkeypatch.setattr(site_reader, "_public_http", lambda url: "example.com" in url)
    out = site_reader.read_site("https://example.com")
    assert not out["success"] and seen == ["https://example.com"]


def test_lead_webhook_auth_test_and_capture(monkeypatch):
    from app.api.v1 import google_lead_form_controller as controller
    monkeypatch.setattr(GoogleAdsApiService, "lead_form_secret", staticmethod(lambda _: "test-secret"))
    monkeypatch.setattr(controller._companies, "find_one", lambda **kw: {"id": "co"})
    captures = []
    monkeypatch.setattr(controller._leads, "capture", lambda co, data: captures.append(data) or {"id": "lead"})
    async def push(*args, **kw):
        return None
    monkeypatch.setattr("app.services.outreach.lead_sync_service.LeadSyncService.push", push)
    invalid = asyncio.run(controller.receive("co", "Care", {"google_key": "wrong"}))
    assert invalid.status_code == 401 and captures == []
    test = asyncio.run(controller.receive("co", "Care", {"google_key": "test-secret", "is_test": True}))
    assert test.status_code == 200 and captures == []
    body = {"google_key": "test-secret", "lead_id": "lead-123", "gcl_id": "click-456",
            "user_column_data": [{"column_id": "EMAIL", "string_value": "buyer@example.com"}]}
    response = asyncio.run(controller.receive("co", "Care", body))
    assert response.status_code == 200
    assert captures[0]["gclid"] == "click-456"
    assert captures[0]["social_ref"] == "google_lead_form:lead-123"
    assert captures[0]["utm"]["campaign"] == "Care"
