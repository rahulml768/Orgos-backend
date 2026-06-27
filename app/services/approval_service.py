"""
Approval Service — human-in-the-loop for risky agent actions.

Agents (e.g. the Marketing Director launching an ads campaign that spends money)
don't execute high-risk actions directly. They create an approval request with
the action stored in `payload`. A human reviews it on the Approvals page; on
approve, the stored action is dispatched and executed. This is the gate that
makes autonomous agents safe.
"""

from app.repositories.approval_repository import ApprovalRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class ApprovalService:

    def __init__(self):
        self._approvals = ApprovalRepository()

    def get_approvals(self, company_id: str, status: str | None = None) -> list:
        return self._approvals.get_by_company(company_id, status)

    def request_approval(
        self,
        company_id: str,
        title: str,
        type: str,
        payload: dict,
        *,
        department_id: str | None = None,
        risk_level: str = "medium",
        created_by: str | None = None,
    ) -> dict | None:
        """Create a pending approval gating an action. Returns the approval row."""
        row = self._approvals.create(
            company_id, title, type, payload,
            department_id=department_id, risk_level=risk_level, created_by=created_by,
        )
        if row:
            log.info(f"Approval requested: {type} '{title}' risk={risk_level} company={company_id}")
        return row

    def review_approval(
        self, approval_id: str, company_id: str, status: str, feedback: str | None = None
    ) -> dict | None:
        """Approve/reject. On approve, execute the stored action and record the result."""
        approval = self._approvals.get_by_id(approval_id, company_id)
        if not approval:
            return None

        updated = self._approvals.review(approval_id, company_id, status, feedback)
        log.info(f"Approval {approval_id} -> {status}")

        if status == "approved":
            result = self._execute_approved(approval)
            payload = dict(approval.get("payload") or {})
            payload["execution_result"] = result
            try:
                self._approvals._db.table("approvals").update(
                    {"payload": payload}
                ).eq("id", approval_id).eq("company_id", company_id).execute()
            except Exception as e:
                log.warning(f"Could not persist execution result: {e}")
            if updated is not None:
                updated["execution_result"] = result
            # Resume workflow if this approval was a workflow gate
            if payload.get("workflow_run_id"):
                try:
                    from app.services.workflow_service import WorkflowService
                    wf_run = WorkflowService().resume_from_approval(
                        approval, approved=True, feedback=feedback,
                    )
                    if updated is not None:
                        updated["workflow_run"] = wf_run
                except Exception as e:
                    log.warning(f"Workflow resume failed: {e}")
        elif status == "rejected":
            payload = approval.get("payload") or {}
            if payload.get("workflow_run_id"):
                try:
                    from app.services.workflow_service import WorkflowService
                    WorkflowService().resume_from_approval(
                        approval, approved=False, feedback=feedback,
                    )
                except Exception as e:
                    log.warning(f"Workflow cancel failed: {e}")
        return updated

    # ── Execution dispatcher (type -> handler) ────────────────────────────────

    def _execute_approved(self, approval: dict) -> dict:
        type_ = approval.get("type", "")
        payload = approval.get("payload") or {}
        try:
            if type_ == "workflow_gate":
                return {
                    "status": "workflow_resumed",
                    "workflow_run_id": payload.get("workflow_run_id"),
                }
            if type_ == "ads_campaign":
                return self._execute_ads_campaign(payload)
            # Future: "send_email" -> integration_action_service, etc.
            return {"status": "no_executor", "message": f"No executor wired for type '{type_}'."}
        except Exception as e:
            log.error(f"Approval execution failed [{type_}]: {e}")
            return {"status": "error", "message": str(e)}

    def _execute_ads_campaign(self, payload: dict) -> dict:
        """
        Launch an ads campaign on approval.

        Real ad-platform execution runs through Pipedream (Meta/Google Ads), which
        requires production mode. Until that's live this records the launch as
        'queued' — the seam where the Pipedream call plugs in is right here.
        """
        platform = payload.get("platform", "unknown")
        budget = payload.get("budget")
        log.info(f"[ads] approved campaign on {platform}, budget={budget} -> queued for launch")
        # TODO(prod): replace with integration_action_service ads run via Pipedream.
        return {
            "status": "queued",
            "platform": platform,
            "budget": budget,
            "message": f"Campaign approved and queued to launch on {platform}. "
                       "Will fire via Pipedream once ads integration is in production.",
        }
