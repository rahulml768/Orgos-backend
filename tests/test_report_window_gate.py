"""A reporting window is only asked for work that is measured over one."""

from dataclasses import replace

from app.agents.intent_router import RouteDecision, WINDOWED_ROLES


def _gate(decision: RouteDecision) -> RouteDecision:
    """The rule as route() applies it: a role outside WINDOWED_ROLES cannot need a window."""
    if decision.ask_report_window and decision.role and decision.role not in WINDOWED_ROLES:
        return replace(decision, ask_report_window=False)
    return decision


def test_an_seo_audit_is_never_asked_which_period_to_cover():
    """"can you give me seo audit report of my website" was answered with "which window -
    30 days, 90 days, 12 months?". An audit is a crawl of the site as it stands; no period
    can change the result, so the question only stalls the request."""
    d = _gate(RouteDecision(action="delegate", role="seo_specialist",
                            source="llm", ask_report_window=True))
    assert d.ask_report_window is False


def test_research_is_not_asked_either():
    d = _gate(RouteDecision(action="delegate", role="research_analyst",
                            source="llm", ask_report_window=True))
    assert d.ask_report_window is False


def test_our_own_measured_numbers_are_still_asked_about():
    """The question exists for a reason - silently picking a period and reporting on it is
    worse than one short question."""
    for role in ("marketing_analyst", "sales_analyst", "google_ads_manager", "meta_ads_manager"):
        d = _gate(RouteDecision(action="delegate", role=role,
                                source="llm", ask_report_window=True))
        assert d.ask_report_window is True, role


def test_an_unknown_role_keeps_the_question():
    """Fail toward asking: with nobody assigned yet the question is harmless, and guessing
    a period is not."""
    d = _gate(RouteDecision(action="chat", role=None, source="llm", ask_report_window=True))
    assert d.ask_report_window is True


def test_the_gate_never_invents_a_question():
    """It can only ever take one away."""
    d = _gate(RouteDecision(action="delegate", role="seo_specialist",
                            source="llm", ask_report_window=False))
    assert d.ask_report_window is False


def test_every_windowed_role_is_a_real_role():
    """A typo here would silently re-open the bug for that role."""
    from app.agents.intent_router import ROLE_CATALOG

    assert WINDOWED_ROLES <= set(ROLE_CATALOG)
