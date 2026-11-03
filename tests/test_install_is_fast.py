"""Installing Marketing used to make ~100 database calls one after another before the founder's
"Continue" returned (about a minute on the server). The team now exists after a few calls; the
reporting lines and the shared workflow catalogue follow behind."""
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services.company.onboarding_service import OnboardingService
from app.services.workflow import workflow_service as wf

TEMPLATE = [{"name": f"P{i}", "role": r, "system_prompt": "x"} for i, r in enumerate(
    ["marketing_director", "campaign_manager", "content_writer", "seo_specialist"])]


def _service():
    s = OnboardingService.__new__(OnboardingService)
    s._template_repo = MagicMock()
    s._template_repo.get_template_with_employees.return_value = {
        "id": "t1", "name": "Marketing", "department_template_employees": TEMPLATE}
    s._dept_repo = MagicMock()
    s._dept_repo.get_by_company.return_value = []
    s._dept_repo.create.return_value = {"id": "d1", "name": "Marketing"}
    s._dept_employee_repo = MagicMock()
    s._kickoff_brand_voice = MagicMock()
    return s


def test_install_returns_before_the_wiring_and_writes_the_team_in_one_insert(monkeypatch):
    later, wired, started = [], [], []
    monkeypatch.setattr(OnboardingService, "_finish_installs_in_background",
                        classmethod(lambda cls, cid, finishing: later.append((cid, finishing))))
    monkeypatch.setattr("app.services.marketing_graph.wire_marketing_hierarchy", wired.append)
    monkeypatch.setattr("app.services.departments.marketing_setup.enqueue", started.append)

    s = _service()
    out = s.install_departments("co", ["t1"])

    assert [d["name"] for d in out] == ["Marketing"]
    assert s._dept_employee_repo.create_many.call_count == 1
    from app.services.departments.modules import keep
    wanted = [e["role"] for e in keep("Marketing", TEMPLATE, None)]
    assert [r["role"] for r in s._dept_employee_repo.create_many.call_args[0][0]] == wanted and wanted
    s._dept_employee_repo.create.assert_not_called()          # no one-row-at-a-time inserts
    assert wired == [] and started == []                      # nothing slow ran inside the request
    assert later == [("co", {"d1": "Marketing"})]             # ...it was handed on, with the team's id


def test_the_work_handed_on_wires_first_and_starts_the_foundation_last(monkeypatch):
    order = []
    monkeypatch.setattr("app.services.marketing_graph.wire_marketing_hierarchy", lambda d: order.append(("wire", d)))
    monkeypatch.setattr(wf, "WorkflowService", lambda: SimpleNamespace(
        sync_marketing_templates=lambda: order.append(("sync",))))
    monkeypatch.setattr("app.services.departments.marketing_setup.enqueue", lambda c: order.append(("foundation", c)))
    monkeypatch.setattr("app.agents.ceo.agent._invalidate_snapshot", lambda c: order.append(("snapshot", c)))

    OnboardingService._finish_installs("co", {"d1": "Marketing"})

    assert order == [("wire", "d1"), ("sync",), ("foundation", "co"), ("snapshot", "co")]


def test_a_failed_wiring_does_not_stop_the_foundation(monkeypatch):
    started = []
    def boom(_d): raise RuntimeError("db hiccup")
    monkeypatch.setattr("app.services.marketing_graph.wire_marketing_hierarchy", boom)
    monkeypatch.setattr("app.services.departments.marketing_setup.enqueue", started.append)
    monkeypatch.setattr("app.agents.ceo.agent._invalidate_snapshot", lambda c: None)

    OnboardingService._finish_installs("co", {"d1": "Marketing"})

    assert started == ["co"]


def test_the_shared_workflow_catalogue_is_synced_once_per_process(monkeypatch):
    svc = wf.WorkflowService.__new__(wf.WorkflowService)
    calls = []
    monkeypatch.setattr(wf.WorkflowService, "_synced", {})
    monkeypatch.setattr(wf.WorkflowService, "_sync_department_templates_now",
                        lambda self, name, seeds: calls.append(name) or 21)

    assert svc._sync_department_templates("Marketing", []) == 21
    assert svc._sync_department_templates("Marketing", []) == 21   # second install: no database work
    assert calls == ["Marketing"]
