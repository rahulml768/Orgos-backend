"""WorkDistributionPlanner — dynamic (LLM-reasoned) work assignment over the
department's ACTUAL live workforce, with name/role resolution and graceful
fallback when the model can't decide."""

import json

from app.workflows.work_distribution import WorkDistributionPlanner, WorkPlan


class _FakeAgentsRepo:
    def __init__(self, agents):
        self._agents = agents

    def get_by_department(self, department_id):
        return self._agents


class _FakeAuthoritiesRepo:
    def __init__(self, roster):
        self._roster = roster

    def list_for_company(self, company_id):
        return self._roster


def _planner(agents, roster):
    return WorkDistributionPlanner(
        agents_repo=_FakeAgentsRepo(agents),
        authorities_repo=_FakeAuthoritiesRepo(roster),
    )


def _stub_llm(planner, decision):
    planner._llm_allocate = lambda *a, **k: decision


AGENTS = [
    {"id": "n1", "role": "content_writer", "name": "Blake"},
    {"id": "n2", "role": "marketing_director", "name": "Taylor"},
]
ROSTER = [
    {"department_id": "dept-1", "user_id": "user-jordan", "first_name": "Jordan", "last_name": "Lee"},
    {"department_id": "dept-1", "user_id": "user-priya", "first_name": "Priya", "last_name": "Sharma"},
    {"department_id": "dept-2", "user_id": "user-other", "first_name": "Other", "last_name": "Person"},
]


def test_plan_resolves_ai_and_humans_and_clamps_estimate():
    p = _planner(AGENTS, ROSTER)
    _stub_llm(p, {
        "allocations": [
            {"worker": "Blake", "type": "ai", "count": 5},
            {"worker": "Jordan Lee", "type": "human", "count": 5},
        ],
        "estimated_minutes": 9999,  # absurd -> must clamp
    })

    plan = p.plan("co-1", "dept-1", "Write 10 blogs", "context", allow_ai=True)

    assert len(plan.ai) == 1 and plan.ai[0].node["id"] == "n1"
    assert len(plan.humans) == 1 and plan.humans[0].user_id == "user-jordan"
    assert plan.estimated_minutes == 480  # clamped to max


def test_plan_matches_ai_agent_by_role_too():
    p = _planner(AGENTS, ROSTER)
    _stub_llm(p, {"allocations": [{"worker": "content_writer", "type": "ai", "count": 3}]})

    plan = p.plan("co-1", "dept-1", "Write blogs", "", allow_ai=True)

    assert len(plan.ai) == 1
    assert plan.ai[0].node["role"] == "content_writer"


def test_plan_drops_unknown_and_cross_department_workers():
    p = _planner(AGENTS, ROSTER)
    _stub_llm(p, {"allocations": [
        {"worker": "Nonexistent Person", "type": "human", "count": 4},
        {"worker": "Other Person", "type": "human", "count": 4},  # in dept-2, not dept-1
        {"worker": "Jordan Lee", "type": "human", "count": 2},
    ]})

    plan = p.plan("co-1", "dept-1", "task", "", allow_ai=True)

    assert [a.user_id for a in plan.humans] == ["user-jordan"]


def test_human_only_plan_ignores_ai_roster():
    p = _planner(AGENTS, ROSTER)
    # allow_ai=False => agents roster is empty in the prompt; but even if the
    # model returned an AI worker, there'd be no agent to resolve it against.
    captured = {}

    def _capture(task, context, people, agents, *, allow_ai, total_units):
        captured["agents"] = agents
        captured["people"] = people
        return {"allocations": [{"worker": "Priya Sharma", "type": "human", "count": 1}],
                "estimated_minutes": 60}

    p._llm_allocate = _capture
    plan = p.plan("co-1", "dept-1", "Confirm placement", "", allow_ai=False)

    assert captured["agents"] == []  # no AI offered when allow_ai is False
    assert {pp["name"] for pp in captured["people"]} == {"Jordan Lee", "Priya Sharma"}
    assert plan.humans[0].user_id == "user-priya"
    assert plan.estimated_minutes == 60


def test_plan_empty_when_no_workers_at_all():
    p = _planner([], [])
    # LLM must not even be called when there's nobody to assign.
    p._llm_allocate = lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not call LLM"))

    plan = p.plan("co-1", "dept-1", "task", "", allow_ai=True)
    assert plan.allocations == []


def test_plan_survives_llm_failure():
    p = _planner(AGENTS, ROSTER)

    def _boom(*a, **k):
        raise RuntimeError("groq down")

    p._llm_allocate = _boom
    plan = p.plan("co-1", "dept-1", "task", "", allow_ai=True)
    assert isinstance(plan, WorkPlan)
    assert plan.allocations == []  # graceful fallback, no crash


def test_llm_allocate_parses_llm_json(monkeypatch):
    """The real _llm_allocate should call the cross-provider llm() and parse JSON."""
    p = _planner(AGENTS, ROSTER)

    class _Msg:
        content = json.dumps({"allocations": [{"worker": "Blake", "type": "ai", "count": 2}]})

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]

    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: _Resp())

    out = p._llm_allocate(
        "task", "ctx",
        [{"name": "Jordan Lee", "user_id": "user-jordan"}],
        [{"name": "Blake", "role": "content_writer", "node": AGENTS[0]}],
        allow_ai=True, total_units=None,
    )
    assert out["allocations"][0]["worker"] == "Blake"
