"""Feature C - human_task step pauses a run and resumes on manual completion."""

from app.workflows.engine import WorkflowEngine
from app.workflows.types import STEP_DONE, RUN_WAITING_TASK, RUN_RUNNING
from app.workflows.seeds.marketing_workflows import _wf, _agent, _human_task, _approval, _inp
from app.workflows.validator import validate_workflow_seed


def test_human_task_seed_validates():
    seed = _wf(
        "manual_step_demo", "Manual Step Demo", "Test",
        [_inp("goal", "Goal")],
        [
            _agent("brief", "marketing_director", "Brief for {{goal}}."),
            _human_task("field_check", "Confirm real-world placement.", depends=["brief"]),
            _approval("approve", "Approve", depends=["field_check"]),
        ],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors
    assert cleaned is not None
    assert cleaned["steps"][1]["kind"] == "human_task"
    assert "assigned_to" not in cleaned["steps"][1]


class _FakeRepo:
    def __init__(self, run):
        self._run = dict(run)

    def get_run(self, run_id, company_id):
        return dict(self._run)

    def update_run(self, run_id, company_id, data):
        self._run.update(data)
        return dict(self._run)


def _engine_with_fake_repo(run, template):
    eng = WorkflowEngine()
    eng._repo = _FakeRepo(run)
    eng._load_template_for_run = lambda r: template
    return eng


def test_resume_after_human_task_stores_output_and_resumes():
    template = {
        "slug": "manual_step_demo",
        "definition": {
            "steps": [
                {"id": "brief", "kind": "agent"},
                {"id": "field_check", "kind": "human_task"},
                {"id": "approve", "kind": "approval"},
            ],
        },
    }
    run = {
        "id": "run-1",
        "department_id": "dept-1",
        "status": RUN_WAITING_TASK,
        "state": {
            "steps": {
                "brief": {"status": STEP_DONE},
                "field_check": {"status": "waiting_approval"},
            },
            "pending_step_id": "field_check",
            "pending_task_ids": ["task-1"],
            "task_wait_started_at": "2026-01-01T00:00:00+00:00",
        },
    }
    eng = _engine_with_fake_repo(run, template)

    task = {
        "id": "task-1",
        "workflow_run_id": "run-1",
        "workflow_step_id": "field_check",
        "assigned_to": "user-1",
        "output": {"note": "Confirmed placement in-store."},
    }
    result = eng.resume_after_human_task("run-1", "co-1", task=task)

    assert result is not None
    stored_state = eng._repo._run["state"]
    assert stored_state["steps"]["field_check"]["status"] == STEP_DONE
    assert "Confirmed placement" in stored_state["steps"]["field_check"]["output"]
    assert "pending_task_ids" not in stored_state
    assert "pending_step_id" not in stored_state
    assert eng._repo._run["status"] == RUN_RUNNING


def _fake_planner(plan):
    """A planner whose dynamic decision is pre-canned (no LLM)."""
    class _FakePlanner:
        def plan(self, *a, **k):
            return plan
    return lambda: _FakePlanner()


def test_human_task_step_assigns_person_the_planner_chose(monkeypatch):
    import app.services.workflow.task_service as task_service_module
    from app.workflows.work_distribution import WorkPlan, Allocation

    created = {}

    class _FakeTaskService:
        def create_task(self, company_id, data):
            created.update(data)
            return {"id": "task-1", **data}

    monkeypatch.setattr(task_service_module, "TaskService", _FakeTaskService)

    eng = WorkflowEngine()
    eng._work_planner = _fake_planner(WorkPlan(
        allocations=[Allocation("human", 1, "Jordan Lee", user_id="user-jordan")],
        estimated_minutes=180,
    ))
    state = {"steps": {"plan": {"output": "Do the launch."}}}
    step = {"id": "field_check", "kind": "human_task", "task": "Verify placement.", "depends_on": ["plan"]}

    outcome = eng._run_human_task_step("co-1", "dept-1", "run-1", step, {}, state)

    assert outcome == {"wait": True, "task_ids": ["task-1"]}
    assert created["assigned_to"] == "user-jordan"
    assert created["estimated_minutes"] == 180


def test_human_task_step_leaves_unassigned_when_planner_cant_decide(monkeypatch):
    import app.services.workflow.task_service as task_service_module
    from app.workflows.work_distribution import WorkPlan

    created = {}

    class _FakeTaskService:
        def create_task(self, company_id, data):
            created.update(data)
            return {"id": "task-2", **data}

    monkeypatch.setattr(task_service_module, "TaskService", _FakeTaskService)

    eng = WorkflowEngine()
    eng._work_planner = _fake_planner(WorkPlan())  # empty plan -> nothing chosen
    state = {"steps": {"plan": {"output": "Do the launch."}}}
    step = {"id": "field_check", "kind": "human_task", "task": "Verify placement.", "depends_on": ["plan"]}

    eng._run_human_task_step("co-1", "dept-1", "run-1", step, {}, state)

    assert "assigned_to" not in created
    assert "estimated_minutes" not in created


def test_resume_after_human_task_ignores_stale_task_id():
    template = {"slug": "x", "definition": {"steps": []}}
    run = {
        "id": "run-2",
        "department_id": "dept-1",
        "status": RUN_RUNNING,  # not waiting on a task anymore
        "state": {"steps": {}, "pending_task_ids": ["task-old"]},
    }
    eng = _engine_with_fake_repo(run, template)

    result = eng.resume_after_human_task(
        "run-2", "co-1", task={"id": "task-new", "workflow_run_id": "run-2"},
    )

    # Not at the gate and task id doesn't match pending -> no-op, run unchanged.
    assert result["status"] == RUN_RUNNING


def test_resume_waits_for_all_pending_humans_before_advancing():
    """Two real teammates are both working the same step - the run must only
    resume once BOTH have submitted, not just the first."""
    template = {"slug": "x", "definition": {"steps": [{"id": "write_blogs", "kind": "split_task"}]}}
    run = {
        "id": "run-3",
        "department_id": "dept-1",
        "status": RUN_WAITING_TASK,
        "state": {
            "steps": {"write_blogs": {"status": "waiting_approval"}},
            "pending_step_id": "write_blogs",
            "pending_task_ids": ["task-a", "task-b"],
            "task_wait_started_at": "2026-01-01T00:00:00+00:00",
        },
    }
    eng = _engine_with_fake_repo(run, template)

    # First teammate finishes - should NOT resume the workflow yet.
    result1 = eng.resume_after_human_task(
        "run-3", "co-1",
        task={"id": "task-a", "assigned_to": "user-a", "output": {"note": "wrote batch A"}},
    )
    assert eng._repo._run["status"] == RUN_WAITING_TASK
    assert eng._repo._run["state"]["pending_task_ids"] == ["task-b"]
    assert "write_blogs" not in {
        k: v for k, v in eng._repo._run["state"]["steps"].items() if v.get("status") == STEP_DONE
    }

    # Second teammate finishes - now everyone's done, workflow resumes.
    result2 = eng.resume_after_human_task(
        "run-3", "co-1",
        task={"id": "task-b", "assigned_to": "user-b", "output": {"note": "wrote batch B"}},
    )
    assert eng._repo._run["status"] == RUN_RUNNING
    final_output = eng._repo._run["state"]["steps"]["write_blogs"]["output"]
    assert "wrote batch A" in final_output
    assert "wrote batch B" in final_output
    assert "pending_task_ids" not in eng._repo._run["state"]
