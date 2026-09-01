"""split_task - divisible bulk work distributed across a department's AI agents
and real people by a dynamic planner (no magic markers)."""

from app.workflows.engine import WorkflowEngine
from app.workflows.validator import validate_workflow_seed
from app.workflows.seeds.marketing_workflows import _wf, _agent, _split_task, _approval, _inp
from app.workflows.work_distribution import WorkPlan, Allocation


def _fake_planner(plan):
    class _FakePlanner:
        def plan(self, *a, **k):
            return plan
    return lambda: _FakePlanner()


def test_split_task_seed_validates():
    seed = _wf(
        "bulk_blogs_demo", "Bulk Blogs Demo", "Test",
        [_inp("goal", "Goal")],
        [
            _agent("plan", "marketing_director", "Plan 10 blogs for {{goal}}."),
            _split_task("write_blogs", "Write 10 blog posts: {{plan.output}}", depends=["plan"]),
            _approval("approve", "Approve", depends=["write_blogs"]),
        ],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors
    assert cleaned is not None
    assert cleaned["steps"][1]["kind"] == "split_task"


def test_split_task_all_ai_completes_without_pausing(monkeypatch):
    ai_node = {"id": "node-blake", "role": "content_writer", "name": "Blake"}

    class _FakeAgent:
        def run(self, task, context):
            return {"output": f"wrote: {task}"}

    monkeypatch.setattr(
        "app.agents.registry.agent_for", lambda company_id, node, depth=0: _FakeAgent(),
    )

    eng = WorkflowEngine()
    eng._work_planner = _fake_planner(WorkPlan(
        allocations=[Allocation("ai", 10, "Blake", node=ai_node)],
    ))
    state = {"steps": {"plan": {"output": "Write 10 blogs."}}}
    step = {"id": "write_blogs", "kind": "split_task", "task": "Write blogs.", "depends_on": ["plan"]}

    outcome = eng._run_split_task_step("co-1", "dept-1", "run-1", step, {}, state)

    assert "wait" not in outcome
    assert "Blake" in outcome["output"]
    assert "split_task_ai_output" not in state  # nothing stashed - no human share


def test_split_task_mixed_ai_and_human_pauses_on_human_share(monkeypatch):
    import app.services.workflow.task_service as task_service_module

    ai_node = {"id": "node-blake", "role": "content_writer", "name": "Blake"}

    class _FakeAgent:
        def run(self, task, context):
            return {"output": f"wrote: {task}"}

    monkeypatch.setattr(
        "app.agents.registry.agent_for", lambda company_id, node, depth=0: _FakeAgent(),
    )

    created = {}

    class _FakeTaskService:
        def create_task(self, company_id, data):
            created.update(data)
            return {"id": "task-1", **data}

    monkeypatch.setattr(task_service_module, "TaskService", _FakeTaskService)

    eng = WorkflowEngine()
    eng._work_planner = _fake_planner(WorkPlan(allocations=[
        Allocation("ai", 5, "Blake", node=ai_node),
        Allocation("human", 5, "Jordan Lee", user_id="user-jordan"),
    ]))
    state = {"steps": {"plan": {"output": "Write 10 blogs."}}}
    step = {"id": "write_blogs", "kind": "split_task", "task": "Write blogs.", "depends_on": ["plan"]}

    outcome = eng._run_split_task_step("co-1", "dept-1", "run-1", step, {}, state)

    assert outcome == {"wait": True, "task_ids": ["task-1"]}
    assert created["assigned_to"] == "user-jordan"
    assert "5" in created["description"]
    assert state["split_task_ai_output"]["write_blogs"]  # AI share stashed for later merge


def test_split_task_two_real_humans_each_get_their_own_task(monkeypatch):
    """Split among TWO different real people (no AI at all) - both must get
    their own separate task, and the run should wait for both."""
    import app.services.workflow.task_service as task_service_module

    created_tasks = []

    class _FakeTaskService:
        def create_task(self, company_id, data):
            task = {"id": f"task-{len(created_tasks) + 1}", **data}
            created_tasks.append(task)
            return task

    monkeypatch.setattr(task_service_module, "TaskService", _FakeTaskService)

    eng = WorkflowEngine()
    eng._work_planner = _fake_planner(WorkPlan(allocations=[
        Allocation("human", 5, "Jordan Lee", user_id="user-jordan"),
        Allocation("human", 5, "Priya Sharma", user_id="user-priya"),
    ]))
    state = {"steps": {"plan": {"output": "Write 10 blogs."}}}
    step = {"id": "write_blogs", "kind": "split_task", "task": "Write blogs.", "depends_on": ["plan"]}

    outcome = eng._run_split_task_step("co-1", "dept-1", "run-1", step, {}, state)

    assert outcome["wait"] is True
    assert len(outcome["task_ids"]) == 2
    assigned = {t["assigned_to"] for t in created_tasks}
    assert assigned == {"user-jordan", "user-priya"}


def test_split_task_same_person_named_twice_gets_one_task(monkeypatch):
    """The planner naming the same real person in two allocations must still
    produce a single task for them (counts merged)."""
    import app.services.workflow.task_service as task_service_module

    created_tasks = []

    class _FakeTaskService:
        def create_task(self, company_id, data):
            task = {"id": f"task-{len(created_tasks) + 1}", **data}
            created_tasks.append(task)
            return task

    monkeypatch.setattr(task_service_module, "TaskService", _FakeTaskService)

    eng = WorkflowEngine()
    eng._work_planner = _fake_planner(WorkPlan(allocations=[
        Allocation("human", 3, "Jordan Lee", user_id="user-jordan"),
        Allocation("human", 2, "Jordan Lee", user_id="user-jordan"),
    ]))
    state = {"steps": {"plan": {"output": "Write blogs."}}}
    step = {"id": "write_blogs", "kind": "split_task", "task": "Write blogs.", "depends_on": ["plan"]}

    outcome = eng._run_split_task_step("co-1", "dept-1", "run-1", step, {}, state)

    assert len(outcome["task_ids"]) == 1
    assert "5" in created_tasks[0]["description"]  # 3 + 2 merged


def test_resume_after_human_task_merges_split_task_ai_output():
    class _FakeRepo:
        def __init__(self, run):
            self._run = dict(run)

        def get_run(self, run_id, company_id):
            return dict(self._run)

        def update_run(self, run_id, company_id, data):
            self._run.update(data)
            return dict(self._run)

    from app.workflows.types import RUN_WAITING_TASK

    run = {
        "id": "run-1", "department_id": "dept-1", "status": RUN_WAITING_TASK,
        "state": {
            "steps": {"write_blogs": {"status": "waiting_approval"}},
            "pending_step_id": "write_blogs",
            "pending_task_ids": ["task-1"],
            "split_task_ai_output": {"write_blogs": "Blake (5): wrote 5 blogs"},  # noqa
        },
    }
    template = {"slug": "x", "definition": {"steps": [{"id": "write_blogs", "kind": "split_task"}]}}

    eng = WorkflowEngine()
    eng._repo = _FakeRepo(run)
    eng._load_template_for_run = lambda r: template

    task = {
        "id": "task-1", "workflow_run_id": "run-1", "workflow_step_id": "write_blogs",
        "assigned_to": "user-jordan", "output": {"note": "wrote 5 blogs too"},
    }
    eng.resume_after_human_task("run-1", "co-1", task=task)

    final_output = eng._repo._run["state"]["steps"]["write_blogs"]["output"]
    assert "Blake" in final_output
    assert "wrote 5 blogs too" in final_output
