"""Sub-100 scores must not sit beside 'No issue detected' on the executive report."""

from __future__ import annotations

from app.services.seo.seo_report_html import (
    _score_shortfall_findings,
    render_seo_monday_html,
)


def test_uncredited_local_signal_becomes_a_finding():
    """Local SEO 85/100 with maps missing used to say 'No issue detected'."""
    cat = {
        "id": "local",
        "name": "Local SEO",
        "score": 85,
        "issues": [],
        "breakdown": [
            {"label": "Phone number", "detail": "found", "delta": 20, "is_input": True},
            {"label": "Email address", "detail": "found", "delta": 15, "is_input": True},
            {"label": "Postal address", "detail": "found", "delta": 20, "is_input": True},
            {"label": "Map link", "detail": "not found", "delta": 0, "is_input": True},
            {"label": "LocalBusiness schema", "detail": "found", "delta": 30, "is_input": True},
            {"label": "Starting score", "delta": None, "running": 85},
            {"label": "Final", "delta": None, "running": 85},
        ],
    }
    gaps = _score_shortfall_findings(cat)
    assert gaps
    assert any("Map link" in (g.get("title") or "") for g in gaps)

    html = render_seo_monday_html({
        "report_variant": "seo_executive",
        "preview": {
            "title": "Test",
            "overall": 85,
            "overall_label": "Good",
            "grade": "B",
            "summary_blurb": "x",
            "meta": {"host": "example.com"},
            "counts": {},
            "categories": [{
                **cat, "icon": "📍", "index": 8, "present": [
                    {"title": "Phone on website", "detail": "found"},
                ],
            }],
            "strengths": [], "gaps": [], "quick_wins": [], "long_term_wins": [],
            "team": [],
        },
    })
    assert "Map link not credited" in html
    assert "No issue detected in the sampled evidence" not in html


def test_keyword_unmeasured_rank_explains_sub_100():
    cat = {
        "id": "keyword",
        "score": 75,
        "issues": [],
        "breakdown": [
            {"label": "Crawl baseline", "detail": "45", "delta": 45, "is_input": True},
            {"label": "Location modifier", "detail": "yes", "delta": 20, "is_input": True},
            {"label": "Average page depth 400+ words", "detail": "yes", "delta": 10,
             "is_input": True},
            {"label": "Keyword rank / intent match",
             "detail": "not measured in this audit — remaining points unavailable",
             "delta": 0, "is_input": True},
        ],
    }
    gaps = _score_shortfall_findings(cat)
    assert any("Keyword rank" in (g.get("title") or "") for g in gaps)


def test_full_score_stays_clean():
    assert _score_shortfall_findings({"score": 100, "breakdown": [], "issues": []}) == []
