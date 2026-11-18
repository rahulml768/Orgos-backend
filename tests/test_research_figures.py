"""A research finding's figures are in what it cites, at their scale; a finding with no detail quotes its
source; a delegated deliverable is stored whole."""

from app.agents.marketing.research_engine import EvidenceHit, ResearchEngine
from app.services.content.figures import figures, unsupported


def test_figures_are_read_with_their_scale_and_years_and_small_counts_are_not_claims():
    assert [(f.raw, f.value) for f in figures("raised $2.5 trillion, then INR 1,50,000 and 12.5% of 448 staff")] == [
        ("$2.5 trillion", 2.5e12), ("INR 1,50,000", 150000.0), ("12.5%", 12.5), ("448", 448.0)]
    assert figures("3 pillars launched in 2024, 5 m away") == []
    assert unsupported("Raised $2.5 trillion", "Total funding amount $2.5M") == ["$2.5 trillion"]
    assert unsupported("Spend rose to $4.8 billion", "spend was $4,750 million") == []
    assert unsupported("Revenue fell 3%", "revenue fell 2%") == ["3%"]


def plan(report_type):
    return type("Plan", (), {"report_type": report_type, "title": "T", "context": {}, "constraints": []})()


def test_a_finding_whose_figure_its_source_does_not_state_goes_to_the_gaps_and_out_of_the_summary():
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    hits = [EvidenceHit("funding", "q", "web", "Brand A. Total Funding Amount $2.5M. Series A.",
                        "https://www.directory.example/brand-a/", "Brand A"),
            EvidenceHit("funding", "q", "web", "Brand B raised $185 million in a Series D round.",
                        "https://news.example/brand-b", "Brand B")]
    data = {"findings": [
        {"headline": "Brand A has raised $2.5 trillion in total funding",
         "sources": [{"label": "Brand A", "url": "https://directory.example/brand-a"}]},
        {"headline": "Brand B raised $185 million in a Series D round",
         "sources": [{"label": "Brand B", "url": "https://news.example/brand-b"}]},
        {"headline": "Brand C has 900 stores", "sources": []}],
        "executive_summary": ["Brand A leads with $2.5 trillion raised.", "Brand B raised $185 million."],
        "gaps": ["No pricing found."]}
    out = engine._hold_figures_to_sources(plan("research_brief"), data, hits)
    assert [f["headline"] for f in out["findings"]] == ["Brand B raised $185 million in a Series D round"]
    assert out["executive_summary"] == ["Brand B raised $185 million."]
    assert out["gaps"][0] == "No pricing found."
    assert any("Not confirmed: Brand A has raised $2.5 trillion" in g and "$2.5 trillion" in g for g in out["gaps"])
    assert any("Brand C has 900 stores" in g for g in out["gaps"])


def test_every_evidence_field_of_a_dossier_is_held_to_its_sources():
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    hits = [EvidenceHit("firm", "q", "web", "The company has 120 employees.", "https://rival.example/about", "About")]
    data = {"firmographics": [
        {"headline": "Headcount is 120", "sources": [{"url": "https://rival.example/about"}]},
        {"headline": "Revenue is $40 million", "sources": [{"url": "https://rival.example/about"}]}],
        "strengths": ["Large team of 5,000 engineers", "Lean team"]}
    out = engine._hold_figures_to_sources(plan("competitor_dossier"), data, hits)
    assert [f["headline"] for f in out["firmographics"]] == ["Headcount is 120"]
    assert out["strengths"] == ["Lean team"]


def test_a_finding_with_no_detail_quotes_its_source():
    data = {"findings": [{"headline": "Brand D builds on three pillars", "detail": "",
                          "sources": [{"label": "Brand D annual report", "excerpt": " Innovation,  archive and franchises "}]},
                         {"headline": "No source, no detail", "sources": []}]}
    out = ResearchEngine._fill_details(data)
    assert out["findings"][0]["detail"] == 'Brand D annual report: "Innovation, archive and franchises"'
    assert out["findings"][1].get("detail", "") == ""


def test_a_delegated_deliverable_is_kept_whole_and_cut_only_past_the_limit_at_a_paragraph():
    from app.agents.ceo import delegation
    table = "| # | Platform |\n|---|---|\n" + "".join(f"| {i} | Platform {i} |\n" for i in range(1, 400))
    assert delegation._whole_deliverable(table + "\n**Confidence levels** - all high confidence.").endswith(
        "all high confidence.")
    huge = ("A paragraph of the report. " * 40 + "\n\n") * 80
    cut = delegation._whole_deliverable(huge)
    assert len(cut) <= delegation._DELIVERABLE_CHARS + 2 and cut.endswith("report.\n\n…")


def test_research_that_read_nothing_publishes_nothing_and_says_why(monkeypatch):
    from types import SimpleNamespace
    from app.agents.marketing.research_analyst import ResearchAnalyst
    import app.core.tavily_client as tavily
    a = ResearchAnalyst.__new__(ResearchAnalyst)
    a._artifacts, a.company_id = [], "co"
    published = []
    a._engine = SimpleNamespace(investigate=lambda *x: SimpleNamespace(evidence=[], report=None,
                                                                       plan=SimpleNamespace(title="T")))
    a._deliverables = SimpleNamespace(publish=lambda *x, **k: published.append(1))
    monkeypatch.setattr(tavily, "unavailable_reason", lambda within_s=0: "Web search is unavailable right now.")
    result, action = a._run_and_publish("research_brief", "Shoe brands", {})
    assert not published and not a._artifacts
    assert result["error"] == "Web search is unavailable right now." and action["type"] == "error"
