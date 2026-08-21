"""A site we could not reach is not a site with a bad score."""

from app.services.seo import seo_audit_service as mod


def _svc(monkeypatch, page_result):
    svc = mod.SeoAuditService()
    monkeypatch.setattr(svc, "_robots", lambda base: {"exists": False})
    monkeypatch.setattr(svc, "_sitemap", lambda base, declared: {"reachable": False})
    monkeypatch.setattr(svc, "_page", lambda u: dict(page_result, url=u))
    monkeypatch.setattr(svc, "_detect_contact", lambda html: {})
    monkeypatch.setattr(svc, "_detect_tech", lambda html, page: "")
    return svc


def test_nothing_fetched_returns_an_error_not_facts(monkeypatch):
    """A typo'd domain was graded 27/100 with an F, ticks beside "HTTPS Enabled" and
    "Canonical Host Consistent", category scores for On-Page, Content, Schema and Keywords,
    and three fixes to raise it to 33 - a full assessment of a site that does not exist."""
    facts = _svc(monkeypatch, {"status": None, "error": "[Errno 11001] getaddrinfo failed"}
                 ).gather("https://nucloeanalytics.com")

    assert facts["error"] == "site_unreachable"
    assert "nucloeanalytics.com" in facts["detail"]
    assert "getaddrinfo" in facts["detail"]
    # Nothing that could be scored comes back at all.
    for key in ("pages", "duplicate_titles", "local_signals"):
        assert key not in facts


def test_one_reachable_page_is_still_an_audit(monkeypatch):
    """The gate is "nothing came back", not "something was wrong"."""
    facts = _svc(monkeypatch, {"status": 200, "title": "T", "meta_description": "d",
                               "word_count": 400, "jsonld_types": []}
                 ).gather("https://example.com")
    assert "error" not in facts
    assert facts["pages_checked"] == len(facts["pages"]) >= 1


def test_a_near_miss_of_a_site_we_know_is_offered(monkeypatch, tmp_path):
    """Telling someone their domain does not resolve is correct but unhelpful when we can
    see what they meant. Only hosts already audited count - guessing from nothing would be
    the same invention this whole guard exists to stop."""
    import json
    from app.agents.marketing.seo_specialist import SeoSpecialist

    company = "co-1"
    root = tmp_path / company / "r1"
    root.mkdir(parents=True)
    (root / "sidecar.json").write_text(
        json.dumps({"kind": "seo_audit", "url": "https://nucleoanalytics.com"}),
        encoding="utf-8")
    monkeypatch.setattr("app.services.analytics.research_deliverable_service._STORAGE_ROOT", tmp_path)

    class _Agent(SeoSpecialist):
        def __init__(self): self.company_id = company

    agent = _Agent()
    assert agent._nearest_known_host("https://nucloeanalytics.com") == "nucleoanalytics.com"
    # A genuinely different site is not "did you mean".
    assert agent._nearest_known_host("https://stripe.com") == ""
    # And the same host is not offered back to itself.
    assert agent._nearest_known_host("https://nucleoanalytics.com") == ""
