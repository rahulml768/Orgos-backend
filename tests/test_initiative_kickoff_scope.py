"""Starting a launch in Alex chat starts only that launch's saved work."""
from copy import deepcopy

import pytest

from app.agents.ceo import agent as ceo_module
from app.repositories import agent_repository, department_repository, initiative_repository
from app.services.company import initiative_runner


@pytest.mark.parametrize("restricted, today, expected", [
    (False, ["Draft launch copy"], [("company", "launch")]),
    (False, [], []),
    (True, ["Draft launch copy"], []),
])
def test_alex_kickoff_targets_only_the_plan_created_in_this_turn(monkeypatch, restricted, today, expected):
    saved, adopted, started = [], [], []

    class Repository:
        def find_by_name(self, company_id, name):
            assert company_id == "company"
            return None

        def active(self, company_id):
            return [{"id": "unrelated"}]

        def create(self, company_id, **fields):
            saved.append((company_id, deepcopy(fields)))
            return {"id": "launch", **fields}

    monkeypatch.setattr(initiative_repository, "InitiativeRepository", Repository)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company", lambda *a: [])
    monkeypatch.setattr(agent_repository.AgentRepository, "get_all_by_company", lambda *a: [])
    monkeypatch.setattr(ceo_module, "_invalidate_snapshot", lambda *a: None)
    monkeypatch.setattr(initiative_runner, "what_runs", lambda company_id, plan_id: {
        "team_steps": 1, "today": today})
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "start_now",
                        lambda self, company_id, *, initiative_id=None:
                        started.append((company_id, initiative_id)))
    alex = ceo_module.CeoAgent.__new__(ceo_module.CeoAgent)
    alex.company_id = "company"
    alex._tools_override = ["initiative"] if restricted else None
    monkeypatch.setattr(alex, "_adopt_chat_for_initiative", adopted.append)

    result, action = alex._start_initiative({
        "name": "Launch next week", "target_date": "2026-10-16",
        "steps": [{"title": "Draft launch copy", "owner": "Marketing", "due_date": "2026-10-10"}],
    })

    assert result["success"] and action["initiative_id"] == "launch"
    assert saved[0][0] == "company" and adopted == ["launch"]
    assert started == expected


def test_background_kickoff_keeps_its_initiative_scope(monkeypatch):
    calls, threads = [], []
    runner = initiative_runner.InitiativeRunner()
    monkeypatch.setattr(runner, "run_for_company", lambda company_id, **kwargs:
                        calls.append((company_id, kwargs)))

    class Thread:
        def __init__(self, *, target, name, daemon):
            self.target = target
            threads.append({"name": name, "daemon": daemon})

        def start(self):
            self.target()

    monkeypatch.setattr(initiative_runner.threading, "Thread", Thread)
    runner.start_now("company", initiative_id="launch")
    assert calls == [("company", {"limit": initiative_runner.MAX_STEPS_AT_KICKOFF,
                                   "initiative_id": "launch"})]
    assert threads == [{"name": "initiative-kickoff", "daemon": True}]
