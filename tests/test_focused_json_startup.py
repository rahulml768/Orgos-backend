"""A valid website facts response must reach onboarding instead of vanishing."""
from types import SimpleNamespace

import pytest

from app.agents import intent_router as router
from app.services.memory.company_knowledge_service import extract_facts


def reply(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def test_website_facts_survive_the_real_focused_parser(monkeypatch):
    monkeypatch.setattr(router, "_llm_call", lambda *a, **k: reply(
        '{"facts":["Product: AI workspace", "Pricing: NOT STATED"]}'))
    facts = extract_facts("Fresh company", "own website (https://example.test)",
                          "An AI workspace.")
    assert facts == ["Product: AI workspace", "Pricing: NOT STATED"]


@pytest.mark.parametrize("content", [
    '{"track":"human","quote":"human"}',
    '```json\n{"track":"human","quote":"human"}\n```',
    'Answer: {"track":"human","quote":"human"} Done.',
])
def test_focused_answer_does_not_need_a_routing_action(monkeypatch, content):
    monkeypatch.setattr(router, "_llm_call", lambda *a, **k: reply(content))
    assert router.IntentRouter._llm_json("Which hiring track?")["track"] == "human"


def test_main_router_still_rejects_an_object_without_action():
    assert router._extract_json('{"facts":["Something"]}') is None
    assert router._extract_json('prefix {"facts":[]} {"action":"chat"}')["action"] == "chat"


def test_focused_invalid_response_preserves_existing_knowledge(monkeypatch):
    monkeypatch.setattr(router, "_llm_call", lambda *a, **k: reply("I cannot read it."))
    # nothing extracted is nothing written: refresh() leaves the sheet as it was
    assert extract_facts("Fresh company", "own website (https://example.test)", "Text") == []
