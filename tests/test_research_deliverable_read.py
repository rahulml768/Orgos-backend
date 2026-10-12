"""Verification reads full table cells, with bounded artifact input and output."""
import json

import pytest

import app.services.analytics.research_deliverable_service as mod
from app.services.analytics.research_deliverable_service import ResearchDeliverableService


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    report = tmp_path / "company" / "report"
    report.mkdir(parents=True)
    return report


def save_report(report, content, *, filename="report.html", summary=None):
    (report / filename).write_text(content, encoding="utf-8")
    (report / "manifest.json").write_text(json.dumps({
        "report_id": "report", "title": "Launch invitation", "report_type": "table",
        "files": [{"name": filename}], "summary_points": summary or [],
    }), encoding="utf-8")


def test_real_table_export_reads_complete_multiline_email_instead_of_chat_preview(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    body = ("Hello founder,\n\n" + " ".join(["Your team can read and review the prepared work."] * 15)
            + "\n\nOpen the actual invitation at https://example.com/launch.\nBest, The team")
    service = ResearchDeliverableService()
    manifest = service.write_table("company", agent_role="content_writer", title="Launch invitation",
                                   headers=["Subject", "Body"], rows=[["See the demo", body]])
    assert body[-60:] not in manifest["summary_points"][0]
    result = service.read("company", manifest["report_id"])
    assert body in result["content"]
    assert "\n\nOpen the actual invitation" in result["content"]
    assert not result.get("truncated")


def test_long_cell_is_available_to_mission_completion_review(storage, monkeypatch):
    from app.services.company.initiative_runner import what_was_delivered
    from app.services.outreach import public_contacts
    body = " ".join(["Full invitation introduction."] * 20) + "\n\nFINAL CTA: https://example.com/launch"
    save_report(storage, f"<table><tr><td>Email body</td><td>{body}</td></tr></table>",
                summary=["Email body: " + body[:180]])
    evidence = {}
    monkeypatch.setattr(public_contacts, "_ask", lambda system, user:
                        evidence.update(json.loads(user)) or {"delivered": "the_work", "missing": []})
    result = what_was_delivered({"company_id": "company", "title": "Prepare full invitation"},
                               {"sections": "Prepared the invitation.", "files": [{"report_id": "report"}]}, [])
    assert result["delivered"] == "the_work"
    assert body in evidence["readable_file_contents"][0]["content"]


@pytest.mark.parametrize("filename", ["report.html", "report.md", "report.csv"])
def test_large_readable_artifact_has_an_explicit_overall_text_bound(storage, filename):
    body = "Visible launch text " * (mod._READ_MAX_CHARS // 10)
    content = f"<table><tr><td>{body}</td></tr></table>" if filename.endswith("html") else body
    save_report(storage, content, filename=filename)
    result = ResearchDeliverableService().read("company", "report")
    assert 0 < len(result["content"]) <= mod._READ_MAX_CHARS
    assert result["truncated"] is True


def test_html_source_is_bounded_before_parsing_and_truncation_is_visible(storage, monkeypatch):
    monkeypatch.setattr(mod, "_READ_MAX_SOURCE_CHARS", 1024)
    save_report(storage, "<p>Readable prefix</p>" + " " * 1024 + "<p>Beyond source budget</p>")
    result = ResearchDeliverableService().read("company", "report")
    assert "Readable prefix" in result["content"] and "Beyond source budget" not in result["content"]
    assert result["truncated"] is True


def test_oversized_unclosed_script_is_not_returned_as_readable_work(storage, monkeypatch):
    monkeypatch.setattr(mod, "_READ_MAX_SOURCE_CHARS", 1024)
    save_report(storage, "<script>" + "private script content " * 200 + "</script><p>Beyond budget</p>")
    assert ResearchDeliverableService().read("company", "report") is None


def test_html_reader_omits_scripts_styles_and_decodes_text_without_losing_line_breaks(storage):
    save_report(storage, "<head><style>hidden CSS</style></head><script>hidden JS</script>"
                "<table><tr><td>Subject &amp; greeting</td><td>Hello,<br>Read the copy.<br>Thanks.</td></tr></table>")
    result = ResearchDeliverableService().read("company", "report")
    assert "hidden CSS" not in result["content"] and "hidden JS" not in result["content"]
    assert "Subject & greeting" in result["content"] and "Hello,\nRead the copy.\nThanks." in result["content"]


def test_short_summary_remains_available_when_its_artifact_cannot_be_read(storage):
    save_report(storage, "", summary=["Prepared an invitation for review."])
    (storage / "report.html").unlink()
    result = ResearchDeliverableService().read("company", "report")
    assert "Prepared an invitation for review." in result["content"]


def test_manifest_cannot_read_another_reports_file(storage):
    other = storage.parent / "other"
    other.mkdir()
    (other / "outside.md").write_text("Other report contents", encoding="utf-8")
    (storage / "manifest.json").write_text(json.dumps({
        "files": [{"name": "../other/outside.md"}],
    }), encoding="utf-8")
    assert ResearchDeliverableService().read("company", "report") is None
