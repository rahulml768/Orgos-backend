"""Elliot's scheduled sends carry the email itself and a real send time."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.agents.marketing.email_marketing_manager import EmailMarketingManager


def _elliot(monkeypatch, captured):
    e = EmailMarketingManager.__new__(EmailMarketingManager)
    e.company_id, e.node = "c1", {"name": "Elliot"}
    e._auto_save = lambda *a, **k: None
    monkeypatch.setattr(EmailMarketingManager, "_dept_id", "d1", raising=False)
    monkeypatch.setattr(EmailMarketingManager, "_company_tz", lambda self: ZoneInfo("Asia/Kolkata"))

    from app.services.workflow import approval_service

    class FakeApprovals:
        def request_approval(self, **kw):
            captured.update(kw)
            return {"id": "a1"}

    monkeypatch.setattr(approval_service, "ApprovalService", FakeApprovals)
    return e


BASE = {"campaign_name": "Welcome 1", "segment": "New Signups", "subject_line": "Welcome"}


def test_no_body_is_refused(monkeypatch):
    got = {}
    out, _ = _elliot(monkeypatch, got)._schedule_email_send(dict(BASE))
    assert not got and "body" in str(out).lower()


def test_past_send_time_is_refused(monkeypatch):
    got = {}
    past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    out, _ = _elliot(monkeypatch, got)._schedule_email_send({**BASE, "body": "Hi", "send_at": past})
    assert not got and "past" in str(out)


class _Many:
    def __init__(self):
        self.calls = []

    def request_approval(self, **kw):
        self.calls.append(kw)
        return {"id": f"a{len(self.calls)}"}


def _future(days):
    return (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=days)).replace(
        hour=10, minute=0, second=0, microsecond=0).isoformat()


def test_a_sequence_queues_every_email(monkeypatch):
    e = _elliot(monkeypatch, {})
    many = _Many()
    from app.services.workflow import approval_service
    monkeypatch.setattr(approval_service, "ApprovalService", lambda: many)
    out, _ = e._schedule_email_send({
        "campaign_name": "Welcome", "segment": "New Signups",
        "emails": [{"subject_line": f"S{i}", "body": f"B{i}", "send_at": _future(i + 1)}
                   for i in range(3)]})
    assert len(many.calls) == 3 and len(out["queued"]) == 3
    assert [c["payload"]["body"] for c in many.calls] == ["B0", "B1", "B2"]


def test_one_bad_email_queues_none(monkeypatch):
    e = _elliot(monkeypatch, {})
    many = _Many()
    from app.services.workflow import approval_service
    monkeypatch.setattr(approval_service, "ApprovalService", lambda: many)
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    out, _ = e._schedule_email_send({
        "campaign_name": "Welcome", "segment": "New Signups",
        "emails": [{"subject_line": "S1", "body": "B1", "send_at": _future(1)},
                   {"subject_line": "S2", "body": "B2", "send_at": past}]})
    assert not many.calls and "nothing was queued" in out["error"]


def test_card_shows_the_real_weekday_and_the_body(monkeypatch):
    got = {}
    when = (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=5)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    out, _ = _elliot(monkeypatch, got)._schedule_email_send(
        {**BASE, "body": "Hello there", "send_at": when.isoformat()})
    p = got["payload"]
    assert p["body"] == "Hello there"
    assert p["send_at_label"].startswith(when.strftime("%A %d %B %Y, 10:00 AM"))
    assert out["send_at"] == p["send_at_label"]
