"""Feature B (extended) - both the manager and the CEO can edit workflow inputs;
a manager's edits carry forward as the baseline the CEO reviews, and the CEO's
own edits win on top when both touch the same field."""

from app.services.workflow.approval_service import ApprovalService


class _FakeApprovalRepo:
    def __init__(self, approval):
        self._approval = dict(approval)
        self.routing_updates = []

    def get_by_id(self, approval_id, company_id):
        return dict(self._approval)

    def review(self, approval_id, company_id, status, feedback, *, reviewer_id=None):
        self._approval["status"] = status
        return dict(self._approval)

    def update_routing(self, approval_id, company_id, data):
        self.routing_updates.append(data)
        self._approval.update(data)
        return dict(self._approval)


class _FakeCompanyRepo:
    def find_one(self, id=None):
        return {"id": id, "owner_id": "ceo-user-1"}


class _FakeWorkflowService:
    instances = []

    def __init__(self):
        self.resume_calls = []
        _FakeWorkflowService.instances.append(self)

    def resume_from_approval(self, approval, *, approved, feedback=None, edited_inputs=None):
        self.resume_calls.append({"approved": approved, "edited_inputs": edited_inputs})
        return {"id": approval.get("payload", {}).get("workflow_run_id"), "status": "running"}


def _make_service(approval):
    svc = ApprovalService()
    svc._approvals = _FakeApprovalRepo(approval)
    svc._companies = _FakeCompanyRepo()
    return svc


def test_manager_edit_escalates_with_merged_inputs(monkeypatch):
    approval = {
        "id": "appr-1",
        "company_id": "co-1",
        "status": "pending",
        "approval_stage": "department_authority",
        "department_id": "dept-1",
        "payload": {"workflow_run_id": "run-1", "inputs": {"goal": "grow leads", "budget": 1000}},
    }
    svc = _make_service(approval)

    result = svc.review_approval(
        "appr-1", "co-1", "approved", "looks good",
        reviewer_id="manager-1", rbac=None, edited_inputs={"budget": 3000},
    )

    assert result["approval_stage"] == "ceo"
    assert result["payload"]["inputs"]["budget"] == 3000
    assert result["payload"]["inputs"]["goal"] == "grow leads"
    assert result["payload"]["edited_inputs"] == {"budget": 3000}


def test_ceo_edit_combines_with_manager_edit(monkeypatch):
    _FakeWorkflowService.instances.clear()

    approval = {
        "id": "appr-2",
        "company_id": "co-1",
        "status": "pending",
        "approval_stage": "ceo",
        "department_id": "dept-1",
        "type": "workflow_gate",
        "payload": {
            "workflow_run_id": "run-2",
            "inputs": {"goal": "grow leads", "budget": 3000},
            "edited_inputs": {"budget": 3000},  # manager already edited this
        },
    }
    svc = _make_service(approval)

    # Monkeypatch the lazy `from app.services.workflow.workflow_service import WorkflowService`
    # inside review_approval by patching the module it's imported from.
    import app.services.workflow.workflow_service as wf_module
    monkeypatch.setattr(wf_module, "WorkflowService", _FakeWorkflowService)

    svc.review_approval(
        "appr-2", "co-1", "approved", None,
        reviewer_id="ceo-user-1", rbac=None, edited_inputs={"goal": "grow enterprise leads"},
    )

    assert len(_FakeWorkflowService.instances) == 1
    call = _FakeWorkflowService.instances[0].resume_calls[0]
    assert call["edited_inputs"] == {"budget": 3000, "goal": "grow enterprise leads"}


def test_ads_manager_edits_are_visible_to_ceo_and_reach_executor(monkeypatch):
    approval = {"id": "ads-1", "company_id": "co", "status": "pending",
                "type": "ads_campaign", "approval_stage": "department_authority",
                "payload": {"budget": 1000, "budget_currency": "INR", "budget_period": "daily",
                            "ad_groups": [{"name": "Original"}], "sitelinks": [{"text": "Old"}]}}
    svc = _make_service(approval)
    monkeypatch.setattr(svc, "_reviewer_name", lambda _: "Reviewer")
    monkeypatch.setattr(svc, "_within_department_authority", lambda *a: (False, "Paid campaign needs CEO"))
    seen = []
    monkeypatch.setattr(svc, "_execute_approved", lambda ap: seen.append(ap["payload"]) or {"status": "created"})
    monkeypatch.setattr("app.services.company.audit_service.AuditService.log", lambda *a, **kw: None)
    manager = {"ad_groups": [{"name": "Hair"}, {"name": "Skin"}], "sitelinks": [],
               "budget": 3040, "budget_period": "monthly"}
    escalated = svc.review_approval("ads-1", "co", "approved", edited_inputs=manager, via_slack=True)
    assert escalated["payload"]["ad_groups"] == manager["ad_groups"]
    assert escalated["payload"]["budget_period"] == "monthly"
    assert seen == []
    svc.review_approval("ads-1", "co", "approved", edited_inputs={"conversion_goal": "Qualified enquiries"}, via_slack=True)
    assert seen[0]["ad_groups"] == manager["ad_groups"]
    assert seen[0]["budget"] == 3040 and seen[0]["budget_currency"] == "INR"
    assert seen[0]["sitelinks"] == []
    assert seen[0]["conversion_goal"] == "Qualified enquiries"
