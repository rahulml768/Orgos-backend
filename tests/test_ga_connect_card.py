"""GA/GSC not connected → Connect card, never a credentials questionnaire."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


def test_ceo_analytics_report_emits_connect_card_when_disconnected():
    from app.agents.ceo_agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"

    with patch("app.services.analytics_reports_service.AnalyticsReportsService") as Svc:
        Svc.return_value.ga4_report = MagicMock(
            return_value={"connected": False},
        )
        # asyncio.run path - ga4_report is async in real code; mock the whole call chain
        with patch("asyncio.run", return_value={"connected": False}):
            result, action = agent._analytics_report({"days": 90})

    assert action["type"] == "connect_tool_suggestion"
    assert action["provider"] == "google_analytics"
    instr = (result.get("instruction") or "").lower()
    assert "connect" in instr
    assert "property" not in instr or "point at the connect" in instr
    assert "service-account" in instr or "do not ask" in instr


def test_build_ga4_report_emits_connect_card_when_disconnected():
    from app.services.analytics_report_builder import build_ga4_report

    agent = MagicMock()
    agent.company_id = "co-1"
    agent.ROLE = "marketing_analyst"

    with patch("asyncio.run", return_value={"totals": {"connected": False}}):
        result, action = build_ga4_report(agent, days=90)

    assert action["type"] == "connect_tool_suggestion"
    assert action["provider"] == "google_analytics"
    assert "service-account" in (result.get("instruction") or "").lower() \
        or "do not ask" in (result.get("instruction") or "").lower() \
        or "never ask" in (result.get("instruction") or "").lower()


def test_alex_prompt_connect_card_is_universal_not_ga_only():
    from app.agents import ceo_agent as mod

    text = open(mod.__file__, encoding="utf-8").read()
    assert "EVERY required integration" in text or "every other required integration" in text.lower()
    assert "credentials form" in text.lower() or "credentials questionnaire" in text.lower()
    assert "Do NOT push the Connect button proactively" not in text
    # Writing still drafts without blocking on publish tools
    assert "WRITING IS NOT PUBLISHING" in text
