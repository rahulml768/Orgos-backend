"""Completion reads tenant-owned artifacts instead of relying only on their filenames."""
import json

from app.services.company.initiative_runner import what_was_delivered


def test_delivery_review_reads_report_once_for_multiple_export_formats(monkeypatch):
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    from app.services.outreach import public_contacts
    reads, seen = [], {}
    def read(self, company_id, report_id):
        reads.append((company_id, report_id))
        return {"title": "Market brief", "content": "Only Lindy was reviewed; other rivals are missing."}
    monkeypatch.setattr(ResearchDeliverableService, "read", read)
    monkeypatch.setattr(public_contacts, "_ask", lambda system, user: seen.update(
        context=json.loads(user)) or {"delivered": "part", "missing": ["Other rivals"]})
    result = what_was_delivered({"company_id": "tenant", "title": "Compare three rivals"},
        {"sections": "The brief is ready", "files": [
            {"report_id": "report", "name": "report.md"},
            {"report_id": "report", "name": "report.html"}]}, [])
    assert result["delivered"] == "part"
    assert reads == [("tenant", "report")]
    assert "other rivals are missing" in seen["context"]["readable_file_contents"][0]["content"]


def test_unavailable_artifact_does_not_discard_employee_reply(monkeypatch):
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    from app.services.outreach import public_contacts
    seen = {}
    monkeypatch.setattr(ResearchDeliverableService, "read", lambda *a: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(public_contacts, "_ask", lambda system, user: seen.update(
        context=json.loads(user)) or {"delivered": "the_work", "missing": []})
    what_was_delivered({"company_id": "tenant"}, {"sections": "The actual written brief",
        "files": [{"report_id": "report", "name": "report.md"}]}, [])
    assert seen["context"]["the_team_wrote"] == "The actual written brief"
    assert seen["context"]["readable_file_contents"] == []
