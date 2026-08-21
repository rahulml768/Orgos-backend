"""Full contextual_search.search() pipeline - mocks profile (no DB) and the
Tavily call (no network), so exclude + alignment-ranking are tested in isolation."""
import app.services.memory.contextual_search as csm
from app.services.memory.contextual_search import ContextualSearch


def _setup(monkeypatch, profile):
    cs = ContextualSearch()
    monkeypatch.setattr(cs, "profile", lambda cid: profile)

    fake_results = [
        {"title": "B2B SaaS report for CTOs", "url": "http://a", "content": "Germany market", "score": 0.8},
        {"title": "HubSpot lead generation update", "url": "http://b", "content": "competitor", "score": 0.7},
        {"title": "B2C fashion retail trends", "url": "http://c", "content": "consumer", "score": 0.95},
    ]
    monkeypatch.setattr(csm, "tavily_search", lambda *a, **k: list(fake_results))
    return cs


def test_search_drops_excluded(monkeypatch, acme_profile):
    cs = _setup(monkeypatch, acme_profile)
    out = cs.search("c1", "market research", max_results=5)
    # the B2C/fashion result must be hard-dropped even though its Tavily score is highest
    assert "fashion" not in out["results"].lower()
    assert out["dropped_excluded"] == 1


def test_search_ranks_by_alignment(monkeypatch, acme_profile):
    cs = _setup(monkeypatch, acme_profile)
    out = cs.search("c1", "market research", max_results=5)
    # the high-alignment B2B/CTO/Germany result should appear before the competitor one
    body = out["results"]
    assert body.index("B2B SaaS report") < body.index("HubSpot lead generation")


def test_search_reports_used_query_and_recency(monkeypatch, acme_profile):
    cs = _setup(monkeypatch, acme_profile)
    out = cs.search("c1", "latest news", max_results=5)
    assert "B2B SaaS" in out["query_used"]
    assert out["recency"] == "month"


def test_search_passes_trusted_sources(monkeypatch, acme_profile):
    cs = ContextualSearch()
    monkeypatch.setattr(cs, "profile", lambda cid: acme_profile)
    captured = {}
    def fake(*a, **k):
        captured.update(k)
        return []
    monkeypatch.setattr(csm, "tavily_search", fake)
    cs.search("c1", "q")
    assert captured.get("include_domains") == acme_profile["trusted_sources"]
