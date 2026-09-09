"""Research report models must accept the shapes an LLM actually returns.

These models validate synthesis output, so a strict schema is not a safety feature - it is
a failure mode. parse_report() raising means the whole research tool fails, and the agent
then answers the founder from its own training data: a competitor dossier came back with
invented pricing, invented headcount and no files attached, which reads exactly like real
research. Every case below made the tool fail before it was made tolerant.
"""

import pytest

from app.agents.marketing.schemas import parse_report


@pytest.mark.parametrize("payload", [
    pytest.param({"competitor": "A", "positioning": ["Premium platform"]}, id="plain-string-list"),
    pytest.param({"competitor": "A", "positioning": "Premium platform"}, id="bare-string"),
    pytest.param({"competitor": "A", "positioning": [{"headline": "Premium"}]}, id="finding-without-detail"),
    pytest.param({"competitor": "A", "positioning": None, "channels": None}, id="nulls"),
    pytest.param({"competitor": "A", "positioning": [
        {"headline": "P", "sources": ["https://ahrefs.com"]}]}, id="source-as-url-string"),
    pytest.param({"competitor": "A", "positioning": [
        {"headline": "P", "sources": [{"label": "x", "url": "https://x.com"}]}]}, id="source-without-source_type"),
])
def test_dossier_accepts_loose_llm_shapes(payload):
    parse_report("competitor_dossier", payload)


def test_other_report_types_accept_loose_shapes():
    parse_report("research_brief", {"title": "T", "executive_summary": "one line",
                                     "findings": ["a finding"]})
    parse_report("claim_verdict", {"claim": "C"})
    parse_report("comparison_matrix", {"title": "T", "rows": {"option": "HubSpot"},
                                        "criteria": "price"})


def test_coercion_keeps_the_content():
    """Tolerance must not quietly drop what the model said."""
    r = parse_report("competitor_dossier", {"competitor": "A", "positioning": ["Premium platform"]})
    assert r.positioning[0].headline == "Premium platform"

    r = parse_report("competitor_dossier", {"competitor": "A", "positioning": [
        {"headline": "P", "sources": ["https://x.com"]}]})
    src = r.positioning[0].sources[0]
    assert src.url == "https://x.com" and src.label == "https://x.com"


def test_fully_formed_report_still_parses():
    """The rich shape the synthesis prompt asks for must be unaffected by the coercion."""
    r = parse_report("competitor_dossier", {
        "competitor": "Ahrefs",
        "positioning": [{
            "headline": "Premium platform", "detail": "d", "confidence": "high",
            "why_we_believe": "stated on their About page",
            "sources": [{"label": "ahrefs.com", "url": "https://ahrefs.com",
                         "source_type": "web", "origin": "official"}],
            "conflicting_sources": [{"label": "G2", "url": "https://g2.com"}],
            "conflict_note": "older review disagrees",
        }],
        "channels": ["SEO content"],
    })
    f = r.positioning[0]
    assert f.confidence.value == "high"
    assert f.sources[0].origin.value == "official"
    assert f.conflicting_sources[0].label == "G2"
    assert f.why_we_believe.startswith("stated")


def test_timeline_extra_why_field_does_not_fail_the_dossier():
    """Live: synthesis put why_we_believe on a timeline row; the whole research tool died."""
    r = parse_report("competitor_dossier", {
        "competitor": "Ahrefs",
        "timeline": [{
            "period": "2024",
            "event": "Launched AI features",
            "why_we_believe": "stated on their blog",
            "sources": [{"label": "blog", "url": "https://ahrefs.com/blog",
                         "origin": "official"}],
        }],
    })
    assert r.timeline[0].event.startswith("Launched")
    assert not hasattr(r.timeline[0], "why_we_believe") or "why_we_believe" not in type(
        r.timeline[0]).model_fields


def test_prior_work_demote_does_not_crash_on_timeline_events():
    parse_report("competitor_dossier", {
        "competitor": "Ahrefs",
        "timeline": [{
            "period": "2024",
            "event": "Raised a round",
            "sources": [{"label": "prior", "origin": "prior_work"}],
        }],
    })
