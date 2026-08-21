"""Deep end-to-end DAG flow: drive a realistic multi-step workflow (agent →
split_task → human_task → approval → agent) through the REAL executor with
fakes for the DB / agents / LLM, verifying the DAG pauses and resumes at the
right places and reaches the right next steps each time.

Runs the engine synchronously (the background pool is patched to run inline) so
the flow is deterministic.
"""

import pytest

import app.workflows.engine as engine_mod
from app.workflows.engine import WorkflowEngine
from app.workflows.types import (
    RUN_RUNNING, RUN_WAITING_TASK, RUN_WAITING_APPROVAL, RUN_COMPLETED, STEP_DONE,
)
from app.workflows.work_distribution import WorkPlan, Allocation


# ── In-memory fakes ───────────────────────────────────────────────────────────

class _FakeRepo:
    def __init__(self, run):
        self.run = dict(run)

    def get_run(self, run_id, company_id):
        return dict(self.run)

    def update_run(self, run_id, company_id, data):
        self.run.update(data)
        return dict(self.run)


class _StubAgents:
    def find_in_department(self, department_id, role):
        return {"id": f"node-{role}", "role": role, "name": (role or "agent").title()}

    def get_department(self, department_id):
        return {"id": department_id, "name": "Marketing"}


class _FakeAgent:
    def __init__(self, role):
        self._role = role

    def run(self, task, context):
        return {"role": self._role, "agent_name": self._role.title(),
                "output": f"{self._role} did: {task[:30]}", "summary": "done"}


@pytest.fixture
def harness(monkeypatch):
    # Agents resolve to deterministic fake agents; no real LLM / DB.
    monkeypatch.setattr(engine_mod, "agent_for", None, raising=False)
    monkeypatch.setattr(
        "app.agents.registry.agent_for",
        lambda company_id, node, depth=0: _FakeAgent(node.get("role") or "agent"),
    )
    # Run the "background" continuation inline so resume() is synchronous.
    monkeypatch.setattr(
        engine_mod._WORKFLOW_POOL, "submit",
        lambda fn, *a, **k: fn(*a, **k),
    )

    created_tasks = {}
    task_counter = {"n": 0}

    class _FakeTaskService:
        def create_task(self, company_id, data):
            task_counter["n"] += 1
            tid = f"task-{task_counter['n']}"
            row = {"id": tid, **data}
            created_tasks[tid] = row
            return row

    monkeypatch.setattr("app.services.workflow.task_service.TaskService", _FakeTaskService)

    class _FakeApprovalService:
        def request_approval(self, company_id, title, type, payload, **kwargs):
            return {"id": "appr-1", "title": title, "type": type}

    # engine.py imports the name directly, so patch it on the engine module.
    monkeypatch.setattr(engine_mod, "ApprovalService", _FakeApprovalService)

    def _mk_engine(template, plan):
        eng = WorkflowEngine.__new__(WorkflowEngine)
        eng._agents = _StubAgents()
        eng._repo = _FakeRepo({
            "id": "run-1", "company_id": "co-1", "department_id": "dept-1",
            "status": "pending", "current_step_index": 0,
            "inputs": {"goal": "grow leads"},
            "state": {"steps": {}, "context": {}},
        })
        eng._load_template_for_run = lambda r: template
        eng._guardrail_check = lambda company_id, run: {"allowed": True, "reason": ""}
        eng._work_planner = lambda: type("P", (), {"plan": lambda *a, **k: plan})()
        return eng

    return _mk_engine, created_tasks


