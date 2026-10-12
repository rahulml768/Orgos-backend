"""Onboarding kickoff must set brand strategy after crawl (not leave demand gen blind)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.services.company.onboarding_service import OnboardingService


def test_kickoff_calls_brand_strategy_after_crawl():
    calls = {"brand": 0}

    class FakeCeo:
        def __init__(self, company_id):
            self.company_id = company_id

        def _analyze_website(self, args):
            return {"success": True}, {"type": "website_analyzed"}

        def _analyze_competitor(self, args):
            return {"success": True}, {"type": "competitor"}

    def fake_ensure(cid, competitors=None):
        calls["brand"] += 1
        assert cid == "co-1"
        return {"ok": True}

    with patch("app.agents.ceo.agent.CeoAgent", FakeCeo), \
         patch.object(OnboardingService, "_research_gaps",
                      return_value={"knowledge": True, "competitors": ["Acme"]}), \
         patch("app.services.memory.company_knowledge_service.refresh",
               return_value={"ok": True}), \
         patch.object(OnboardingService, "_ensure_brand_visuals", return_value={"ok": True}), \
         patch("app.services.company.product_understanding_service.derive"), \
         patch("app.repositories.department_repository.DepartmentRepository.get_by_company",
               return_value=[]), \
         patch.object(OnboardingService, "_send_welcome_with_retry"), \
         patch.object(OnboardingService, "_ensure_brand_strategy", side_effect=fake_ensure):
        # Run the worker synchronously by patching Thread
        with patch("threading.Thread") as T:
            def run_inline(target=None, daemon=None):
                m = MagicMock()
                m.start = lambda: target()
                return m
            T.side_effect = run_inline
            OnboardingService._kickoff_profile_research(
                "co-1", website="https://nucleoanalytics.com", competitors=["Acme"])

    assert calls["brand"] == 1


def test_ensure_brand_strategy_skips_when_profile_exists():
    fake = MagicMock()
    fake._recall_brand_profile.return_value = {
        "company_category": "Digital marketing agency",
        "company_positioning": "Results-driven growth partner",
    }

    with patch("app.agents.marketing.brand_strategist.BrandStrategist",
               return_value=fake):
        out = OnboardingService._ensure_brand_strategy("co-1", competitors=[])

    assert out["skipped"] is True
    fake._set_brand_strategy.assert_not_called()


def test_ensure_brand_strategy_runs_when_missing():
    fake = MagicMock()
    fake._recall_brand_profile.side_effect = [
        None,
        {"company_category": "Digital marketing agency"},
    ]
    fake._set_brand_strategy.return_value = (
        {"success": True, "company_category": "Digital marketing agency"},
        {"type": "set_brand_strategy", "category": "Digital marketing agency"},
    )

    with patch("app.agents.marketing.brand_strategist.BrandStrategist",
               return_value=fake):
        out = OnboardingService._ensure_brand_strategy(
            "co-1", competitors=["Rival Co"])

    assert out["ok"] is True
    fake._set_brand_strategy.assert_called_once()
    args = fake._set_brand_strategy.call_args[0][0]
    assert args["competitors"] == ["Rival Co"]
    assert "onboarding" in args["notes"].lower()
