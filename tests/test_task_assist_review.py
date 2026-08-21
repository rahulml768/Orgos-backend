"""Feature 3 - AI-assisted task completion routes through a CEO review gate;
a fully human-done task still resumes the workflow directly."""

import app.services.workflow.task_service as task_service_module
from app.services.workflow.task_service import TaskService


class _FakeTaskRepo:
    def __init__(self, task):
        self._task = dict(task)

    def update(self, task_id, company_id, data):
        self._task.update(data)
        return dict(self._task)


def _make_service(task):
    svc = TaskService()
    svc._tasks = _FakeTaskRepo(task)
    return svc


def test_ai_assisted_completion_creates_ceo_review_not_direct_resume(monkeypatch):
    calls = {"resume": [], "approval": []}

    class _FakeWorkflowService:
        def resume_from_human_task(self, task):
            calls["resume"].append(task)
            return {"status": "running"}

    class _FakeApprovalService:
        def request_approval(self, company_id, title, type_, payload, **kwargs):
            calls["approval"].append({
                "company_id": company_id, "title": title, "type": type_,
                "payload": payload, **kwargs,
            })
            return {"id": "appr-1"}

    monkeypatch.setattr(
        "app.services.workflow.workflow_service.WorkflowService", _FakeWorkflowService,
    )
    monkeypatch.setattr(
        "app.services.workflow.approval_service.ApprovalService", _FakeApprovalService,
    )

    task = {
        "id": "task-1", "title": "Write field report",
        "workflow_run_id": "run-1", "workflow_step_id": "field_check",
        "used_ai_assistance": True, "output": {"note": "draft"},
    }
    svc = _make_service(task)

    svc.update_task("task-1", "co-1", {"status": "completed", "output": {"note": "draft"}})

    assert calls["resume"] == []  # must NOT resume directly
    assert len(calls["approval"]) == 1
    assert calls["approval"][0]["type"] == "human_task_review"
    assert calls["approval"][0]["payload"]["task_id"] == "task-1"


def test_fully_human_completion_resumes_directly(monkeypatch):
    calls = {"resume": [], "approval": []}

    class _FakeWorkflowService:
        def resume_from_human_task(self, task):
            calls["resume"].append(task)
            return {"status": "running"}

    class _FakeApprovalService:
        def request_approval(self, *a, **k):
            calls["approval"].append((a, k))
            return {"id": "appr-1"}

    monkeypatch.setattr(
        "app.services.workflow.workflow_service.WorkflowService", _FakeWorkflowService,
    )
    monkeypatch.setattr(
        "app.services.workflow.approval_service.ApprovalService", _FakeApprovalService,
    )

    task = {
        "id": "task-2", "title": "Confirm placement",
        "workflow_run_id": "run-2", "workflow_step_id": "field_check",
        "used_ai_assistance": False, "output": {"note": "done manually"},
    }
    svc = _make_service(task)

    svc.update_task("task-2", "co-1", {"status": "completed", "output": {"note": "done manually"}})

    assert len(calls["resume"]) == 1
    assert calls["approval"] == []
