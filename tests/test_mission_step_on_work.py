"""A mission step run by its named owner shows up on the Work page, once per step."""

from app.services.company import initiative_runner as runner


class Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_a): return self
    def eq(self, col, val):
        if col == "output->>initiative_step_id":
            self.rows = [r for r in self.rows if (r.get("output") or {}).get("initiative_step_id") == val]
        else:
            self.rows = [r for r in self.rows if r.get(col) == val]
        return self
    def limit(self, _n): return self
    def execute(self):
        class R: pass
        r = R()
        r.data = self.rows
        return r


def _wire(monkeypatch):
    tasks: list[dict] = []

    class Db:
        def table(self, name):
            assert name == "tasks"
            return Query(list(tasks))

    class Repo:
        def create(self, company_id, data):
            row = {"id": f"t{len(tasks) + 1}", "company_id": company_id, **data}
            tasks.append(row)
            return row

        def update(self, task_id, company_id, data):
            row = next(t for t in tasks if t["id"] == task_id)
            row.update(data)
            return row

    import app.db.client as client
    import app.repositories.task_repository as tr
    monkeypatch.setattr(client, "supabase", Db())
    monkeypatch.setattr(tr, "TaskRepository", Repo)
    return tasks


STEP = {"id": "s1", "title": "Write the headline and CTA", "initiative_name": "Marketing - week of 09 Nov",
        "brief": "This part of the week is Cora's (content lead) - hand it to them."}
DEPT = {"id": "d1", "name": "Marketing"}
CO = "00000000-0000-4000-8000-000000000001"


def test_the_work_lands_as_an_active_item(monkeypatch):
    tasks = _wire(monkeypatch)
    tid = runner.record_work_task(CO, STEP, DEPT, "Cora", "content_lead", output="Headline: ...",
                                  files=[{"name": "copy.html"}], assets=[], delegations=[])
    assert tid == "t1"
    t = tasks[0]
    assert t["title"] == "[Marketing] Write the headline and CTA"
    assert t["workspace_status"] == "active" and t["source"] == "delegation"
    assert t["assigned_to"] == "Cora" and t["department_id"] == "d1"
    assert t["output"]["deliverable"] == "Headline: ..." and t["output"]["initiative_step_id"] == "s1"


def test_a_second_run_of_the_same_step_updates_it_instead_of_adding_another(monkeypatch):
    tasks = _wire(monkeypatch)
    runner.record_work_task(CO, STEP, DEPT, "Cora", "content_lead", output="first", files=[], assets=[], delegations=[])
    runner.record_work_task(CO, STEP, DEPT, "Cora", "content_lead", output="second", files=[], assets=[], delegations=[])
    assert len(tasks) == 1 and tasks[0]["output"]["deliverable"] == "second"


def test_a_failure_to_record_never_breaks_the_step(monkeypatch):
    import app.db.client as client

    class Boom:
        def table(self, _name):
            raise RuntimeError("database down")

    monkeypatch.setattr(client, "supabase", Boom())
    assert runner.record_work_task(CO, STEP, DEPT, "Cora", "content_lead", output="x",
                                   files=[], assets=[], delegations=[]) is None


def test_an_id_that_is_not_a_workspace_touches_nothing(monkeypatch):
    import app.db.client as client

    class Boom:
        def table(self, _name):
            raise AssertionError("must not query")

    monkeypatch.setattr(client, "supabase", Boom())
    assert runner.record_work_task("tenant-1", STEP, DEPT, "Cora", "content_lead", output="x",
                                   files=[], assets=[], delegations=[]) is None
