"""The sales claim judge receives current product facts beyond the writer's short profile."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import app.agents.sales.outreach_specialist as mod
from app.agents.sales.outreach_specialist import OutreachSpecialist


@pytest.fixture
def runtime(monkeypatch):
    feature = "Marketing delivers content, SEO and social work; Marketing and Sales are live today."
    description = "Earlier identity and background. " * 25 + feature
    state = SimpleNamespace(feature=feature, description=description, claims=[], calls=[])
    casey = OutreachSpecialist.__new__(OutreachSpecialist)
    casey.company_id = "company"
    casey._agents = SimpleNamespace(get_company=Mock(side_effect=lambda cid: {
        "id": cid, "description": state.description}))
    casey._grounded_context = lambda *a, **k: "WRITER CONTEXT: " + state.description[:400]
    casey._read_this_run = lambda: "A real public source read during this run."

    def judge(messages, *args, **kwargs):
        state.calls.append(messages)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=json.dumps({"claims": state.claims})))])

    monkeypatch.setattr("app.agents.base.llm", judge)
    state.casey = casey
    return state


def test_feature_after_500_chars_is_present_first_in_the_actual_claim_judge_input(runtime):
    assert runtime.description.index(runtime.feature) > 500
    assert runtime.casey._unsupported_product_claims("Launch", runtime.feature) == []
    messages = runtime.calls[0]
    sources = messages[1]["content"].split("\n\nEMAIL:", 1)[0]
    assert sources.startswith("SOURCES:\nCURRENT SENDER COMPANY DESCRIPTION")
    assert runtime.description in sources
    assert sources.index(runtime.feature) < sources.index("WRITER CONTEXT:")
    assert "A real public source read during this run." in sources
    assert "not independent evidence" in messages[0]["content"]
    runtime.casey._agents.get_company.assert_called_once_with("company")
    assert not runtime.casey._claim_check_failed


def test_description_is_read_fresh_when_a_previous_profile_context_was_cached(runtime):
    runtime.casey._profile_line_memo = "OUR COMPANY: earlier short description"
    runtime.casey._unsupported_product_claims("Launch", runtime.feature)
    runtime.description = "Updated product facts. " + runtime.feature
    runtime.casey._unsupported_product_claims("Launch", runtime.feature)
    assert runtime.description in runtime.calls[-1][1]["content"]
    assert runtime.casey._agents.get_company.call_count == 2


def test_receiving_a_supported_description_does_not_bypass_the_judges_unsupported_verdict(runtime):
    unsupported = "Our product guarantees ten times more revenue."
    runtime.claims = [{"sentence": unsupported, "asserts": "Guaranteed tenfold revenue",
                       "scope": "sender_product", "treats_it_as": "states"}]
    assert runtime.casey._unsupported_product_claims("Launch", runtime.feature + " " + unsupported) == [unsupported]
    assert runtime.casey._last_product_claim_check["claims"] == runtime.claims


def test_model_outage_still_marks_the_claim_check_unavailable(runtime, monkeypatch):
    monkeypatch.setattr("app.agents.base.llm", Mock(side_effect=RuntimeError("Judge unavailable")))
    assert runtime.casey._unsupported_product_claims("Launch", runtime.feature) == []
    assert runtime.casey._claim_check_failed


def test_large_description_is_bounded_without_displacing_existing_context_and_reading(runtime):
    runtime.description = "Recorded product facts. " * 1000 + "Beyond description budget"
    runtime.casey._unsupported_product_claims("Launch", runtime.feature)
    sources = runtime.calls[-1][1]["content"].split("\n\nEMAIL:", 1)[0]
    assert runtime.description[:mod._CLAIM_DESCRIPTION_CHARS] in sources
    assert "Beyond description budget" not in sources
    assert "Remaining company description exceeds the source budget" in sources
    assert "WRITER CONTEXT:" in sources and "A real public source read during this run." in sources
    assert len(sources) < 37000
