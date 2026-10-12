"""An explicit Grok billing refusal pauses retries across sync/async paths."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.core import grok_client as mod


EXHAUSTED = ("Your team PRIVATE_TEAM has either used all available credits or reached its monthly "
             "spending limit. To continue making API requests, please purchase more credits "
             "or raise your spending limit.")
SUCCESS = {"choices": [{"message": {"role": "assistant", "content": "fallback-ready"},
                        "finish_reason": "stop"}]}


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(mod, "_QUIET_UNTIL", 0.0)
    monkeypatch.setattr(mod, "XAI_API_KEY", "PRIVATE_API_KEY")
    return now


def wire_http(monkeypatch, status=403, body=EXHAUSTED):
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(status, json={"error": {"code": "permission-denied", "message": body}})
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ready"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=SUCCESS)

    transport = httpx.MockTransport(handler)
    sync_class, async_class = httpx.Client, httpx.AsyncClient
    monkeypatch.setattr(mod.httpx, "Client", lambda **kwargs: sync_class(transport=transport, **kwargs))
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kwargs: async_class(transport=transport, **kwargs))
    return requests


@pytest.mark.parametrize("status", [402, 403])
@pytest.mark.parametrize("body", [EXHAUSTED, "insufficient_credits", "credits are depleted",
                                  "monthly budget exceeded", "billing_hard_limit_reached"])
def test_sync_credit_refusal_pauses_further_requests_until_expiry(monkeypatch, clock, status, body):
    requests = wire_http(monkeypatch, status, body)
    client = mod.GrokSyncClient()
    with pytest.raises(httpx.HTTPStatusError) as original:
        client.chat.completions.create(messages=[{"role": "user", "content": "Write a draft"}])
    assert original.value.response.status_code == status
    assert mod.grok_is_resting()
    with pytest.raises(httpx.HTTPStatusError, match="standing aside"):
        client.chat.completions.create()
    assert len(requests) == 1
    clock[0] += 899
    with pytest.raises(httpx.HTTPStatusError):
        client.chat.completions.create()
    assert len(requests) == 1
    clock[0] += 1
    assert not mod.grok_is_resting()
    assert client.chat.completions.create().choices[0].message.content == "fallback-ready"
    assert len(requests) == 2


@pytest.mark.parametrize("status,body", [(403, "Permission denied for this model"),
                                        (403, "You do not have access to the budget endpoint"),
                                        (402, "Payment method required"),
                                        (401, EXHAUSTED), (429, "monthly budget exceeded"),
                                        (500, EXHAUSTED)])
def test_unrelated_permission_and_other_http_errors_do_not_pause_grok(monkeypatch, status, body):
    requests = wire_http(monkeypatch, status, body)
    client = mod.GrokSyncClient()
    with pytest.raises(httpx.HTTPStatusError):
        client.chat.completions.create()
    assert not mod.grok_is_resting()
    assert client.chat.completions.create().choices[0].message.content == "fallback-ready"
    assert len(requests) == 2


def test_async_refusal_shares_cooldown_with_sync_and_stream_then_recovers(monkeypatch, clock):
    requests = wire_http(monkeypatch)

    async def scenario():
        client = mod.GrokAsyncClient()
        with pytest.raises(httpx.HTTPStatusError) as error:
            await client.chat.completions.create()
        assert error.value.response.status_code == 403
        with pytest.raises(httpx.HTTPStatusError, match="standing aside"):
            await client.chat.completions.create()
        with pytest.raises(httpx.HTTPStatusError, match="standing aside"):
            await client.chat.completions.create(stream=True)
        with pytest.raises(httpx.HTTPStatusError, match="standing aside"):
            mod.GrokSyncClient().chat.completions.create()
        assert len(requests) == 1
        clock[0] += 900
        response = await client.chat.completions.create()
        assert response.choices[0].message.content == "fallback-ready"
        assert len(requests) == 2

    asyncio.run(scenario())


def test_stream_billing_failure_pauses_requests_and_stream_recovers_after_expiry(monkeypatch, clock):
    requests = wire_http(monkeypatch)

    async def scenario():
        client = mod.GrokAsyncClient()
        stream = await client.chat.completions.create(stream=True)
        with pytest.raises(httpx.HTTPStatusError) as error:
            await anext(stream)
        assert error.value.response.status_code == 403
        assert mod.grok_is_resting()
        with pytest.raises(httpx.HTTPStatusError, match="standing aside"):
            await client.chat.completions.create()
        assert len(requests) == 1
        clock[0] += 900
        resumed = await client.chat.completions.create(stream=True)
        chunks = [chunk async for chunk in resumed]
        assert chunks[0].choices[0].delta.content == "ready"
        assert len(requests) == 2

    asyncio.run(scenario())


def test_stream_created_before_credit_failure_refuses_when_iteration_starts(monkeypatch):
    requests = wire_http(monkeypatch)

    async def scenario():
        stream = await mod.GrokAsyncClient().chat.completions.create(stream=True)
        with pytest.raises(httpx.HTTPStatusError):
            mod.GrokSyncClient().chat.completions.create()
        with pytest.raises(httpx.HTTPStatusError, match="standing aside"):
            await anext(stream)
        assert len(requests) == 1

    asyncio.run(scenario())


def test_http_errors_still_select_fallback_and_logs_never_include_account_or_key(monkeypatch):
    from app.agents.ceo.agent import _should_failover

    logged = []
    monkeypatch.setattr(mod, "log", SimpleNamespace(error=logged.append, warning=logged.append, info=logged.append))
    wire_http(monkeypatch, body=EXHAUSTED + " PRIVATE_API_KEY")
    client = mod.GrokSyncClient()
    with pytest.raises(httpx.HTTPStatusError) as original:
        client.chat.completions.create()
    assert _should_failover(original.value)
    with pytest.raises(httpx.HTTPStatusError) as resting:
        client.chat.completions.create()
    assert _should_failover(resting.value)
    assert "PRIVATE_TEAM" not in " ".join(logged)
    assert "PRIVATE_API_KEY" not in " ".join(logged)
    assert "PRIVATE_TEAM" not in str(original.value)
    assert "PRIVATE_API_KEY" not in str(original.value)
