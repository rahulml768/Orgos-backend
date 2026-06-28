"""
Approval Service — human-in-the-loop for risky agent actions.

Workflow gates pause the engine until a human approves on the Approvals page.
There is no timeout — a user can return hours later and the run resumes from
the same gate. On rejection the workflow service builds a revised plan.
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
            try:
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_requested",
                    f"Approval requested: {title}",
                    actor_type="agent" if created_by else "system",
                    actor_name=created_by,
                    entity_type="approval",
                    entity_id=row.get("id"),
                    payload={"type": type, "risk_level": risk_level, **(payload or {})},
                    workflow_run_id=(payload or {}).get("workflow_run_id"),
                    department_id=department_id,
                )
            except Exception as e:
                log.warning(f"approval audit failed: {e}")
        return row

    def review_approval(
        self, approval_id: str, company_id: str, status: str, feedback: str | None = None
    ) -> dict | None:
        """Approve/reject. On approve, execute the stored action and resume workflows."""
        approval = self._approvals.get_by_id(approval_id, company_id)
        if not approval:
            return None

        if (approval.get("status") or "").lower() != "pending":
            log.info(f"Approval {approval_id} already {approval.get('status')} — no-op")
            return approval

        updated = self._approvals.review(approval_id, company_id, status, feedback)
        log.info(f"Approval {approval_id} -> {status}")

        payload = dict(approval.get("payload") or {})
        workflow_run_id = payload.get("workflow_run_id")

        if status == "approved":
            result = self._execute_approved(approval)
            payload["execution_result"] = result
            try:
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Approved: {approval.get('title', 'request')}",
                    actor_type="user",
                    entity_type="approval",
                    entity_id=approval_id,
                    payload={"status": status, "feedback": feedback, "type": approval.get("type")},
                    workflow_run_id=workflow_run_id,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"approval review audit failed: {e}")
            try:
                self._approvals._db.table("approvals").update(
                    {"payload": payload}
                ).eq("id", approval_id).eq("company_id", company_id).execute()
            except Exception as e:
                log.warning(f"Could not persist execution result: {e}")
            if updated is not None:
                updated["execution_result"] = result

            if workflow_run_id:
                try:
                    from app.services.workflow_service import WorkflowService
                    wf = WorkflowService()
                    wf_run = wf.resume_from_approval(
                        approval, approved=True, feedback=feedback,
                    )
                    if updated is not None:
                        updated["workflow_run"] = wf_run
                        if wf_run:
                            updated["workflow_resumed"] = True
                    self._notify_chat_workflow_update(
                        company_id, wf_run, approved=True,
                    )
                except Exception as e:
                    log.error(f"Workflow resume failed for approval {approval_id}: {e}")
                    if updated is not None:
                        updated["workflow_resume_error"] = str(e)[:200]

        elif status == "rejected":
            try:
                from app.services.learning_service import LearningService
                LearningService().capture_approval_rejection(
                    company_id, approval, feedback,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"rejection learning capture failed: {e}")
            try:
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Rejected: {approval.get('title', 'request')}",
                    actor_type="user",
                    entity_type="approval",
                    entity_id=approval_id,
                    payload={"status": status, "feedback": feedback, "type": approval.get("type")},
                    workflow_run_id=payload.get("workflow_run_id"),
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"approval reject audit failed: {e}")
            if workflow_run_id:
                try:
                    from app.services.workflow_service import WorkflowService
                    wf = WorkflowService()
                    wf.resume_from_approval(
                        approval, approved=False, feedback=feedback,
                    )
                    replan = wf.replan_after_rejection(
                        company_id, workflow_run_id, feedback,
                    )
                    if updated is not None:
                        updated["workflow_replan"] = replan
                        if replan:
                            payload["workflow_replan"] = replan
                            try:
                                self._approvals._db.table("approvals").update(
                                    {"payload": payload}
                                ).eq("id", approval_id).eq("company_id", company_id).execute()
                            except Exception as e:
                                log.warning(f"Could not persist replan on approval: {e}")
                except Exception as e:
                    log.error(f"Workflow reject/replan failed for {approval_id}: {e}")
                    if updated is not None:
                        updated["workflow_replan_error"] = str(e)[:200]

        return updated

    def _notify_chat_workflow_update(
        self,
        company_id: str,
        wf_run: dict | None,
        *,
        approved: bool,
    ) -> None:
        """Post workflow progress into the linked chat session after approval."""
        if not wf_run:
            return
        ctx = (wf_run.get("state") or {}).get("context") or {}
        session_id = ctx.get("chat_session_id")
        if not session_id:
            return
        try:
            from app.repositories.chat_repository import (
                ChatMessageRepository,
                ChatSessionRepository,
            )
            from app.services.workflow_service import WorkflowService

            wf = WorkflowService()
            run_id = wf_run.get("id")
            if run_id:
                wf_run = wf.get_run(company_id, run_id, include_audit=False) or wf_run

            sessions = ChatSessionRepository()
            if not sessions.belongs_to_company(session_id, company_id):
                return
            started = wf.workflow_started_payload(wf_run)
            status = wf_run.get("status") or ""
            if approved:
                if status == "waiting_approval":
                    content = "Approved — still one more gate before we continue."
                elif status in ("completed", "failed", "cancelled"):
                    content = f"Workflow finished with status: {status.replace('_', ' ')}."
                else:
                    content = "Approved — the team is continuing the workflow."
            else:
                content = "Rejected — the workflow was stopped."
            ChatMessageRepository().add(
                session_id,
                "assistant",
                content,
                metadata={"workflow_started": started},
            )
            sessions.touch(session_id)
        except Exception as e:
            log.warning(f"chat workflow notify failed: {e}")

    # ── Execution dispatcher (type -> handler) ────────────────────────────────

    def _execute_approved(self, approval: dict) -> dict:
        type_ = approval.get("type", "")
        payload = dict(approval.get("payload") or {})
        if approval.get("company_id"):
            payload["company_id"] = approval.get("company_id")
        try:
            if type_ == "workflow_gate":
                return {
                    "status": "workflow_resumed",
                    "workflow_run_id": payload.get("workflow_run_id"),
                }
            if type_ == "ads_campaign":
                return self._execute_ads_campaign(payload)
            if type_ == "agent_review":
                return {
                    "status": "agent_review_approved",
                    "message": "Human approved this agent action. The agent may proceed.",
                    "summary": payload.get("summary"),
                }
            return {"status": "no_executor", "message": f"No executor wired for type '{type_}'."}
        except Exception as e:
            log.error(f"Approval execution failed [{type_}]: {e}")
            return {"status": "error", "message": str(e)}

    def _execute_ads_campaign(self, payload: dict) -> dict:
        platform = payload.get("platform", "unknown")
        budget = payload.get("budget")
        company_id = payload.get("company_id")
        if company_id and budget is not None:
            from app.services.guardrail_service import GuardrailService
            gsvc = GuardrailService()
            verdict = gsvc.check_paid_spend(company_id, budget)
            if not verdict.get("allowed"):
                return {"status": "blocked", "error": verdict.get("reason"), "platform": platform}
            gsvc.log_paid_spend_approved(
                company_id, verdict.get("amount_inr"),
                {"platform": platform, "approval_id": payload.get("approval_id")},
            )
        log.info(f"[ads] approved campaign on {platform}, budget={budget} -> queued for launch")
        return {
            "status": "queued",
            "platform": platform,
            "budget": budget,
            "message": f"Campaign approved and queued to launch on {platform}.",
        }
