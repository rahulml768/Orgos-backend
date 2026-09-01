"""Feature B - CEO can edit workflow run inputs when approving."""

from app.services.workflow.workflow_service import WorkflowService


class _FakeRepo:
    def __init__(self, run):
        self._run = dict(run)
        self.updates = []

    def get_run(self, run_id, company_id):
        return dict(self._run)

    def update_run(self, run_id, company_id, data):
        self.updates.append(data)
        self._run.update(data)
        return dict(self._run)


class _FakeEngine:
    def __init__(self):
        self.calls = []

    def resume_after_approval(self, run_id, company_id, *, approved, feedback=None, approval_id=None):
        self.calls.append({"run_id": run_id, "approved": approved, "approval_id": approval_id})
        return None

    def _load_template_for_run(self, run):
        return None

    def _enrich_run(self, run, template, **kwargs):
        return run


def _make_service(run):
    svc = WorkflowService()
    svc._repo = _FakeRepo(run)
    svc._engine = _FakeEngine()
    return svc


def test_edited_inputs_merge_into_run_before_resume():
    run = {"id": "run-1", "inputs": {"goal": "grow leads", "budget": 1000}}
    svc = _make_service(run)

    approval = {
        "id": "appr-1",
        "company_id": "co-1",
        "payload": {"workflow_run_id": "run-1"},
    }
    svc.resume_from_approval(
        approval, approved=True, feedback=None, edited_inputs={"budget": 5000},
    )

    assert svc._repo._run["inputs"]["budget"] == 5000
    assert svc._repo._run["inputs"]["goal"] == "grow leads"  # untouched keys survive
    assert svc._engine.calls[0]["approved"] is True


def test_no_edited_inputs_leaves_run_untouched():
    run = {"id": "run-2", "inputs": {"goal": "grow leads"}}
    svc = _make_service(run)

    approval = {"id": "appr-2", "company_id": "co-1", "payload": {"workflow_run_id": "run-2"}}
    svc.resume_from_approval(approval, approved=True, feedback=None, edited_inputs=None)

    assert svc._repo.updates == []
    assert svc._repo._run["inputs"] == {"goal": "grow leads"}


def test_rejected_approval_does_not_apply_edits():
    run = {"id": "run-3", "inputs": {"budget": 1000}}
    svc = _make_service(run)

    approval = {"id": "appr-3", "company_id": "co-1", "payload": {"workflow_run_id": "run-3"}}
    svc.resume_from_approval(
        approval, approved=False, feedback="not now", edited_inputs={"budget": 9999},
    )

    assert svc._repo._run["inputs"]["budget"] == 1000
