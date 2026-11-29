"""The actions screen lists only actions that run on the backend in use, in plain words.

Measured: Gmail's list showed 24 actions from Pipedream's catalogue; on Composio only 5 have a
tool behind them - the other 19 (Get Thread, Create Draft, Archive...) failed when called, yet
each had an Allow switch. Descriptions arrived with raw ** and "[See the documentation](...)".
"""

import asyncio

from app.services.integrations import integration_service as svc_mod
from app.services.integrations.integration_service import IntegrationService, _plain_description

CATALOGUE = [
    {"id": "gmail-send-email", "name": "Send Email", "description": "Send an email. [See the documentation](https://x.io/a)", "default_permission": "ask"},
    {"id": "gmail-get-thread", "name": "Get Thread", "description": "Use this after **Find Emails**.", "default_permission": "ask"},
    {"id": "gmail-find-email", "name": "Find Emails", "description": "Search with `q`. [See the docs here](https://x.io/b)", "default_permission": "ask"},
]


def _svc(monkeypatch, backend):
    s = IntegrationService.__new__(IntegrationService)

    async def catalogue(provider):
        return [dict(a) for a in CATALOGUE]

    s._catalogue_actions = catalogue
    monkeypatch.setattr("app.integrations.registry.default_backend", lambda: backend)
    return s


def test_on_composio_only_actions_with_a_tool_are_listed(monkeypatch):
    shown = asyncio.run(_svc(monkeypatch, "composio").list_provider_actions("gmail"))
    assert [a["id"] for a in shown] == ["gmail-send-email", "gmail-find-email"]


def test_providers_we_run_ourselves_keep_their_list(monkeypatch):
    shown = asyncio.run(_svc(monkeypatch, "composio").list_provider_actions("twitter"))
    assert len(shown) == 3


def test_on_pipedream_everything_listed_runs(monkeypatch):
    assert len(asyncio.run(_svc(monkeypatch, "pipedream").list_provider_actions("gmail"))) == 3


def test_descriptions_are_plain_words():
    assert _plain_description("Send an email. [See the documentation](https://x.io/a)") == "Send an email."
    assert _plain_description("Use this after **Find Emails**.") == "Use this after Find Emails."
    assert _plain_description("Search with `q`. [See the docs here](https://x.io/b)") == "Search with q."
    assert _plain_description("Read [Gmail's guide](https://x.io/c) first") == "Read Gmail's guide first"
