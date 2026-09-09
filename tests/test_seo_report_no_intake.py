"""SEO report for our site → immediate Reese audit, never intake / window stall."""

from __future__ import annotations

import app.agents.intent_router as ir
from app.agents.intent_router import (
    IntentRouter, RouteDecision, _is_our_seo_site_report,
)


def test_is_our_seo_site_report_detects_common_asks():
    assert _is_our_seo_site_report("can you give me seo report for my company?")
    assert _is_our_seo_site_report("SEO report for my website")
    assert _is_our_seo_site_report("seo audit of nucleoanalytics.com")
    assert not _is_our_seo_site_report("search console report")
    assert not _is_our_seo_site_report("google analytics report")
    assert not _is_our_seo_site_report("how is SEO going")


def test_router_forces_seo_specialist_no_window_no_chat(monkeypatch):
    router = IntentRouter()
    stalled = RouteDecision(
        action="chat",
        source="llm",
        reason="gathering seo requirements",
        ask_report_window=True,
    )
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: stalled)
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "leave")
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)

    decision = router.route(
        "can you give me seo report for my company?",
        [],
        departments=[{"name": "Marketing"}],
        agents=[{
            "role": "seo_specialist", "name": "Reese",
            "departments": {"name": "Marketing"},
        }],
    )
    assert decision.action == "delegate"
    assert decision.role == "seo_specialist"
    assert decision.department == "Marketing"
    assert decision.ask_report_window is False


def test_router_seo_report_without_marketing_still_targets_catalog(monkeypatch):
    router = IntentRouter()
    chat = RouteDecision(action="chat", source="llm", reason="no team")
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: chat)
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "leave")
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)

    decision = router.route(
        "seo report for my website",
        [],
        departments=[],
    )
    assert decision.action == "delegate"
    assert decision.role == "seo_specialist"
    assert decision.department == "Marketing"
    assert decision.ask_report_window is False
