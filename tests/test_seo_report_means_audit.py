"""'SEO report for my website' → site_audit, never placeholder seo_report."""

from __future__ import annotations

from app.agents.marketing.seo_specialist import SeoSpecialist


def _tools():
    return [
        {"function": {"name": "site_audit"}},
        {"function": {"name": "seo_audit_deep_dive"}},
        {"function": {"name": "seo_report"}},
        {"function": {"name": "technical_seo_audit"}},
        {"function": {"name": "search_console_report"}},
        {"function": {"name": "weekly_seo_report"}},
    ]


def test_seo_report_for_website_is_executive_audit():
    assert SeoSpecialist._audit_turn_mode(
        "can you give me seo report for my website"
    ) == "executive"
    assert SeoSpecialist._audit_turn_mode(
        "SEO report for nucleoanalytics.com"
    ) == "executive"
    assert SeoSpecialist._audit_turn_mode(
        "seo audit of our site"
    ) == "executive"


def test_search_console_report_is_not_stolen_as_audit():
    assert SeoSpecialist._audit_turn_mode(
        "give me search console report"
    ) is None


def test_scope_seo_report_phrase_opens_site_audit_only():
    agent = SeoSpecialist.__new__(SeoSpecialist)
    scoped = agent._scope_tools(_tools(), "give me seo report for my website")
    names = [t["function"]["name"] for t in scoped]
    assert names == ["site_audit"]


def test_bare_seo_report_does_not_name_match_seo_report_tool():
    assert SeoSpecialist._tool_named_in(
        _tools(), "seo report for my website"
    ) is None


def test_combined_seo_report_with_keyword_can_name_match():
    assert SeoSpecialist._tool_named_in(
        _tools(), "combined seo report for keyword digital marketing"
    ) == "seo_report"


def test_seo_report_rejects_placeholder_keyword():
    agent = SeoSpecialist.__new__(SeoSpecialist)
    agent.ROLE = "seo_specialist"
    agent.company_id = "co-1"
    agent._resolve_url = lambda args: ("https://example.com", None)
    result, action = SeoSpecialist._seo_report(agent, {
        "url": "https://example.com",
        "keyword": "your primary keyword",
    })
    assert action.get("type") == "error"
    assert "site_audit" in (result.get("error") or "")
