"""Research table + dossier deliverables must include HTML and Excel."""

from app.agents.marketing.schemas import parse_report
from app.services.analytics.research_deliverable_service import ResearchDeliverableService


def test_write_table_publishes_html_and_xlsx(tmp_path, monkeypatch):
    import app.services.analytics.research_deliverable_service as mod
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    svc = ResearchDeliverableService()
    manifest = svc.write_table(
        "co1", agent_role="research_analyst", title="SWOT - Acme",
        headers=["quadrant", "point"],
        rows=[["Strengths", "Fast shipping"], ["Weaknesses", "Thin brand"]],
    )
    names = {f["name"] for f in manifest["files"]}
    assert any(n.endswith(".html") for n in names), f"no HTML: {names}"
    assert any(n.endswith((".xlsx", ".csv")) for n in names), f"no spreadsheet: {names}"
    assert manifest.get("primary_html")
    assert (tmp_path / "co1" / manifest["report_id"] / manifest["primary_html"]).exists()


def test_dossier_publish_has_html_and_findings_xlsx(tmp_path, monkeypatch):
    import app.services.analytics.research_deliverable_service as mod
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    report = parse_report("competitor_dossier", {
        "competitor": "Ahrefs",
        "findings": [{"headline": "Largest live backlink index", "detail": "from docs"}],
        "pricing_signals": [{"headline": "Starter is $29/mo"}],
    })
    manifest = ResearchDeliverableService().publish(
        "co1", department_id=None, agent_role="research_analyst",
        report_type="competitor_dossier", title="Ahrefs Dossier", report=report,
    )
    names = {f["name"] for f in manifest["files"]}
    assert any(n.endswith(".html") for n in names), f"no HTML: {names}"
    assert any(n.endswith((".xlsx", ".csv")) for n in names), f"no spreadsheet: {names}"
    assert manifest.get("primary_html")
    assert any(f["name"].endswith((".xlsx", ".csv")) for f in manifest["files"])
