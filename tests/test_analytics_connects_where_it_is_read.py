"""Analytics and Search Console are read through Pipedream, so that is where they connect."""

import asyncio

from app.integrations import registry
from app.services.integrations import integration_service as svc


def _begin(monkeypatch, provider, available):
    calls = []

    class Composio:
        async def begin_connect(self, company_id, provider, **kw):
            calls.append(("composio", provider))
            return {"redirect_url": "https://composio/x", "connection_id": "c"}

    async def token(self, company_id, provider, *, origin=""):
        calls.append(("pipedream", provider, origin))
        return {"token": "t", "provider": provider}

    monkeypatch.setattr(registry, "default_backend", lambda: "composio")
    monkeypatch.setattr(registry, "available", lambda: available)
    monkeypatch.setattr(registry, "get", lambda name: Composio())
    monkeypatch.setattr(svc.IntegrationService, "create_connect_token", token)
    out = asyncio.run(svc.IntegrationService().begin_connect("c1", provider, origin="https://agentra.live"))
    return out, calls


def test_analytics_and_search_console_connect_through_pipedream_even_when_composio_is_default(monkeypatch):
    for provider in ("google_analytics", "google_search_console"):
        out, calls = _begin(monkeypatch, provider, ["composio", "pipedream"])
        assert out["backend"] == "pipedream" and calls == [("pipedream", provider, "https://agentra.live")]


def test_everything_else_and_a_deployment_without_pipedream_keep_the_default(monkeypatch):
    out, calls = _begin(monkeypatch, "gmail", ["composio", "pipedream"])
    assert out["backend"] == "composio" and calls == [("composio", "gmail")]
    out, calls = _begin(monkeypatch, "google_analytics", ["composio"])
    assert out["backend"] == "composio"
