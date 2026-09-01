"""Overdue human_task handling: assignee gets an email reminder (with an
auto-generated AI draft if none exists yet), and - on the very first reminder
- the company owner is alerted too, so a workflow never sits silently stuck
on one unresponsive teammate."""

from datetime import datetime, timedelta, timezone

from app.services.company.monitoring_service import MonitoringService


class _FakeTaskRepo:
    def __init__(self, tasks):
        self._tasks = {t["id"]: dict(t) for t in tasks}

    def get_by_company(self, company_id):
        return list(self._tasks.values())

    def get_open_assigned_tasks(self, company_id, limit=500):
        """Open tasks with an owner - workflow-created or not.

        The reminder pass used to read `get_open_workflow_tasks`, so a task Alex raised
        during his own review could be a month overdue with nobody ever told. This fake
        lagged that change: `_remind_overdue_human_tasks` swallows a missing repo method
        as "no tasks", so the test read as a passing zero rather than a broken call.
        """
        return [t for t in self._tasks.values()
                if t.get("status") in ("pending", "in_progress") and t.get("assigned_to")]

    def update(self, task_id, company_id, data):
        self._tasks[task_id].update(data)
        return dict(self._tasks[task_id])


class _FakeAuthorityRepo:
    def __init__(self, roster):
        self._roster = roster

    def list_for_company(self, company_id):
        return self._roster


class _FakeCompanyRepo:
    class _Table:
        def select(self, *a, **k):
            return self

        def eq(self, *a, **k):
            return self

        def limit(self, *a, **k):
            return self

        def execute(self):
            class _Result:
                data = [{"email": "owner@example.com"}]
            return _Result()

    def find_one(self, id=None):
        return {"id": id, "owner_id": "owner-1"}

    @property
    def _db(self):
        return self

    def table(self, name):
        return self._Table()


def _make_service(tasks, roster):
    svc = MonitoringService()
    svc._tasks = _FakeTaskRepo(tasks)
    svc._authorities = _FakeAuthorityRepo(roster)
    svc._companies = _FakeCompanyRepo()
    return svc


def _base_task(**overrides):
    task = {
        "id": "task-1",
        "title": "Write field report",
        "status": "pending",
        "workflow_run_id": "run-1",
        "assigned_to": "user-jordan",
        "is_overdue": True,
        "due_date": "2020-01-01",
        "created_at": (datetime.now(timezone.utc) - timedelta(days=5)).isoformat(),
        "used_ai_assistance": False,
        "last_reminded_at": None,
    }
    task.update(overrides)
    return task


def test_first_reminder_also_escalates_to_owner(monkeypatch):
    calls = {"assignee_email": [], "owner_email": [], "assist": []}

    async def fake_overdue_email(to, title, days, draft=None):
        calls["assignee_email"].append({"to": to, "title": title, "days": days, "draft": draft})
        return True

    async def fake_owner_email(to, title, assignee_name, days):
        calls["owner_email"].append({"to": to, "title": title, "assignee_name": assignee_name, "days": days})
        return True

    monkeypatch.setattr("app.core.email.send_task_overdue_email", fake_overdue_email)
    monkeypatch.setattr("app.core.email.send_task_stuck_owner_email", fake_owner_email)

    class _FakeTaskService:
        # `unattended` matters here: nobody is replying, so the draft has to be finished
        # work rather than a list of questions. Omitting it from the fake made the real
        # call raise TypeError, which the caller logs and swallows as "no draft".
        def request_assistance(self, task_id, company_id, unattended=False):
            calls["assist"].append(task_id)
            return "Here's a draft."

    monkeypatch.setattr("app.services.workflow.task_service.TaskService", _FakeTaskService)

    roster = [{
        "department_id": "dept-1", "user_id": "user-jordan",
        "first_name": "Jordan", "last_name": "Lee", "email": "jordan@example.com",
    }]
    svc = _make_service([_base_task()], roster)

    sent = svc._remind_overdue_human_tasks("co-1")

    assert sent == 1
    assert calls["assignee_email"][0]["to"] == "jordan@example.com"
    assert calls["assignee_email"][0]["draft"] == "Here's a draft."
    assert calls["assist"] == ["task-1"]
    # First-ever reminder -> owner escalated immediately.
    assert len(calls["owner_email"]) == 1
    assert calls["owner_email"][0]["to"] == "owner@example.com"
    assert calls["owner_email"][0]["assignee_name"] == "Jordan Lee"


def test_second_reminder_does_not_re_escalate_to_owner(monkeypatch):
    calls = {"owner_email": []}

    async def fake_overdue_email(to, title, days, draft=None):
        return True

    async def fake_owner_email(to, title, assignee_name, days):
        calls["owner_email"].append(to)
        return True

    monkeypatch.setattr("app.core.email.send_task_overdue_email", fake_overdue_email)
    monkeypatch.setattr("app.core.email.send_task_stuck_owner_email", fake_owner_email)

    class _FakeTaskService:
        def request_assistance(self, task_id, company_id):
            return None

    monkeypatch.setattr("app.services.workflow.task_service.TaskService", _FakeTaskService)

    roster = [{
        "department_id": "dept-1", "user_id": "user-jordan",
        "first_name": "Jordan", "last_name": "Lee", "email": "jordan@example.com",
    }]
    old_reminder = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    svc = _make_service(
        [_base_task(last_reminded_at=old_reminder, used_ai_assistance=True)], roster,
    )

    svc._remind_overdue_human_tasks("co-1")

    assert calls["owner_email"] == []  # already reminded once before -> no re-escalation
