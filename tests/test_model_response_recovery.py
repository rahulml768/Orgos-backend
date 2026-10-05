"""A 200 response without an answer must not become a silently completed job."""
from types import SimpleNamespace

import pytest

from app.agents import base
from app.agents.ceo import agent as ceo


def response(text=None, tools=None, choices=True):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=text, tool_calls=tools), finish_reason="length")]
        if choices else [], usage=None)


def provider(monkeypatch, responses):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    monkeypatch.setattr(ceo, "get_cerebras", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    return calls


@pytest.mark.parametrize("first", [response(""), response("  "), response(choices=False)])
def test_empty_response_retries_once_with_a_larger_budget(monkeypatch, first):
    calls = provider(monkeypatch, [first, response("Useful answer")])
    result = ceo._llm_call(True, provider_override="cerebras", messages=[], max_tokens=4096)
    assert result.choices[0].message.content == "Useful answer"
    assert len(calls) == 2 and calls[1]["max_tokens"] == 8192
    assert calls[1]["reasoning_effort"] == "low"
    assert "_allow_empty_retry" not in calls[1]


def test_repeated_empty_responses_raise_a_recoverable_failure(monkeypatch):
    calls = provider(monkeypatch, [response(), response()])
    with pytest.raises(RuntimeError, match="unavailable") as error:
        ceo._llm_call(True, provider_override="cerebras", messages=[])
    assert len(calls) == 2 and ceo._should_failover(error.value)


def test_valid_tool_only_response_does_not_retry_or_execute_a_second_time(monkeypatch):
    wanted = response(tools=[SimpleNamespace(id="call", function="research")])
    calls = provider(monkeypatch, [wanted])
    assert ceo._llm_call(True, provider_override="cerebras", messages=[]) is wanted
    assert len(calls) == 1


@pytest.mark.parametrize("error", [RuntimeError("Model response unavailable"),
                                   RuntimeError("internal server error 503")])
def test_employee_runtime_fails_over_on_empty_output_and_transient_outages(monkeypatch, error):
    calls = []

    def call(primary, **kwargs):
        calls.append(kwargs.get("provider_override"))
        if len(calls) == 1:
            raise error
        return response("Recovered")

    monkeypatch.setattr(base, "LLM_PROVIDER", "cerebras")
    monkeypatch.setattr(base, "CEREBRAS_API_KEY", "test")
    monkeypatch.setattr(base, "_llm_call", call)
    monkeypatch.setattr(ceo, "attempt_order", lambda **kwargs: ["zerog"])
    assert base.llm([], None, 0).choices[0].message.content == "Recovered"
    assert calls == [None, "zerog"]


def test_invalid_request_is_not_retried_against_other_providers(monkeypatch):
    monkeypatch.setattr(base, "LLM_PROVIDER", "cerebras")
    monkeypatch.setattr(base, "CEREBRAS_API_KEY", "test")

    def call(*args, **kwargs):
        raise ValueError("invalid request schema")

    monkeypatch.setattr(base, "_llm_call", call)
    monkeypatch.setattr(ceo, "attempt_order", lambda **kwargs: pytest.fail("must not fail over"))
    with pytest.raises(ValueError, match="invalid request"):
        base.llm([], None, 0)
