"""Competitor dossier: what counts as a change, and what may be cited."""

import app.agents.marketing  # noqa: F401  - resolve the package before the service imports it
from app.services.research_deliverable_service import ResearchDeliverableService as Svc


class _Finding:
    def __init__(self, headline):
        self.headline, self.detail, self.sources = headline, "", []


class _Current:
    def __init__(self, items):
        self.pricing_signals = items


def _alerts(previous_headlines, current_headlines):
    prev = {"pricing_signals": [{"headline": h} for h in previous_headlines]}
    cur = _Current([_Finding(h) for h in current_headlines])
    return Svc.diff_dossiers(prev, cur)


def test_a_moved_value_is_reported_as_a_confirmed_change():
    """The one thing here that is certainly a change at the company, and the reason the
    diff exists - a missed price rise is not recoverable."""
    alerts = _alerts(["Ahrefs Starter plan costs $29 per month"],
                     ["Ahrefs Starter plan costs $32 per month"])
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "changed"
    assert "$29" in alerts[0]["detail"]          # the previous value is shown
    assert "$32" in alerts[0]["headline"]


def test_a_moved_value_is_not_also_reported_as_new_and_gone():
    """Matched only on the exact headline, a price rise appeared twice: the old wording
    under Gone and the new one under New, with nothing connecting them."""
    kinds = [a["kind"] for a in _alerts(["Starter plan costs $29 per month"],
                                        ["Starter plan costs $32 per month"])]
    assert kinds == ["changed"]


def test_first_sighting_is_not_claimed_as_a_launch():
    """Site Explorer shipped over a decade ago and was announced as "New" because the
    previous run had not covered it."""
    alerts = _alerts([], ["Site Explorer tool available"])
    assert alerts[0]["kind"] == "new"
    assert "may be genuinely new" in alerts[0]["detail"]


def test_absence_is_not_claimed_as_removal():
    alerts = _alerts(["Ahrefs Lite plan costs $129 per month"], [])
    assert alerts[0]["kind"] == "removed"
    assert "this run did not find it" in alerts[0]["detail"]


def test_unchanged_facts_raise_nothing():
    assert _alerts(["Ahrefs indexes 170 trillion web pages"],
                   ["Ahrefs indexes 170 trillion web pages"]) == []


def test_confirmed_changes_are_listed_before_coverage_differences():
    alerts = _alerts(["Starter costs $29 per month", "Lite costs $129 per month"],
                     ["Starter costs $32 per month", "Brand new thing appeared"])
    assert alerts[0]["kind"] == "changed"


def test_the_backends_own_ai_summary_never_becomes_citable_evidence():
    """It has no URL and can be flatly wrong, yet the dossier cited it three times under an
    OFFICIAL badge at HIGH confidence, because source_type is set per search not per result.
    """
    from app.agents.marketing.research_engine import ResearchEngine

    out = {"query_used": "ahrefs acquisitions", "items": [
        {"title": "What is Ahrefs?", "url": "https://ahrefs.com/help", "content": "Real page."},
        {"title": "Unsourced AI summary of the query", "url": "",
         "content": "Ahrefs acquired URL Profiler in 2024.", "unsourced": True},
    ]}
    hits = ResearchEngine._hits_from_search_out(
        ResearchEngine.__new__(ResearchEngine), "q", out, source_type="web_official")

    assert len(hits) == 1
    assert hits[0].url == "https://ahrefs.com/help"
    assert not any("Unsourced" in (h.title or "") for h in hits)


def test_alert_header_separates_confirmed_changes_from_coverage_differences():
    """"12 changes since the last dossier" asserted twelve things happened; six were
    pricing facts this run simply did not reach."""
    from app.services.report_renderer import _alerts as render

    html = render([
        {"kind": "changed", "headline": "Starter costs $32", "section": "Pricing"},
        {"kind": "removed", "headline": "Lite costs $129", "section": "Pricing"},
        {"kind": "new", "headline": "Site Explorer", "section": "Product"},
    ])
    assert "1 confirmed change" in html
    assert "2 differences in what this run found" in html
    assert "First seen" in html and "Not found" in html
    assert ">New<" not in html and ">Gone<" not in html
