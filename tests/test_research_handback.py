"""The report file is the deliverable - the chat reply must not retell it.

_run_and_publish used to hand the model the ENTIRE structured report plus "use the summary
and structured data above in your deliverable". The model duly rewrote the whole dossier
into chat, padding the real findings out with training knowledge: a reply claimed Ahrefs
Standard costs $99 and the backlink index is 15 billion links, while the published file
said something else. Only verbatim, schema-validated lines may reach the model.
"""

import types

from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.research_engine import InvestigationPlan, InvestigationResult
from app.agents.marketing.schemas import parse_report

REPORT = parse_report("competitor_dossier", {
    "competitor": "Ahrefs",
    "pricing_signals": [{"headline": "Starter is $29/mo", "detail": "from the pricing page"}],
    "strengths": [{"headline": "Largest live backlink index"}],
})
PLAN = InvestigationPlan(title="Ahrefs Competitor Dossier",
                         report_type="competitor_dossier", angles=[])
MANIFEST = {
    "report_id": "r1",
    "primary_html": "ahrefs-competitor-dossier.html",
    "summary_points": ["Starter is $29/mo", "Largest live backlink index"],
    "files": [{"name": "ahrefs-competitor-dossier.html"}, {"name": "report.md"}],
}


def _stub(manifest=None):
    manifest = manifest if manifest is not None else MANIFEST
    return types.SimpleNamespace(
        ROLE="research_analyst", company_id="c1", _dept_id="d1", _artifacts=[],
        _engine=types.SimpleNamespace(investigate=lambda *a, **k: InvestigationResult(
            plan=PLAN, evidence=[1, 2, 3], report=REPORT,
            report_type="competitor_dossier", raw_synthesis={})),
        _deliverables=types.SimpleNamespace(publish=lambda *a, **k: manifest),
        _save_research_memory=lambda *a, **k: None,
        # Bound by hand: the stub is a SimpleNamespace, so an unbound method would be
        # called without its self and the real fallback path would never be exercised.
        _executive_summary=lambda report, report_type: ResearchAnalyst._executive_summary(
            None, report, report_type),
    )


def _run(stub):
    return ResearchAnalyst._run_and_publish(stub, "competitor_dossier", "intent", {})


def test_full_report_is_not_handed_to_the_model():
    """The raw material for a re-narration must not be in the tool result at all."""
    out, _ = _run(_stub())
    assert "structured" not in out
    # Detail prose lives in the file only; handing it over invites expansion in chat.
    assert "from the pricing page" not in str(out)


def test_only_verbatim_points_are_handed_back():
    out, _ = _run(_stub())
    assert out["headline_points"] == MANIFEST["summary_points"]


def test_instruction_forbids_retelling_and_names_the_file():
    out, _ = _run(_stub())
    instruction = out["instruction"].lower()
    assert "ahrefs-competitor-dossier.html" in out["instruction"]
    assert "do not reproduce the report in chat" in instruction
    assert "inventing" in instruction


def test_points_fall_back_to_the_report_when_the_manifest_has_none():
    """Never hand back an empty summary - fall back to verbatim report headlines."""
    out, _ = _run(_stub({**MANIFEST, "summary_points": []}))
    assert out["headline_points"], "expected a verbatim fallback"
    assert "Largest live backlink index" in " ".join(out["headline_points"])


def test_failure_tells_the_model_not_to_write_the_report():
    stub = _stub()
    stub._engine = types.SimpleNamespace(
        investigate=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tavily down")))
    out, action = _run(stub)
    assert action["type"] == "error"
    assert "do not write the report" in out["instruction"].lower()


def test_the_published_manifest_is_recorded_as_an_artifact():
    """The files must reach the UI even though the reply no longer contains the report."""
    stub = _stub()
    out, action = _run(stub)
    assert stub._artifacts == [MANIFEST]
    assert action["files"] == ["ahrefs-competitor-dossier.html", "report.md"]
    assert out["artifacts"] == MANIFEST["files"]
