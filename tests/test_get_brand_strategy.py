"""Alex presents on-file brand strategy via get_brand_strategy - no keyword gates."""

from __future__ import annotations

import inspect
from unittest.mock import MagicMock, patch

from app.agents import intent_router as ir


def test_get_brand_strategy_returns_on_file_profile():
    from app.agents.ceo.agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"
    agent._memory = MagicMock()
    profile = {
        "company_category": "Growth Acceleration Platform for SMBs",
        "company_positioning": "Turn analytics into growth actions",
        "core_worldview": "SMBs drown in dashboards",
        "messaging_hierarchy": {
            "primary_message": "Growth without the guesswork",
            "secondary_messages": ["Clear next steps"],
        },
        "target_audience": "SMB founders",
        "elevator_pitch": "We help SMBs act on their data.",
        "proof_strategy": {
            "allowed_social_proof": ["case studies"],
            "not_allowed": ["fake logos"],
        },
        "objections": ["Too expensive"],
        "competitor_matrix": [{"name": "Rival"}],
        "taglines": ["Act on data"],
    }
    agent._memory.get_by_type.return_value = [
        {"content": "Brand profile\n" + __import__("json").dumps(profile)},
    ]

    with patch("app.services.company.onboarding_service.OnboardingService._ensure_brand_strategy") as ens:
        result, action = agent._get_brand_strategy({})

    ens.assert_not_called()
    assert result["success"] is True
    assert result["strategy"]["company_category"] == "Growth Acceleration Platform for SMBs"
    assert action["type"] == "brand_strategy"
    assert action["exists"] is True


def test_get_brand_strategy_generates_when_missing():
    from app.agents.ceo.agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"
    agent._memory = MagicMock()
    generated = {
        "company_category": "B2B SaaS",
        "company_positioning": "X for Y",
    }
    agent._memory.get_by_type.side_effect = [
        [],
        [{"content": __import__("json").dumps(generated)}],
    ]

    with patch(
        "app.services.company.onboarding_service.OnboardingService._ensure_brand_strategy",
        return_value={"ok": True, "skipped": False},
    ) as ens:
        result, action = agent._get_brand_strategy({})

    ens.assert_called_once_with("co-1", force=False)
    assert result["success"] is True
    assert result["generated_now"] is True
    assert result["strategy"]["company_category"] == "B2B SaaS"
    assert action["exists"] is True


def test_no_static_brand_strategy_phrase_gate():
    """Regression: do not grow a regex of phrasings - teach the router LLM instead."""
    assert not hasattr(ir, "_asks_for_brand_strategy")
    assert not hasattr(ir, "_BRAND_STRATEGY_ASK")
    src = inspect.getsource(ir.IntentRouter._route_llm)
    assert "get_brand_strategy" in src
    assert "Asking to SEE strategy is not asking to ADD a Brand Strategist" in src
