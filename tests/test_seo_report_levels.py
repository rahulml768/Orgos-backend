"""Two-level SEO audit bundle: executive + deep dive from the same crawl facts."""

from app.services.seo_report_builder import build_seo_audit_bundle


def test_executive_and_deep_dive_from_same_bundle():
    facts = {
        "pages_checked": 2,
        "robots": {"exists": True},
        "sitemap": {"reachable": True, "url_count": 10},
        "pages": [
            {
                "url": "https://example.com/",
                "status": 200,
                "title": "Example",
                "title_length": 7,
                "meta_description": "Hello",
                "meta_description_length": 5,
                "h1_count": 1,
                "h2_count": 3,
                "h3_count": 0,
                "img_count": 2,
                "img_with_alt": 2,
                "internal_links": 8,
                "external_links": 1,
                "word_count": 400,
                "jsonld_types": ["Organization"],
                "og_title": "Example",
                "og_image": "https://example.com/og.png",
                "twitter_card": "summary",
                "canonical": "https://example.com/",
            },
        ],
        "duplicate_titles": [],
        "duplicate_descriptions": [],
    }
    issues = [{
        "category": "Technical",
        "issue": "Slow LCP on homepage",
        "severity": "critical",
        "recommendation": "Preload the hero image",
        "impact": "Hurts Core Web Vitals and rankings",
    }]
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, issues)

    assert bundle["overall"] > 0
    assert bundle["executive_preview"]["variant"] == "seo_executive"
    assert bundle["deep_dive_preview"]["variant"] == "seo_deep_dive"
    assert bundle["executive_preview"]["deep_dive_available"] is True
    assert bundle["executive_preview"]["categories"]
    assert any(c.get("present") is not None for c in bundle["executive_preview"]["categories"])
    assert bundle["executive_preview"].get("long_term_wins") is not None
    assert bundle["executive_spec"]["report_variant"] == "seo_executive"
    assert bundle["deep_dive_spec"]["report_variant"] == "seo_deep_dive"
    assert any(s.get("heading") for s in bundle["executive_spec"]["sections"])
    assert len(bundle["issues"]) >= 1
    assert bundle["executive_preview"]["top_critical"]
