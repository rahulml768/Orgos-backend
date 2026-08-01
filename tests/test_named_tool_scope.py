"""Asking for one report has to produce one report.

"technical seo audit karo nucleoanalytics.com ka" came back with a technical audit AND a
full executive SEO report - two deliverables, one of which nobody asked for.
"""

from app.agents.marketing.seo_specialist import SeoSpecialist


def _tools():
    return SeoSpecialist._extra_tools(SeoSpecialist.__new__(SeoSpecialist))


def test_a_request_that_names_a_tool_runs_only_that_tool():
    """The narrow audits were recognised by a hand-written list of phrases - and the answer
    was then thrown away: a named narrow request fell through to general scoping, which
    opens the whole audit family. A tool's own name is the phrase a founder uses for it, so
    the toolkit answers this about itself."""
    tools = _tools()
    scoped = SeoSpecialist._scope_tools(SeoSpecialist.__new__(SeoSpecialist), tools,
                                        "technical seo audit karo nucleoanalytics.com ka")
    assert [t["function"]["name"] for t in scoped] == ["technical_seo_audit"]


def test_it_covers_tools_nobody_added_to_a_list():
    """Every tool added after the list was written would have had to be typed into it, and
    none were - which is the failure the list guarantees rather than prevents."""
    tools = _tools()
    for task, expected in (
        ("eeat audit karo nucleoanalytics.com", "eeat_audit"),
        ("e-e-a-t audit karo", "eeat_audit"),
        ("ai search audit karo nucleoanalytics.com", "ai_search_audit"),
        ("ecommerce seo audit karo https://x.com", "ecommerce_seo_audit"),
        ("internal link map banao", "internal_link_map"),
        ("keyword research karo white label seo par", "keyword_research"),
        ("content refresh scan karo", "content_refresh_scan"),
    ):
        assert SeoSpecialist._tool_named_in(tools, task) == expected, task


def test_a_broad_request_still_gets_the_executive_audit_only():
    """"full SEO audit" does not grant permission to run every audit-shaped tool in the
    toolkit, and the deep dive stays a second, explicitly requested turn."""
    tools = _tools()
    scope = lambda task: [
        t["function"]["name"]
        for t in SeoSpecialist._scope_tools(SeoSpecialist.__new__(SeoSpecialist), tools, task)
    ]
    assert scope("audit nucleoanalytics.com") == ["site_audit"]
    assert scope("hamari site ka seo audit karo") == ["site_audit"]
    assert scope("deep dive bhejo") == ["seo_audit_deep_dive"]


def test_naming_two_tools_is_a_request_for_both():
    """Scoping to one of them would silently drop the other."""
    assert SeoSpecialist._tool_named_in(
        _tools(), "keyword research aur site audit dono karo") is None
    assert SeoSpecialist._tool_named_in(_tools(), "kuch bhi karo") is None
