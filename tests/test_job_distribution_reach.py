"""Reaching people beyond the careers page, without misleading anyone about how.

Three features share one failure mode: reporting that something reached people when it did
not. A LinkedIn "job post" that is really a page share, an alert that quietly went to
somebody who asked to be forgotten, a roster that fills in a salary nobody recorded - each
one is believed, and each one is only found out later by the person it was wrong about.
"""

import asyncio
import io

from openpyxl import load_workbook

from app.services.distribution.base import JobPost
from app.services.distribution.linkedin import LinkedInPageAdapter
from app.services.hiring.talent_pool_alerts import TalentPoolAlerts
from app.services.team_report_service import COLUMNS, TeamReportService


def _post(**over):
    base = dict(slug="content-writer", title="Content Writer", description="Own the blog.",
                url="https://agentra.live/careers/acme/content-writer",
                company_name="Acme", company_slug="acme", location="Remote India",
                employment_type="Full-time", team="Marketing")
    base.update(over)
    return JobPost(**base)


# ── LinkedIn: a page post, and honest about it ───────────────────────────────

class _Integrations:
    def __init__(self, config=None):
        self.config = config

    def get_by_company_and_provider(self, company_id, provider):
        return {"config": self.config} if self.config is not None else None


def test_a_page_must_be_chosen_before_anything_is_posted():
    """An account can administer several pages, and posting a job to the wrong one is not
    recoverable by editing - it has already reached the wrong followers."""
    adapter = LinkedInPageAdapter(_Integrations({}))
    assert adapter.organization_urn("co1") is None
    assert adapter.publish("co1", _post()).state == "skipped"


def test_a_bare_page_id_becomes_a_proper_urn():
    adapter = LinkedInPageAdapter(_Integrations({"organization_id": "12345"}))
    assert adapter.organization_urn("co1") == "urn:li:organization:12345"


def test_the_post_never_invents_pay_or_urgency():
    text = LinkedInPageAdapter.compose(_post())
    assert "Content Writer" in text and "Remote India" in text
    assert "agentra.live/careers" in text
    for invented in ("competitive", "salary", "urgent", "immediately"):
        assert invented not in text.lower()


def test_a_stated_salary_is_carried_through_unchanged():
    assert "8-12 LPA" in LinkedInPageAdapter.compose(_post(salary="8-12 LPA"))


def test_taking_the_role_down_does_not_claim_to_unpost():
    """A share that has been live has been seen. Reporting a clean withdrawal would be
    describing something nobody performed."""
    out = LinkedInPageAdapter(_Integrations({"organization_id": "1"})).withdraw("co1", _post())
    assert out.state == "manual"
    assert "still up" in out.detail


# ── The talent pool: who is reachable, and who is not ────────────────────────

class _Cands:
    def __init__(self, rows):
        self.rows = rows
        self.patched = []

    def list_for_company(self, company_id, limit=5000):
        return list(self.rows)

    def get_by_id(self, cid):
        return next((dict(r) for r in self.rows if r.get("id") == cid), None)

    def patch(self, cid, data):
        self.patched.append((cid, data))
        for r in self.rows:
            if r.get("id") == cid:
                r.update(data)
        return dict(next(r for r in self.rows if r.get("id") == cid))


def _cand(cid, **over):
    row = {"id": cid, "requisition_id": "old-req", "stage": "rejected", "name": f"P{cid}",
           "profile": {"email": f"{cid}@example.com"}, "scorecard": {}}
    row.update(over)
    return row


def _alerts(rows):
    return TalentPoolAlerts(cands=_Cands(rows), reqs=None)


def test_a_rejected_applicant_is_exactly_who_this_is_for():
    found = _alerts([_cand("a")]).audience("co1", "new-req")
    assert [r["candidate_id"] for r in found["recipients"]] == ["a"]


def test_somebody_who_asked_to_be_erased_is_not_an_address():
    rows = [_cand("a", name="[erased]", profile={"email": "a@example.com", "erased": {}})]
    found = _alerts(rows).audience("co1", "new-req")
    assert found["recipients"] == []
    assert found["skipped"]["erased"] == 1


def test_nobody_mid_process_is_put_on_a_mailing_list():
    """They should hear from their interviewer, not from a broadcast."""
    rows = [_cand("a", stage="interviewed"), _cand("b", stage="offer")]
    found = _alerts(rows).audience("co1", "new-req")
    assert found["recipients"] == []
    assert found["skipped"]["mid_process"] == 2


