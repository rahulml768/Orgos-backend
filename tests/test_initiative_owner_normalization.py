"""A director-named launch step becomes runnable without losing its saved brief."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.agents.ceo import agent as ceo_module
from app.agents.ceo.tools import TOOLS, _HANDLER_TOOLS
from app.repositories import agent_repository, department_repository, initiative_repository
from app.services.company import initiative_runner


@pytest.fixture
def runtime(monkeypatch):
    state = SimpleNamespace(
        departments=[{"id": "marketing", "name": "Marketing", "company_id": "company", "status": "active"},
                     {"id": "sales", "name": "Sales", "company_id": "company", "status": "active"}],
        nodes=[{"id": "taylor", "name": "Taylor", "role": "marketing_director", "department_id": "marketing"},
               {"id": "dana", "name": "Dana", "role": "sales_director", "department_id": "sales"},
               {"id": "blake", "name": "Blake", "role": "content_writer", "department_id": "marketing"}],
        saved=[], started=[])

    class Repository:
        def find_by_name(self, company_id, name):
            assert company_id == "company"
            return None

        def active(self, company_id):
            return []

        def create(self, company_id, **fields):
            state.saved.append(deepcopy(fields))
            return {"id": "launch", **fields}

    monkeypatch.setattr(initiative_repository, "InitiativeRepository", Repository)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company", lambda *a: state.departments)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_all_by_company", lambda *a: state.nodes)
    monkeypatch.setattr(ceo_module, "_invalidate_snapshot", lambda *a: None)

    def what_runs(company_id, initiative_id):
        assert (company_id, initiative_id) == ("company", "launch")
        runnable = [s for s in state.saved[-1]["steps"] if isinstance(s, dict)
                    and s.get("owner") in {"Marketing", "Sales"}]
        return {"team_steps": len(runnable), "today": [s["title"] for s in runnable]}

    monkeypatch.setattr(initiative_runner, "what_runs", what_runs)
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "start_now", lambda self, company_id, **kw:
                        state.started.append((company_id, kw["initiative_id"])))
    state.alex = ceo_module.CeoAgent.__new__(ceo_module.CeoAgent)
    state.alex.company_id = "company"
    state.alex._tools_override = None
    monkeypatch.setattr(state.alex, "_adopt_chat_for_initiative", lambda *a: None)
    return state


def test_director_owners_become_team_owners_and_preserve_briefs_dependencies_and_input(runtime):
    args = {"name": "Launch next week", "steps": [
        {"title": "Marketing package", "owner": " tAyLoR ", "due_date": "2026-10-10",
         "brief": "Write demo copy. Done when: the full copy is readable.", "after": []},
        {"title": "Sales demo outreach", "owner": "Dana", "due_date": "2026-10-10",
         "brief": "Use the Marketing package. Done when: the real outreach draft exists.",
         "after": ["Marketing package"]},
    ]}
    original = deepcopy(args)
    result, action = runtime.alex._start_initiative(args)
    expected = deepcopy(original["steps"])
    expected[0]["owner"], expected[1]["owner"] = "Marketing", "Sales"
    assert runtime.saved[0]["steps"] == expected and args == original
    assert result["runs_itself"] and action["runs_itself"]
    assert runtime.started == [("company", "launch")]


@pytest.mark.parametrize("duplicate", [
    {"id": "other-director", "name": "Taylor", "role": "sales_director", "department_id": "sales"},
    {"id": "other-specialist", "name": "Taylor", "role": "content_writer", "department_id": "marketing"},
])
def test_ambiguous_installed_names_stay_unassigned_instead_of_starting_the_wrong_team(runtime, duplicate):
    runtime.nodes.append(duplicate)
    result, _ = runtime.alex._start_initiative({"name": "Launch", "steps": [{"title": "Copy", "owner": "Taylor"}]})
    assert runtime.saved[0]["steps"][0]["owner"] == "Taylor"
    assert not result["runs_itself"] and not runtime.started


@pytest.mark.parametrize("change", [
    {"is_active": False}, {"name": "Taylor Adams"}, {"department_id": "outside-company"},
    {"role": "content_writer"}, {"node_type": "human"},
])
def test_inactive_partial_human_or_specialist_names_cannot_become_team_owners(runtime, change):
    runtime.nodes[0].update(change)
    runtime.alex._start_initiative({"name": "Launch", "steps": [{"title": "Copy", "owner": "Taylor"}]})
    assert runtime.saved[0]["steps"][0]["owner"] == "Taylor" and not runtime.started


@pytest.mark.parametrize("change", [
    {"status": "paused"}, {"is_temporary": True}, {"company_id": "other-tenant"},
])
def test_director_of_unavailable_or_foreign_team_is_not_normalized(runtime, change):
    runtime.departments[0].update(change)
    runtime.alex._start_initiative({"name": "Launch", "steps": [{"title": "Copy", "owner": "Taylor"}]})
    assert runtime.saved[0]["steps"][0]["owner"] == "Taylor" and not runtime.started


def test_human_founder_unknown_and_bare_steps_are_preserved(runtime):
    steps = ["Unassigned task", *({"title": owner, "owner": owner}
             for owner in ["founder", "human", "Rahul", "Blake", "Marketing", "Taylor Adams"])]
    runtime.alex._start_initiative({"name": "Launch", "steps": steps})
    assert runtime.saved[0]["steps"] == steps


@pytest.mark.parametrize("specs, name", [(_HANDLER_TOOLS, "start_initiative"), (TOOLS, "initiative")])
def test_both_tool_schemas_accept_saved_execution_briefs_and_prerequisite_titles(specs, name):
    spec = next(tool["function"] for tool in specs if tool["function"]["name"] == name)
    fields = spec["parameters"]["properties"]["steps"]["items"]["properties"]
    assert fields["brief"]["type"] == "string"
    assert fields["after"]["type"] == "array" and fields["after"]["items"]["type"] == "string"
