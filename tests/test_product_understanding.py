"""Offline regressions for the evidence shared by Quinn and Jordan."""

import json
from types import SimpleNamespace

import pytest

from app.services.company import product_understanding_service as service


@pytest.mark.parametrize("data", [None, [], {"what": []}, {"what": "  "}])
def test_invalid_understanding_is_not_usable(data):
    assert service._normalise(data) == {}


def test_legacy_and_malformed_fields_are_bounded_and_not_rendered_as_letters(monkeypatch):
    monkeypatch.setattr(service, "get", lambda _: {
        "what": "A scheduling tool", "for_whom": {"who": "Small teams", "situation": []},
        "fears": "Setup effort", "showable": 42, "limitations": ["x" * 5000],
        "unknowns": [False, {"unsupported": "nested"}, "Customer results are unverified"],
    })
    block = service.prompt_block("company", derive_if_missing=False)
    assert "who: Small teams" in block
    assert "- Setup effort" in block
    assert "Customer results are unverified" in block
    assert "x" * 1001 not in block
    assert "situation: []" not in block
    assert "promise suitability for everyone" in block


def test_old_brief_does_not_imply_no_limitations(monkeypatch):
    monkeypatch.setattr(service, "get", lambda _: {"what": "Schedules posts"})
    block = service.prompt_block("company", derive_if_missing=False)
    assert "Do not claim there are none" in block
    assert "founder corrections" in block


def test_name_and_empty_onboarding_fields_are_insufficient_evidence(monkeypatch):
    monkeypatch.setattr("app.services.company.growth_plan_service.gather", lambda _: {
        "company": {"name": "Acme", "website": "https://example.com"},
        "stated": {"goals": None, "target_audience": "", "competitors": []},
        "strategy": {},
    })
    assert service._evidence("company") == ""


def setup_derivation(monkeypatch, *, saved, response=None):
    old = {"what": "Existing product understanding"}
    monkeypatch.setattr(service, "get", lambda _: old)
    monkeypatch.setattr(service, "_evidence", lambda _: "Our scheduler requires account access.")
    calls = []
    repository = SimpleNamespace(
        get_by_type=lambda *a, **kw: [{"id": "old"}],
        save=lambda **kw: calls.append(("save", kw)) or saved,
        delete=lambda row: calls.append(("delete", row)),
    )
    monkeypatch.setattr("app.repositories.memory_repository.MemoryRepository", lambda: repository)
    data = response if response is not None else {
        "what": "Schedules approved posts", "limitations": ["Requires account access"],
        "not_for": [], "unknowns": ["No customer outcomes on file"],
    }
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", lambda **kw:
                        SimpleNamespace(choices=[SimpleNamespace(message=
                            SimpleNamespace(content=json.dumps(data)))]))
    return calls, old


def test_failed_save_preserves_previous_memory(monkeypatch):
    calls, _ = setup_derivation(monkeypatch, saved=None)
    result = service.derive("company", force=True)
    assert result["limitations"] == ["Requires account access"]
    assert [c[0] for c in calls] == ["save"]


def test_refresh_saves_before_removing_previous_memory(monkeypatch):
    calls, _ = setup_derivation(monkeypatch, saved={"id": "new"})
    service.derive("company", force=True)
    assert [c[0] for c in calls] == ["save", "delete"]
    assert calls[-1] == ("delete", "old")


def test_bad_refresh_retains_usable_understanding(monkeypatch):
    calls, old = setup_derivation(monkeypatch, saved={"id": "new"}, response={"what": []})
    assert service.derive("company", force=True) == old
    assert calls == []


def test_no_evidence_never_generates_a_product(monkeypatch):
    monkeypatch.setattr(service, "get", lambda _: {})
    monkeypatch.setattr(service, "_evidence", lambda _: "")
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", lambda **kw:
                        pytest.fail("Missing product evidence must not be guessed"))
    assert service.derive("company") == {}

