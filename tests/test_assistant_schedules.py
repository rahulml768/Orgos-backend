from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.scheduling.assistant_schedules import AssistantSchedules, next_reminder


def future():
    return (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()


class DB:
    def __init__(self, jobs=(), rows=None):
        self.jobs = list(jobs)
        self.rows = list(rows or [])
        self.calls = []
        self.filters = []
        self.patch = None
        self._selecting = False

    def table(self, name):
        assert name == "assistant_schedules"
        return self

    def select(self, *cols):
        self._selecting = True
        return self

    def order(self, *a, **k):
        return self

    def range(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def update(self, patch):
        self.patch = patch
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def neq(self, key, value):
        self.filters.append(("not_" + key, value))
        return self

    def execute(self):
        if self._selecting:
            self._selecting = False
            return SimpleNamespace(data=list(self.rows))
        return SimpleNamespace(data=[{"id": "job"}])

    def rpc(self, name, params):
        self.calls.append((name, params))
        if name == "claim_assistant_schedule":
            data = [self.jobs.pop(0)] if self.jobs else []
        elif name == "create_assistant_schedule":
            data = [{"id": "job"}]
        else:
            data = True
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))


def job(kind="reminder", **changes):
    return {"id": "job", "company_id": "co", "title": "Send proposal", "kind": kind,
            "due_at": "2026-09-17T10:00:00Z", "lease_token": "token", "failures": 0,
            "config": {"repeat": "once", "interval_hours": 24}, **changes}


def test_create_reminder_is_company_scoped_and_durable():
    db = DB()
    result = AssistantSchedules(db).manage("co", "reminder", {
        "action": "create", "title": "Send proposal", "due_at": future()})
    name, args = db.calls[0]
    assert name == "create_assistant_schedule"
    assert args["p_company_id"] == "co"
    assert args["p_config"]["repeat"] == "once"
    assert "in-app" in result["delivery"]


@pytest.mark.parametrize("change", [{"due_at": "2026-09-18"}, {"due_at": "2000-01-01T10:00:00Z"},
                                   {"repeat": "daily"}, {"repeat": "hourly"}])
def test_invalid_reminder_never_reaches_create(change):
    db = DB()
    with pytest.raises(ValueError):
        AssistantSchedules(db).manage("co", "reminder", {
            "action": "create", "title": "Call", "due_at": future(), **change})
    assert not db.calls


def test_cancel_and_snooze_invalidate_claim_and_scope_company():
    for action in ("cancel", "snooze"):
        db = DB()
        AssistantSchedules(db).manage("co", "reminder", {
            "action": action, "id": "job", "due_at": future()})
        assert ("company_id", "co") in db.filters
        assert ("id", "job") in db.filters
        assert ("kind", "reminder") in db.filters
        assert db.patch["lease_token"] is None
        assert "config" not in db.patch  # snooze preserves recurring anchor


def test_daily_recurrence_preserves_local_hour_across_dst():
    config = {"repeat": "daily", "timezone": "America/New_York", "anchor": "2026-03-07T09:00:00-05:00"}
    assert next_reminder(config, datetime(2026, 3, 7, 15, tzinfo=timezone.utc)) == "2026-03-08T13:00:00+00:00"


def test_late_worker_skips_missed_occurrences_without_burst():
    config = {"repeat": "weekly", "timezone": "UTC", "anchor": "2026-09-01T09:00:00Z"}
    assert next_reminder(config, datetime(2026, 9, 23, 10, tzinfo=timezone.utc)) == "2026-09-29T09:00:00+00:00"


def test_reminder_delivery_uses_atomic_finish_and_lease():
    db = DB([job()])
    assert AssistantSchedules(db).tick("reminder") == 1
    finish = next(args for name, args in db.calls if name == "finish_assistant_schedule")
    assert finish["p_company_id"] == "co" and finish["p_token"] == "token"
    assert finish["p_next"] is None
    assert "Send proposal" in finish["p_body"]


@pytest.mark.parametrize("previous,matched,notify", [({}, True, True), ({"matched": True}, True, False),
                                                     ({"matched": True}, False, False), ({"matched": False}, True, True)])
def test_watch_only_notifies_when_condition_becomes_true(monkeypatch, previous, matched, notify):
    db = DB([job("watch", last_result=previous)])
    monkeypatch.setattr(AssistantSchedules, "check_watch", lambda self, j: {
        "matched": matched, "summary": "Available", "url": "https://example.com", "quote": "Now available"})
    AssistantSchedules(db).tick("watch")
    finish = next(args for name, args in db.calls if name == "finish_assistant_schedule")
    assert bool(finish["p_body"]) is notify
    assert finish["p_result"]["matched"] is matched


def test_unknown_watch_evidence_retries_without_false_notification(monkeypatch):
    db = DB([job("watch")])
    def failed(*a):
        raise ValueError("No evidence")
    monkeypatch.setattr(AssistantSchedules, "check_watch", failed)
    AssistantSchedules(db).tick("watch")
    assert not any(name == "finish_assistant_schedule" for name, _ in db.calls)
    assert db.patch["failures"] == 1
    assert ("lease_token", "token") in db.filters
    assert ("company_id", "co") in db.filters


