"""Competitor dossier: what counts as a change, and what may be cited."""

import app.agents.marketing  # noqa: F401  - resolve the package before the service imports it
from app.services.analytics.research_deliverable_service import ResearchDeliverableService as Svc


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
    from app.services.analytics.report_renderer import _alerts as render

    html = render([
        {"kind": "changed", "headline": "Starter costs $32", "section": "Pricing"},
        {"kind": "removed", "headline": "Lite costs $129", "section": "Pricing"},
        {"kind": "new", "headline": "Site Explorer", "section": "Product"},
    ])
    assert "1 confirmed change" in html
    assert "2 differences in what this run found" in html
    assert "First seen" in html and "Not found" in html
    assert ">New<" not in html and ">Gone<" not in html


# ── The headline count and the page must agree ─────────────────────────────────

def _dossier_spec(**groups):
    from app.agents.marketing.schemas import CompetitorDossierReport, Finding

    def f(h):
        return Finding(headline=h, detail="", confidence="high", sources=[])

    report = CompetitorDossierReport(
        competitor="Ahrefs",
        **{k: [f(h) for h in v] for k, v in groups.items()},
    )
    return Svc()._report_to_spec("competitor_dossier", "Ahrefs Competitor Dossier", report)


def _stat(spec, label):
    return next(s["value"] for s in spec["stats"] if s["label"] == label)


def _rendered(spec):
    return sum(len(s.get("items") or []) for s in spec["sections"] if s.get("items"))


def test_every_rendered_section_is_counted_in_the_headline_number():
    """The stat listed nine groups while the page rendered thirteen - firmographics,
    opportunities, threats and moat were shown as findings and left out of the total, so
    the wider the dossier grew the further behind the headline number fell."""
    spec = _dossier_spec(
        overview=["Bootstrapped SEO tools company"],
        firmographics=["Indexes 170 trillion web pages"],
        opportunities=["SMB segment underserved"],
        threats=["Google expanding free tooling"],
        moat=["Crawler infrastructure at scale"],
    )
    assert _stat(spec, "Findings") == 5 == _rendered(spec)


def test_a_fact_filed_under_two_sections_is_shown_and_counted_once():
    """"Search visibility platform powered by a large web crawler" appeared verbatim under
    both Overview and Positioning, padding the count and making the reader check twice."""
    shared = "Search visibility platform powered by a large web crawler"
    spec = _dossier_spec(overview=[shared, "Bootstrapped, no external funding"],
                         positioning=[shared, "SEO-focused data analytics platform"])

    assert _stat(spec, "Findings") == 3 == _rendered(spec)
    heads = [i["label"] for s in spec["sections"] for i in (s.get("items") or [])]
    assert heads.count(shared) == 1
    # First section to claim it keeps it; the reworded sibling survives.
    overview = next(s for s in spec["sections"] if s["heading"] == "Overview")
    assert shared in [i["label"] for i in overview["items"]]
    assert any(s["heading"] == "Positioning" for s in spec["sections"])


def test_a_reworded_finding_is_not_treated_as_a_duplicate():
    spec = _dossier_spec(overview=["Go-to SEO tool for teams across the organization"],
                         positioning=["Positioned as the go-to SEO tool for teams"])
    assert _stat(spec, "Findings") == 2


def test_headline_count_tracks_the_page_for_any_shape_of_dossier():
    """The guarantee that matters: whatever the sections hold, the number on the strip is
    the number on the page."""
    for groups in (
        {"overview": ["a"]},
        {"overview": ["a", "b"], "moat": ["c"]},
        {"products": ["a"], "threats": ["a"], "findings": ["b"]},   # cross-section repeat
        {"overview": ["a"], "firmographics": ["b"], "opportunities": ["c"],
         "threats": ["d"], "moat": ["e"], "findings": ["f"]},
    ):
        spec = _dossier_spec(**groups)
        assert _stat(spec, "Findings") == _rendered(spec), groups


# ── Our own earlier report is not a source ─────────────────────────────────────

def _overview(sources, confidence="high"):
    from app.agents.marketing.schemas import parse_report
    report = parse_report("competitor_dossier", {"competitor": "Ahrefs", "overview": [
        {"headline": "Bootstrapped, no external funding",
         "confidence": confidence, "sources": sources}]})
    return report.overview[0]


def test_a_claim_resting_only_on_our_last_report_is_not_high_confidence():
    """The dossier cited itself as independent corroboration, so a claim we got wrong once
    came back confirmed - by us - at high confidence on every run after."""
    f = _overview([{"label": "Competitor dossier: Ahrefs", "origin": "prior_work"}])
    assert f.confidence.value == "medium"
    assert "not re-verified" in f.why_we_believe.lower()


def test_real_evidence_alongside_it_still_earns_high_confidence():
    """Prior work is not poison - it just cannot be the whole basis."""
    f = _overview([{"label": "Competitor dossier: Ahrefs", "origin": "prior_work"},
                   {"label": "About Ahrefs", "origin": "official", "url": "https://ahrefs.com/about"}])
    assert f.confidence.value == "high"


def test_official_evidence_is_untouched():
    f = _overview([{"label": "About Ahrefs", "origin": "official",
                    "url": "https://ahrefs.com/about"}])
    assert f.confidence.value == "high"
    assert "not re-verified" not in (f.why_we_believe or "").lower()


def test_prior_work_renders_as_our_own_report_not_as_third_party():
    from app.services.analytics.report_renderer import _ORIGIN

    assert _ORIGIN["prior_work"][0] == "Our earlier report"
    assert _ORIGIN["prior_work"][0] != _ORIGIN["third_party"][0]
