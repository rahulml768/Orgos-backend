"""One page fetched twice is not two pages, and not a duplicate of itself."""

from app.services.seo.seo_report_builder import _psi_issue_rows


def test_the_same_page_reached_two_ways_is_counted_once(monkeypatch):
    """The entry url and the sitemap entry for the homepage differ by a "www." that a
    redirect resolves, so it was fetched twice and appeared twice - which made its title
    and meta description duplicates of themselves, and the audit reported duplicate title
    tags and duplicate meta descriptions on a site that has neither."""
    from app.services.seo import seo_audit_service as mod

    svc = mod.SeoAuditService()
    monkeypatch.setattr(svc, "_robots", lambda base: {"exists": True, "sitemaps": []})
    monkeypatch.setattr(svc, "_sitemap", lambda base, declared: {
        "reachable": True, "url_count": 2,
        "sample_urls": ["https://www.example.com/", "https://www.example.com/pricing"]})
    monkeypatch.setattr(svc, "_detect_contact", lambda html: {})
    monkeypatch.setattr(svc, "_detect_tech", lambda html, page: "")

    def fake_page(u):
        # Both the bare and www forms resolve to the same final url, as a redirect does.
        final = "https://www.example.com/" if u.rstrip("/").endswith("example.com") else u
        # Distinct titles per page, so anything reported as duplicated can only have come
        # from one page being compared against itself.
        return {"url": final, "status": 200,
                "title": "Home" if final.endswith("com/") else "Pricing",
                "meta_description": "home copy" if final.endswith("com/") else "pricing copy",
                "word_count": 100, "jsonld_types": []}

    monkeypatch.setattr(svc, "_page", fake_page)
    facts = svc.gather("https://example.com")

    urls = [p["url"] for p in facts["pages"]]
    assert len(urls) == len(set(urls)), urls
    assert facts["duplicate_titles"] == []
    assert facts["duplicate_descriptions"] == []
    assert facts["pages_checked"] == len(urls)


def test_lighthouse_markdown_does_not_reach_the_reader():
    """This field renders as plain text, so the fix read "...before the page can be loaded.
    [Learn how to avoid page redirects](https://developer.chrome.com/docs/lighthouse/perfo"
    with the url cut off mid-word by the length cap."""
    psi = {"top_opportunities": [
        {"issue": "Avoid multiple page redirects", "savings_ms": 780,
         "detail": "Redirects introduce delays. "
                   "[Learn how to avoid page redirects](https://developer.chrome.com/x)"},
        {"issue": "Reduce unused JavaScript", "savings_ms": 150,
         "detail": "Defer loading scripts until required. [Learn how to reduce unused"},
        {"issue": "Serve images in next-gen formats", "savings_ms": 300, "detail": ""},
    ]}
    fixes = {r["issue"]: r["recommendation"] for r in _psi_issue_rows(psi)}

    assert fixes["Avoid multiple page redirects"] == \
        "Redirects introduce delays. Learn how to avoid page redirects."
    assert "[" not in fixes["Reduce unused JavaScript"]
    assert "http" not in fixes["Reduce unused JavaScript"]
    # An empty description falls back rather than rendering a lone full stop.
    assert fixes["Serve images in next-gen formats"] == "Address this PageSpeed opportunity."
