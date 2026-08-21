"""WorkflowHandoffRouter - requirement-driven cross-department follow-up.

The routing is a dynamic LLM decision over the company's REAL installed
departments (no hardcoded marketing→sales pair); these tests stub the LLM
decision and verify the guards + execution around it.
"""

from unittest.mock import MagicMock, patch

from app.workflows.handoff_router import WorkflowHandoffRouter


def _router(departments, employees_by_dept=None):
    depts = MagicMock()
    depts.get_by_company.return_value = departments
    emps = MagicMock()
    emps.get_active_employees.side_effect = (
        lambda dept_id: (employees_by_dept or {}).get(str(dept_id), [])
    )
    return WorkflowHandoffRouter(departments_repo=depts, employees_repo=emps)


RUN = {
    "id": "run-1",
    "department_id": "dept-mkt",
    "inputs": {"goal": "launch campaign"},
    "state": {"context": {}},
}
TEMPLATE = {"slug": "campaign_launch_full", "name": "Full Campaign Launch"}
STATE = {"steps": {"brief": {"status": "done", "output": "Campaign brief ready"}}}


def test_no_other_departments_means_no_llm_and_no_handoff():
    r = _router([{"id": "dept-mkt", "name": "Marketing"}])
    r._decide = MagicMock(side_effect=AssertionError("LLM must not be called"))
    assert r.maybe_handoff("co-1", RUN, TEMPLATE, STATE) is None


def test_handoff_run_inputs_marker_blocks_reentry():
    r = _router([
        {"id": "dept-mkt", "name": "Marketing"},
        {"id": "dept-sales", "name": "Sales"},
    ])
    run = {**RUN, "inputs": {"goal": "x", "_handoff_from": "run-0"}}
    assert r.maybe_handoff("co-1", run, TEMPLATE, STATE) is None


def test_llm_no_handoff_returns_none():
    r = _router([
        {"id": "dept-mkt", "name": "Marketing"},
        {"id": "dept-sales", "name": "Sales"},
    ])
    r._decide = MagicMock(return_value=None)
    assert r.maybe_handoff("co-1", RUN, TEMPLATE, STATE) is None


def test_decide_rejects_uninstalled_department():
    r = _router([
        {"id": "dept-mkt", "name": "Marketing"},
        {"id": "dept-sales", "name": "Sales"},
    ])

    class _Msg:
        content = ('{"handoff": true, "department": "Engineering", '
                   '"task": "build it", "reason": "r"}')

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    with patch("app.agents.base.llm", return_value=_Resp()):
        out = r._decide(RUN, TEMPLATE, STATE, [{"id": "dept-sales", "name": "Sales"}])
    assert out is None


def test_decide_accepts_installed_department():
    r = _router(
        [{"id": "dept-sales", "name": "Sales"}],
        {"dept-sales": [{"role": "sales_director", "name": "Dana"}]},
    )

    class _Msg:
        content = ('{"handoff": true, "department": "Sales", '
                   '"task": "Build pipeline from the campaign", "reason": "leads needed"}')

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    with patch("app.agents.base.llm", return_value=_Resp()):
        out = r._decide(RUN, TEMPLATE, STATE, [{"id": "dept-sales", "name": "Sales"}])
    assert out is not None
    assert out["department"]["id"] == "dept-sales"
    assert "pipeline" in out["task"].lower()


def test_execute_handoff_creates_task_and_runs_director():
    dana = {"id": "agent-dana", "role": "sales_director", "name": "Dana",
            "department_id": "dept-sales"}
    r = _router(
        [{"id": "dept-mkt", "name": "Marketing"}, {"id": "dept-sales", "name": "Sales"}],
        {"dept-sales": [dana]},
    )
    r._decide = MagicMock(return_value={
        "department": {"id": "dept-sales", "name": "Sales"},
        "task": "Build pipeline from the campaign",
        "reason": "leads needed",
    })

    fake_agent = MagicMock()
    fake_agent.run.return_value = {"output": "Outbound sprint planned", "actions": []}
    task_svc = MagicMock()
    task_svc.create_task.return_value = {"id": "task-1"}

    with patch("app.services.workflow.task_service.TaskService", return_value=task_svc), \
         patch("app.agents.registry.agent_for", return_value=fake_agent), \
         patch.object(WorkflowHandoffRouter, "_audit"), \
         patch.object(WorkflowHandoffRouter, "_notify_chat"):
        out = r.maybe_handoff("co-1", RUN, TEMPLATE, STATE)

    assert out == {"id": "task-1"}
    created = task_svc.create_task.call_args[0][1]
    assert created["department_id"] == "dept-sales"
    assert created["source"] == "workflow_handoff"
    fake_agent.run.assert_called_once()
    done_update = task_svc.update_task.call_args[0][2]
    assert done_update["status"] == "done"
    assert "Outbound sprint planned" in done_update["output"]