@pytest.mark.parametrize("quote,url,matched", [("invented quote", "https://example.com", True),
                                              ("The product is available today", "https://other.com", True),
                                              ("The product is available today", "https://example.com", None)])
def test_watch_rejects_unsupported_verdict(monkeypatch, quote, url, matched):
    import json
    from app.core import tavily_client
    from app.agents.ceo import agent
    monkeypatch.setattr(tavily_client, "web_search", lambda *a, **k: [
        {"url": "https://example.com", "content": "The product is available today"}])
    monkeypatch.setattr(agent, "_llm_call", lambda *a, **k: SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content=json.dumps({"matched": matched, "quote": quote,
                                                                   "url": url, "summary": "Available"}))) ]))
    with pytest.raises(ValueError):
        AssistantSchedules.check_watch(job("watch", config={"query": "product", "condition": "available",
                                                            "source_domain": "example.com"}))


def test_reserved_watch_tld_never_reaches_create():
    db = DB()
    with pytest.raises(ValueError, match="public source domain"):
        AssistantSchedules(db).manage("co", "watch", {
            "action": "create", "title": "Pigs fly", "query": "pigs fly",
            "condition": "pigs fly", "source_domain": "asdfasdf.invalid",
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=20)).isoformat(),
        })
    assert not db.calls


def test_overlapping_watch_returns_existing_without_create():
    existing = {"id": "old", "kind": "watch", "title": "Python 3.14", "status": "active",
                "config": {"query": "Python 3.14 release", "condition": "announced",
                           "source_domain": "python.org"}}
    db = DB(rows=[existing])
    result = AssistantSchedules(db).manage("co", "watch", {
        "action": "create", "title": "Python 3.14 again", "query": "Python 3.14 release",
        "condition": "3.14 is out", "source_domain": "python.org",
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
    })
    assert result["duplicate"] is True
    assert result["item"]["id"] == "old"
    assert not db.calls


def test_duplicate_reminder_title_returns_existing_without_create():
    existing = {"id": "old", "kind": "reminder", "title": "Send invoice", "status": "active",
                "due_at": future()}
    db = DB(rows=[existing])
    result = AssistantSchedules(db).manage("co", "reminder", {
        "action": "create", "title": "Send invoice", "due_at": future()})
    assert result["duplicate"] is True
    assert result["item"]["id"] == "old"
    assert not db.calls


def test_corrected_reminder_cancels_old_due_even_when_replacement_is_past():
    existing = {"id": "old", "kind": "reminder", "title": "Call", "status": "active",
                "due_at": future()}
    db = DB(rows=[existing])
    with pytest.raises(ValueError, match="future"):
        AssistantSchedules(db).manage("co", "reminder", {
            "action": "create", "title": "Call",
            "due_at": "2026-09-01T10:00:00+05:30",
        }, user_message="kal subah 8 baje yaad dila dena, wait nahi - 1 September 2026 ko 10am")
    assert db.patch["status"] == "cancelled"
    assert not db.calls


def test_discarded_due_is_not_saved_when_message_names_a_replacement_date():
    db = DB()
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
        hour=2, minute=30, second=0, microsecond=0).isoformat()
    with pytest.raises(ValueError, match="cancelled"):
        AssistantSchedules(db).manage("co", "reminder", {
            "action": "create", "title": "Call", "due_at": tomorrow,
        }, user_message="kal subah 8 baje yaad dila dena, wait nahi - 1 September 2026 ko 10am")
    assert not db.calls


def test_followup_correction_cancels_recent_reminder_even_with_a_new_title():
    recent = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    existing = {"id": "old", "kind": "reminder", "title": "LIVEBUG5F call reminder",
                "status": "active", "due_at": future(), "created_at": recent}
    db = DB(rows=[existing])
    # A date relative to today: the one written here originally (20 Sep 2026) has since
    # passed, and a past time is correctly refused before the correction is ever read.
    day = (datetime.now(timezone.utc) + timedelta(days=20)).date()
    result = AssistantSchedules(db).manage("co", "reminder", {
        "action": "create", "title": "LIVEBUG5 call",
        "due_at": f"{day.isoformat()}T10:00:00+05:30",
    }, user_message=f"wait nahi, {day.day} {day.strftime('%B %Y')} ko 10am kar do")
    assert db.patch["status"] == "cancelled"
    assert result["item"]["id"] == "job"
    assert db.calls


def test_near_past_relative_reminder_is_bumped_forward():
    db = DB()
    past = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    result = AssistantSchedules(db).manage("co", "reminder", {
        "action": "create", "title": "Water", "due_at": past})
    assert db.calls
    due = db.calls[0][1]["p_due"]
    assert datetime.fromisoformat(due.replace("Z", "+00:00")) > datetime.now(timezone.utc)


def test_cancel_reminder_by_unique_title_without_id():
    existing = {"id": "old", "kind": "reminder", "title": "LIVEBUG5 call", "status": "active",
                "due_at": future()}
    db = DB(rows=[existing])
    result = AssistantSchedules(db).manage("co", "reminder", {
        "action": "cancel", "title": "LIVEBUG5 call"})
    assert result["success"] is True
    assert db.patch["status"] == "cancelled"