def _template(steps):
    return {"slug": "deep", "name": "Deep", "definition": {"steps": steps}}


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_all_ai_split_task_does_not_stall_and_reaches_downstream(harness):
    """Regression for the inline-completion bug: an all-AI split_task must not
    break the tick loop - the downstream agent + approval must still be reached."""
    mk, _tasks = harness
    template = _template([
        {"id": "plan", "kind": "agent", "role": "campaign_manager", "task": "plan it"},
        {"id": "bulk", "kind": "split_task", "task": "write 10 blogs", "depends_on": ["plan"]},
        {"id": "wrap", "kind": "agent", "role": "marketing_director",
         "task": "summarise {{bulk.output}}", "depends_on": ["bulk"]},
        {"id": "ok", "kind": "approval", "title": "Approve", "depends_on": ["wrap"]},
    ])
    # Planner assigns the whole split to an AI agent (no humans) -> completes inline.
    plan = WorkPlan(allocations=[Allocation("ai", 10, "Blake", node={"role": "content_writer"})])
    eng = mk(template, plan)

    result = eng._execute_until_pause(eng._repo.run, "co-1", template)

    steps = eng._repo.run["state"]["steps"]
    assert steps["plan"]["status"] == STEP_DONE
    assert steps["bulk"]["status"] == STEP_DONE          # inline-completed, not stuck
    assert steps["wrap"]["status"] == STEP_DONE          # downstream actually ran
    assert result["status"] == RUN_WAITING_APPROVAL      # paused at the final gate


def test_human_split_task_pauses_then_resumes_to_completion(harness):
    """A split_task with a real human pauses the whole run; only after the human
    submits does it advance to the final step and complete."""
    mk, tasks = harness
    template = _template([
        {"id": "plan", "kind": "agent", "role": "campaign_manager", "task": "plan"},
        {"id": "bulk", "kind": "split_task", "task": "write blogs", "depends_on": ["plan"]},
        {"id": "wrap", "kind": "agent", "role": "marketing_director", "task": "wrap up",
         "depends_on": ["bulk"]},
    ])
    plan = WorkPlan(allocations=[
        Allocation("ai", 5, "Blake", node={"role": "content_writer"}),
        Allocation("human", 5, "Jordan Lee", user_id="user-jordan"),
    ])
    eng = mk(template, plan)

    result = eng._execute_until_pause(eng._repo.run, "co-1", template)
    assert result["status"] == RUN_WAITING_TASK
    # 'wrap' depends on the paused split_task, so it must not have run yet.
    assert eng._repo.run["state"]["steps"].get("wrap", {}).get("status") != STEP_DONE

    # The human submits their share → run resumes and finishes.
    pending = eng._repo.run["state"]["pending_task_ids"]
    assert len(pending) == 1
    task = {"id": pending[0], "assigned_to": "user-jordan",
            "workflow_step_id": "bulk", "output": {"note": "wrote my 5"}}
    eng.resume_after_human_task("run-1", "co-1", task=task)

    steps = eng._repo.run["state"]["steps"]
    assert steps["bulk"]["status"] == STEP_DONE
    assert "Blake" in steps["bulk"]["output"] and "wrote my 5" in steps["bulk"]["output"]
    assert steps["wrap"]["status"] == STEP_DONE
    assert eng._repo.run["status"] == RUN_COMPLETED


def test_human_task_gate_blocks_until_submitted(harness):
    """A plain human_task pauses the DAG; the step after it must not run until
    the assignee completes it."""
    mk, tasks = harness
    template = _template([
        {"id": "brief", "kind": "agent", "role": "marketing_director", "task": "brief"},
        {"id": "check", "kind": "human_task", "task": "verify in-store", "depends_on": ["brief"]},
        {"id": "report", "kind": "agent", "role": "marketing_director", "task": "report",
         "depends_on": ["check"]},
    ])
    plan = WorkPlan(
        allocations=[Allocation("human", 1, "Jordan Lee", user_id="user-jordan")],
        estimated_minutes=120,
    )
    eng = mk(template, plan)

    result = eng._execute_until_pause(eng._repo.run, "co-1", template)
    assert result["status"] == RUN_WAITING_TASK
    assert "report" not in {
        k for k, v in eng._repo.run["state"]["steps"].items() if v.get("status") == STEP_DONE
    }
    # The created task carries the planner's assignee + estimate.
    tid = eng._repo.run["state"]["pending_task_ids"][0]
    assert tasks[tid]["assigned_to"] == "user-jordan"
    assert tasks[tid]["estimated_minutes"] == 120

    eng.resume_after_human_task("run-1", "co-1", task={
        "id": tid, "assigned_to": "user-jordan", "workflow_step_id": "check",
        "output": {"note": "verified"},
    })
    assert eng._repo.run["state"]["steps"]["report"]["status"] == STEP_DONE
    assert eng._repo.run["status"] == RUN_COMPLETED