def test_people_already_on_this_role_are_not_told_about_it():
    rows = [_cand("a", requisition_id="new-req")]
    found = _alerts(rows).audience("co1", "new-req")
    assert found["recipients"] == []
    assert found["skipped"]["this_role"] == 1


def test_nobody_is_told_about_the_same_role_twice():
    rows = [_cand("a", scorecard={"role_alerts": {"new-req": {"at": "2026-08-01"}}})]
    found = _alerts(rows).audience("co1", "new-req")
    assert found["recipients"] == []
    assert found["skipped"]["already_told"] == 1


def test_one_address_is_one_person_however_many_times_they_applied():
    rows = [_cand("a"), _cand("b", profile={"email": "a@example.com"})]
    assert len(_alerts(rows).audience("co1", "new-req")["recipients"]) == 1


def test_an_opt_out_is_permanent():
    rows = [_cand("a", profile={"email": "a@example.com", "no_job_alerts": True})]
    found = _alerts(rows).audience("co1", "new-req")
    assert found["recipients"] == []
    assert found["skipped"]["opted_out"] == 1


def test_an_unpublished_role_is_never_announced():
    """A link to something a stranger cannot open is worse than no email at all."""
    svc = TalentPoolAlerts(cands=_Cands([]), reqs=None)
    svc._reqs = type("R", (), {"get_by_id": staticmethod(
        lambda rid: {"id": rid, "company_id": "co1", "published_at": None})})()
    assert svc.send("co1", "new-req")["code"] == "NOT_PUBLISHED"


# ── The roster: blanks are blanks ────────────────────────────────────────────

def test_a_field_nobody_recorded_stays_empty_in_the_sheet():
    """Blank means nobody told us. A spreadsheet that guesses a salary is one somebody
    forwards to an accountant."""
    rows = [{"Name": "Sam", "Kind": "Person (workspace)", "Role": "Admin", "Team": "",
             "Location": "", "Experience": "", "Compensation": "", "Start date": "2026-08-01",
             "Email": "sam@x.com", "Status": "active", "is_new": False}]
    ws = load_workbook(io.BytesIO(TeamReportService().workbook(rows))).active

    assert [c.value for c in ws[1]] == COLUMNS
    values = {COLUMNS[i]: c.value for i, c in enumerate(ws[2])}
    # An empty cell reads back as None, which is the point: nothing was written there.
    # What matters is that it is not a zero, a dash, or an estimate.
    assert values["Compensation"] in (None, "")
    assert values["Location"] in (None, "")


def test_this_weeks_arrivals_are_highlighted_in_place():
    rows = [
        {"Name": "New", "Kind": "Person (hired)", "is_new": True},
        {"Name": "Old", "Kind": "AI agent", "is_new": False},
    ]
    data = TeamReportService().workbook(rows)
    ws = load_workbook(io.BytesIO(data)).active

    assert ws[2][0].fill.fgColor.rgb.endswith("FFF4E4")     # amber on the new row
    assert not ws[3][0].fill.fgColor.rgb.endswith("FFF4E4")
    # One sheet, not two: "what changed" and "who do we have" are the same person on
    # different days, and splitting the file makes them open both.
    assert load_workbook(io.BytesIO(data)).sheetnames == ["Team"]


def test_an_empty_workspace_gets_no_email_rather_than_an_empty_sheet(monkeypatch):
    svc = TeamReportService()
    monkeypatch.setattr(svc, "rows", lambda company_id, since=None: [])
    monkeypatch.setattr(TeamReportService, "_owner_email", staticmethod(lambda c: "a@b.com"))
    out = asyncio.run(svc.send_weekly("co1", company={"name": "Acme"}))
    assert out["sent"] is False and "no team" in out["reason"]


def test_a_marker_we_cannot_read_stops_the_send_rather_than_repeating_it(monkeypatch):
    """The heartbeat runs every thirty minutes. A marker that fails open is a roster
    emailed every thirty minutes."""
    def boom(self, company_id, kind, limit=1):
        raise RuntimeError("memory down")

    monkeypatch.setattr(
        "app.repositories.memory_repository.MemoryRepository.get_by_type", boom)
    assert TeamReportService()._already_sent_this_week("co1") is True
