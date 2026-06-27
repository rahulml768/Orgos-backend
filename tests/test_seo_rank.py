"""SEO rank tracking + SERP lookup. Pure/mocked: no network, no DB, no key."""

import app.services.serp_rank_service as srm
from app.services.serp_rank_service import SerpRankService, _domain
from app.agents.marketing.seo_specialist import SeoSpecialist


def test_rank_trend_logic():
    assert SeoSpecialist._rank_trend(3, 7) == "up 4"        # moved 7 -> 3 (better)
    assert SeoSpecialist._rank_trend(9, 4) == "down 5"      # moved 4 -> 9 (worse)
    assert SeoSpecialist._rank_trend(5, 5) == "same"
    assert SeoSpecialist._rank_trend(2, None) == "new"
    assert SeoSpecialist._rank_trend(None, 3) == "not ranking"


def test_domain_normalisation():
    assert _domain("https://www.acme.com/blog") == "acme.com"
    assert _domain("acme.com") == "acme.com"
    assert _domain("http://sub.acme.io") == "sub.acme.io"


def test_lookup_invalid_inputs():
    svc = SerpRankService()
    assert svc.lookup("", "acme.com")["position"] is None
    assert svc.lookup("kw", "")["source"] == "invalid"


def test_best_effort_finds_position():
    svc = SerpRankService()
    svc._key = ""  # force best-effort
    results = [
        {"url": "https://other.com/x"},
        {"url": "https://www.acme.com/page"},   # position 2
        {"url": "https://more.com/y"},
    ]
    out = svc.lookup("best crm", "acme.com", fallback_search=lambda kw: results)
    assert out["position"] == 2
    assert out["source"] == "best_effort"
    assert "acme.com" in out["url"]


def test_best_effort_not_found():
    svc = SerpRankService()
    svc._key = ""
    out = svc.lookup("best crm", "acme.com", fallback_search=lambda kw: [{"url": "https://x.com"}])
    assert out["position"] is None
    assert out["source"] == "best_effort"


def test_serpapi_parses_position(monkeypatch):
    class _Resp:
        status_code = 200
        def json(self):
            return {"organic_results": [
                {"position": 1, "link": "https://competitor.com"},
                {"position": 2, "link": "https://www.acme.com/pricing"},
            ]}
    class _Client:
        def get(self, *a, **k): return _Resp()
    monkeypatch.setattr(srm, "get_client", lambda: _Client())

    svc = SerpRankService()
    svc._key = "fake-key"
    out = svc.lookup("crm software", "acme.com", location="United States")
    assert out["position"] == 2
    assert out["source"] == "serp_api"


def test_serpapi_falls_back_on_error(monkeypatch):
    class _Resp:
        status_code = 500
        def json(self): return {}
    class _Client:
        def get(self, *a, **k): return _Resp()
    monkeypatch.setattr(srm, "get_client", lambda: _Client())

    svc = SerpRankService()
    svc._key = "fake-key"
    # SerpApi errored -> best-effort path; fallback finds it at index 1.
    out = svc.lookup("crm", "acme.com", fallback_search=lambda kw: [{"url": "https://acme.com"}])
    assert out["position"] == 1
    assert out["source"] == "best_effort"
