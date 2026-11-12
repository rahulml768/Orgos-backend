"""With search refused, a named competitor's own site is found by visiting <name>.<tld>."""

from types import SimpleNamespace

import app.core.http_client as http_client
from app.services.content.competitor_domain_resolver import probe_own_site

SITES = {
    "https://lindy.ai": ("https://lindy.ai/", "<title>Lindy: Hire an AI Employee That Gets Work Done</title>"),
    "https://lindy.com": ("https://lindy.com/", "<title>Lindy Electronics - cables and adapters</title>"),
    "https://lindy.app": ("https://lindy.app/", "<title>lindy.app is for sale</title>"),
    "https://lindy.io": ("https://other.example/", "<title>Lindy</title>"),
}


class _Client:
    def get(self, url, **_):
        if url not in SITES:
            raise ConnectionError(url)
        final, html = SITES[url]
        return SimpleNamespace(status_code=200, url=final, text=html)


def test_the_site_in_our_market_wins_and_parked_or_redirected_ones_never_count(monkeypatch):
    monkeypatch.setattr(http_client, "get_client", lambda: _Client())
    assert probe_own_site("Lindy", "AI employees for marketing and sales; hire a department") == "lindy.ai"


def test_nothing_live_means_nothing_found(monkeypatch):
    monkeypatch.setattr(http_client, "get_client", lambda: _Client())
    assert probe_own_site("Nosuchname", "anything") is None


def test_research_reads_named_companies_and_those_on_file(monkeypatch):
    import app.services.content.competitor_domain_resolver as resolver
    import app.repositories.search_config_repository as cfg
    from app.agents.marketing.research_analyst import _NAME, sites_while_search_is_down

    monkeypatch.setattr(cfg.SearchConfigRepository, "get", lambda self, cid: {"competitors": ["lindy.ai"]})
    monkeypatch.setattr(resolver, "probe_own_site",
                        lambda name, about="": {"Marblism": "marblism.com", "Sintra": "sintra.ai"}.get(name))
    asked = "Who are our main competitors, and how are we different from Marblism and Sintra? Agentra"
    sites = sites_while_search_is_down("c1", _NAME.findall(asked), "Agentra", "AI employees")
    assert sites == {"lindy.ai": "lindy.ai", "Marblism": "marblism.com", "Sintra": "sintra.ai"}


def test_a_comparison_always_includes_the_companies_the_request_names():
    from app.agents.marketing.research_analyst import ResearchAnalyst
    a = ResearchAnalyst.__new__(ResearchAnalyst)
    a._task = "Who are our main competitors, and how are we different from Marblism and Sintra?"
    seen = {}
    a._ctx = lambda raw: {}
    a._agents = type("A", (), {"get_company": lambda self, cid: {"name": "Agentra"}})()
    a.company_id = "c1"
    a._run_and_publish = lambda kind, intent, ctx: seen.update(ctx) or ({}, {})
    a._tool_compare_matrix({"title": "Competitors", "options": ["Copy.ai", "Jasper"]})
    assert seen["options"][:2] == ["Marblism", "Sintra"] and "Jasper" in seen["options"]
