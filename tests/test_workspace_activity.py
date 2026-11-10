"""The Activity feed merges what the workspace already records, newest first."""

from datetime import datetime, timezone

from app.services.company.workspace_activity import build_feed

DEPTS = {"d1": "Marketing"}
PEOPLE = {"u1": "Rahul Mittal"}


def feed(**kw):
    base = dict(tasks=[], approvals=[], invitations=[], audit=[], departments=DEPTS, people=PEOPLE, limit=50)
    return build_feed(**{**base, **kw})


def test_sources_merge_newest_first():
    events = feed(
        tasks=[{"id": "t1", "title": "Write post", "created_by": "Blake", "department_id": "d1",
                "created_at": "2026-11-10T10:00:00+00:00", "updated_at": "2026-11-10T10:00:00+00:00"}],
        approvals=[{"id": "a1", "title": "Send email", "created_by": "Cody", "status": "approved",
                    "reviewed_by": "u1", "created_at": "2026-11-10T11:00:00+00:00",
                    "reviewed_at": "2026-11-10T12:00:00+00:00"}],
        invitations=[{"id": "i1", "email": "x@y.com", "invited_by": "u1", "created_at": "2026-11-09T09:00:00+00:00"}],
    )
    assert [e["id"] for e in events] == ["appr-a1-dec", "appr-a1-new", "task-t1-new", "inv-i1-new"]
    assert events[0]["actor"] == "Rahul Mittal" and events[0]["verb"] == "approved"
    assert events[2]["department"] == "Marketing"


def test_a_status_change_is_its_own_event_but_an_untouched_task_is_not():
    task = {"id": "t1", "title": "Write post", "created_by": "Blake", "assigned_to": "Blake", "status": "done",
            "created_at": "2026-11-10T10:00:00+00:00"}
    untouched = feed(tasks=[{**task, "updated_at": "2026-11-10T10:00:20+00:00"}])
    assert [e["id"] for e in untouched] == ["task-t1-new"]
    changed = feed(tasks=[{**task, "updated_at": "2026-11-10T13:00:00+00:00"}])
    assert changed[0]["id"] == "task-t1-upd" and changed[0]["to"] == "done"


def test_pending_approvals_report_no_decision():
    events = feed(approvals=[{"id": "a1", "title": "x", "status": "pending", "reviewed_at": None,
                              "created_at": "2026-11-10T11:00:00+00:00"}])
    assert [e["id"] for e in events] == ["appr-a1-new"]


def test_paging_by_cutoff_and_limit():
    rows = [{"id": f"a{i}", "title": "x", "status": "pending", "created_at": f"2026-11-10T0{i}:00:00+00:00"}
            for i in range(1, 6)]
    cutoff = datetime(2026, 11, 10, 4, 0, tzinfo=timezone.utc)
    events = feed(approvals=rows, before=cutoff, limit=2)
    assert [e["id"] for e in events] == ["appr-a3-new", "appr-a2-new"]


def test_rows_without_a_usable_time_are_skipped():
    assert feed(approvals=[{"id": "a1", "title": "x", "status": "pending", "created_at": "not a time"}]) == []
