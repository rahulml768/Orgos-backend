"""An employee's report knows this week's plan: a director the team's, anyone else their own."""

from app.services.employee_chat_service import EmployeeChatService


class Repo:
    def active(self, company_id, limit=20):
        return [{"id": "i1", "name": "Marketing - week of 09 Nov"}]

    def steps_for(self, ids):
        return {"i1": [
            {"title": "Write the CTA", "owner": "Marketing", "status": "done", "due_date": "2026-11-10",
             "brief": "This part of the week is Cora's (content lead) - hand it to them.\nWhat: ..."},
            {"title": "Design the mockup", "owner": "Marketing", "status": "pending", "due_date": "2026-11-12",
             "brief": "This part of the week is Jordan's (creative designer) - hand it to them."},
            {"title": "Call leads", "owner": "Sales", "status": "pending", "due_date": "2026-11-11",
             "brief": "This part of the week is Cora's (content lead) - hand it to them."},
        ]}


def _steps(monkeypatch, name, director):
    import app.repositories.initiative_repository as ir
    monkeypatch.setattr(ir, "InitiativeRepository", Repo)
    return EmployeeChatService._mission_steps("c1", name, "Marketing", director)


def test_a_director_sees_the_whole_teams_week_in_their_department(monkeypatch):
    steps = _steps(monkeypatch, "Taylor", True)
    assert [s["step"] for s in steps] == ["Write the CTA", "Design the mockup"]
    assert steps[0]["done_by"] == "Cora" and steps[0]["status"] == "done"


def test_a_specialist_sees_only_the_parts_named_as_theirs(monkeypatch):
    assert [s["step"] for s in _steps(monkeypatch, "Cora", False)] == ["Write the CTA"]
    assert _steps(monkeypatch, "Blake", False) == []


def test_no_plan_store_is_an_empty_week_not_an_error(monkeypatch):
    import app.repositories.initiative_repository as ir

    class Broken:
        def active(self, *a, **k):
            raise RuntimeError("db down")

    monkeypatch.setattr(ir, "InitiativeRepository", Broken)
    assert EmployeeChatService._mission_steps("c1", "Taylor", "Marketing", True) == []
