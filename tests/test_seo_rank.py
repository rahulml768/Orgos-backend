"""SEO rank tracking + SERP lookup. Pure/mocked: no network, no DB, no key."""

import app.services.seo.serp_rank_service as srm
from app.services.seo.serp_rank_service import SerpRankService, _domain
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


# ── robots.txt: Allow overrides Disallow on the more specific path ──────────────
# Only the Disallow lines were parsed, so "Disallow: / + Allow: /public/" - a correct and
# common file - read as a site-wide block and the audit reported crawlable pages as blocked.

def _ctx(disallow, allow):
    import app.services.seo.seo_report_builder as m
    cls = next(o for n in dir(m) if isinstance(o := getattr(m, n), type)
               and hasattr(o, "robots_blocks"))
    ctx = cls.__new__(cls)
    ctx.rb = {"disallow_paths": disallow, "allow_paths": allow}
    return ctx


def _blocked(ctx, path):
    return any(ctx.robots_blocks(path, r) for r in ctx.rb["disallow_paths"])


def test_allow_root_leaves_ordinary_pages_crawlable():
    """The real nucleoanalytics.com file: Allow: / with two private prefixes."""
    ctx = _ctx(["/admin/", "/api/"], ["/"])
    assert not _blocked(ctx, "/services/google-ads-services/")
    assert _blocked(ctx, "/admin/settings")
    assert _blocked(ctx, "/api/health")


def test_longest_matching_allow_wins_over_a_broad_disallow():
    ctx = _ctx(["/"], ["/public/"])
    assert not _blocked(ctx, "/public/page")
    assert _blocked(ctx, "/private/page")


def test_dollar_anchor_still_blocks_only_the_exact_path():
    ctx = _ctx(["/marketplace$"], [])
    assert _blocked(ctx, "/marketplace")
    assert not _blocked(ctx, "/marketplace-agents")
