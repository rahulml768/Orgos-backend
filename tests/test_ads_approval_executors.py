"""Every Google Ads approval Logan queues must DO something when the founder approves it.

Found in a review of the Google Ads Manager: enabling a campaign and adding keywords were
queued as `ads_campaign_enable` / `ads_keywords_added`, which had no executor - approving
returned "no_executor" and the campaign stayed paused. A single bid queued from chat
carried no `changes`, so approving it applied nothing.
"""
import pytest

from app.services.workflow.approval_service import ApprovalService


class FakeAds:
    calls: list = []

    def __init__(self):
        pass

    async def enable_campaign(self, company_id, campaign_name):
        FakeAds.calls.append(("enable", campaign_name))
        if campaign_name == "Brand":
            return {"success": False, "ambiguous": True, "error": "2 paused campaigns match",
                    "matches": [{"name": "Brand IN"}, {"name": "Brand US"}]}
        return {"success": True, "campaign": campaign_name, "daily_budget": 500.0,
                "verified": {"ok": True}}

    async def add_keywords(self, company_id, campaign_name, keywords, match_type="PHRASE"):
        FakeAds.calls.append(("add", campaign_name, tuple(keywords), match_type))
        return {"success": True, "campaign": campaign_name, "added": len(keywords),
                "keywords": keywords, "match_type": match_type.upper()}

    async def set_keyword_bid(self, company_id, campaign_name, keyword, bid):
        FakeAds.calls.append(("bid", campaign_name, keyword, bid))
        return {"success": True, "keyword": keyword, "was": 1.0, "bid": bid}


@pytest.fixture
def svc(monkeypatch):
    FakeAds.calls = []
    monkeypatch.setattr(
        "app.services.analytics.google_ads_api_service.GoogleAdsApiService", FakeAds)
    return ApprovalService.__new__(ApprovalService)


def _run(svc, type_, payload):
    return svc._execute_approved({"type": type_, "company_id": "co-a", "payload": payload})


def test_approving_an_enable_turns_the_campaign_on(svc):
    out = _run(svc, "ads_campaign_enable", {"campaign_name": "AI Agents Plus Real People"})
    assert out["status"] == "campaign_enabled" and out["daily_budget"] == 500.0
    assert FakeAds.calls == [("enable", "AI Agents Plus Real People")]


def test_an_ambiguous_enable_changes_nothing_and_names_the_matches(svc):
    out = _run(svc, "ads_campaign_enable", {"campaign_name": "Brand"})
    assert out["status"] == "failed" and len(out["matches"]) == 2


def test_approving_keywords_adds_them(svc):
    out = _run(svc, "ads_keywords_added", {"campaign_name": "Search IN",
                                           "keywords": ["ai sdr", " ai employee "],
                                           "match_type": "exact"})
    assert out["status"] == "keywords_added"
    assert FakeAds.calls == [("add", "Search IN", ("ai sdr", "ai employee"), "exact")]


def test_a_single_bid_queued_from_chat_is_applied(svc):
    # Pending cards written before the fix carry only keyword/bid.
    out = _run(svc, "ads_bid_change", {"campaign_name": "Search IN",
                                       "keyword": "ai sdr", "bid": 2.1})
    assert out["status"] == "bids_updated"
    assert FakeAds.calls == [("bid", "Search IN", "ai sdr", 2.1)]


def test_nothing_logan_queues_is_left_without_an_executor(svc, monkeypatch):
    for type_ in ("ads_campaign_enable", "ads_keywords_added", "ads_bid_change",
                  "ads_budget_change", "ads_campaign_pause"):
        assert _run(svc, type_, {})["status"] != "no_executor", type_


def test_chat_bid_card_carries_the_change(monkeypatch):
    from app.agents.marketing.google_ads_manager import GoogleAdsManager

    queued = {}

    class FakeApprovals:
        def request_approval(self, **kw):
            queued.update(kw)
            return {"id": "ap1"}

    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService",
                        FakeApprovals)
    agent = GoogleAdsManager.__new__(GoogleAdsManager)
    agent.company_id, agent.node = "co-a", {"role": "google_ads_manager"}
    agent._require_connected = lambda: None
    out, _ = agent._account_change("set_keyword_bid",
                                   {"campaign": "Search IN", "keyword": "ai sdr", "bid": 2.1})
    assert out["queued_for_approval"]
    assert queued["type"] == "ads_bid_change"
    assert queued["payload"]["changes"] == [{"keyword": "ai sdr", "new_bid": 2.1}]
    assert ApprovalService._approval_detail("ads_bid_change", queued["payload"]).startswith(
        "1 keyword bid change")


def test_the_approval_paths_named_to_the_model_exist():
    from app.agents.marketing.google_ads_manager import GoogleAdsManager

    agent = GoogleAdsManager.__new__(GoogleAdsManager)
    names = {(t.get("function") or {}).get("name") for t in GoogleAdsManager._extra_tools(agent)}
    for tool in ("launch_ads_campaign", "enable_campaign", "set_campaign_budget",
                 "request_bid_changes", "manage_keywords"):
        assert tool in GoogleAdsManager._OWN_APPROVAL_PATHS and tool in names
    assert "launch_pmax_campaign" not in GoogleAdsManager._OWN_APPROVAL_PATHS


def test_ppc_budget_card_speaks_the_account_currency():
    from app.services.analytics.google_ads_automation import GoogleAdsAutomation

    made = {}

    class FakeApprovals:
        def request_approval(self, **kw):
            made.update(kw)
            return {"id": "ap2"}

    auto = GoogleAdsAutomation.__new__(GoogleAdsAutomation)
    auto._approvals, auto._cur = FakeApprovals(), "INR"
    auto._mark_dedupe = lambda *a, **k: None
    auto._trail = lambda *a, **k: None
    auto._do_tier2("co-a", {"action": "set_campaign_budget", "campaign": "PMax",
                            "was_budget": 101.35, "daily_budget": 121.62,
                            "reason": "capped"}, False)
    assert "$" not in made["title"] and "₹" in made["title"]
    assert made["payload"]["currency"] == "INR"
