"""
Approval Service - human-in-the-loop for risky agent actions.

Workflow gates pause the engine until a human approves on the Approvals page.
There is no timeout - a user can return hours later and the run resumes from
the same gate. On rejection the workflow service builds a revised plan.
"""

from app.repositories.approval_repository import ApprovalRepository
from app.repositories.department_authority_repository import DepartmentAuthorityRepository
from app.repositories.company_repository import CompanyRepository
from app.repositories.user_repository import UserRepository
from app.services.rbac_service import RbacService
from app.core.logger import get_logger

log = get_logger(__name__)


class ApprovalService:

    def __init__(self):
        self._approvals = ApprovalRepository()
        self._authorities = DepartmentAuthorityRepository()
        self._companies = CompanyRepository()
        self._users = UserRepository()
        self._rbac = RbacService()

    def _reviewer_name(self, reviewer_id: str | None) -> str | None:
        """An audit entry that cannot name its actor is not much of an audit trail."""
        if not reviewer_id:
            return None
        return self._users.get_display_names([reviewer_id]).get(str(reviewer_id))

    def get_approvals(
        self,
        company_id: str,
        status: str | None = None,
        *,
        user_id: str | None = None,
        rbac: dict | None = None,
    ) -> list:
        rows = self._approvals.get_by_company(company_id, status)
        if not rbac or rbac.get("is_full_access"):
            return rows
        uid = user_id or rbac.get("user_id")
        filtered = []
        for r in rows:
            stage = (r.get("approval_stage") or "ceo").lower()
            if stage == "department_authority" and r.get("assigned_to_user_id") == uid:
                filtered.append(r)
            elif stage == "ceo" and self._rbac.has_permission(rbac, "approvals.review_ceo"):
                filtered.append(r)
        return filtered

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
        expires_at: str | None = None,
    ) -> dict | None:
        """Create a pending approval gating an action. Returns the approval row.

        `expires_at` defaults per type - a social post is tied to a week's news and stops
        being worth publishing long before a landing page does. Pass it explicitly to
        override; the types with no natural shelf life (an agent review, a hiring step) get
        none. ApprovalSLA is what acts on it.
        """
        if expires_at is None:
            from app.services.approval_sla_service import expiry_for
            expires_at = expiry_for(type)
        row = self._approvals.create(
            company_id, title, type, payload,
            department_id=department_id, risk_level=risk_level, created_by=created_by,
            expires_at=expires_at,
        )
        if row:
            self._route_new_approval(company_id, department_id, row)
            row = self._approvals.get_by_id(row["id"], company_id) or row
            log.info(f"Approval requested: {type} '{title}' risk={risk_level} company={company_id}")
            # An approval is the one thing that actually needs the founder, so surface it in
            # Slack. Preferred: an interactive card they can approve/reject in place. If the
            # bot can't post it (no token / not this workspace), fall back to a plain nudge
            # that sends them to the app. Fire-and-forget.
            try:
                from app.services.slack_service import notify, post_approval_card
                from app.core.config import SLACK_APPROVALS_CHANNEL
                detail = self._approval_detail(type, payload)
                posted = post_approval_card(
                    company_id, approval_id=row["id"], title=title, risk=risk_level,
                    detail=detail, requested_by=created_by or "",
                    channel=SLACK_APPROVALS_CHANNEL,
                )
                if not posted:
                    who = f" (from {created_by})" if created_by else ""
                    notify(company_id,
                           f":hourglass_flowing_sand: *Approval needed*{who}\n{title}\n"
                           f"Risk: {risk_level}. Open Zavorik AI → Approvals to review.",
                           channel=SLACK_APPROVALS_CHANNEL)
            except Exception:
                pass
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

    @staticmethod
    def _approval_detail(type_: str, payload: dict) -> str:
        """A short human preview of what's being approved, for the Slack card - so the
        decision can be made from the message instead of opening the app. Draws from
        whichever field carries the substance for this approval type."""
        payload = payload or {}
        if type_ == "social_post":
            copy = (payload.get("post_copy") or "").strip()
            platform = (payload.get("platform") or "").strip()
            head = f"Post to {platform}:" if platform else "Post:"
            return f"{head}\n{copy[:600]}" if copy else head
        if type_ == "email_campaign":
            subj = (payload.get("subject_line") or "").strip()
            seg = (payload.get("segment") or "").strip()
            return f"Email: *{subj}*" + (f"\nSegment: {seg}" if seg else "")
        if type_ == "ads_campaign":
            plat = payload.get("platform") or "ads"
            budget = payload.get("budget")
            return f"Launch {plat} campaign" + (f" · budget {budget}" if budget is not None else "")
        # Generic: a summary if present, else nothing (the title already carries the gist).
        return (payload.get("summary") or "").strip()[:600]

    def _route_new_approval(
        self, company_id: str, department_id: str | None, row: dict,
    ) -> None:
        approval_id = row.get("id")
        if not approval_id:
            return
        head = None
        if department_id:
            head = self._authorities.get_department_head(company_id, department_id)
        if head and head.get("user_id"):
            self._approvals.update_routing(approval_id, company_id, {
                "approval_stage": "department_authority",
                "assigned_to_user_id": head["user_id"],
            })
            return
        company = self._companies.find_one(id=company_id)
        owner_id = company.get("owner_id") if company else None
        self._approvals.update_routing(approval_id, company_id, {
            "approval_stage": "ceo",
            "assigned_to_user_id": owner_id,
        })

    # Risk ranks, so "up to medium" is a comparison rather than a list to keep in sync.
    _RISK_ORDER = {"low": 1, "medium": 2, "high": 3}
    # Defaults when a department has set no authority of its own: a head may finalise
    # ordinary work, but anything that spends money or carries high risk reaches the
    # founder. Silence should never widen someone's authority.
    _DEFAULT_MAX_RISK = "medium"
    _DEFAULT_MAX_AMOUNT = 0.0

    def _within_department_authority(self, company_id: str, approval: dict) -> tuple[bool, str]:
        """Can the department head finalise this, or must the CEO see it?"""
        dept_id = approval.get("department_id")
        authority: dict = {}
        if dept_id:
            try:
                rows = (self._approvals._db.table("departments")
                        .select("approval_authority,name").eq("id", dept_id)
                        .limit(1).execute()).data or []
                if rows:
                    authority = rows[0].get("approval_authority") or {}
            except Exception as e:
                # Before migration 059 the column doesn't exist. Fail closed: the CEO
                # keeps seeing everything, which is the behaviour that existed before.
                log.debug(f"approval authority lookup failed: {e}")
                return False, "department authority not configured"

        max_risk = str(authority.get("max_risk") or self._DEFAULT_MAX_RISK).lower()
        try:
            max_amount = float(authority.get("max_amount", self._DEFAULT_MAX_AMOUNT))
        except (TypeError, ValueError):
            max_amount = self._DEFAULT_MAX_AMOUNT

        risk = str(approval.get("risk_level") or "medium").lower()
        if self._RISK_ORDER.get(risk, 3) > self._RISK_ORDER.get(max_risk, 2):
            return False, f"{risk} risk exceeds this department's limit of {max_risk}"

        amount = self._approval_amount(approval)
        if amount is not None and amount > max_amount:
            return False, (f"spends {amount:g}, above the {max_amount:g} this department "
                           "can approve alone")
        return True, (f"{risk} risk"
                      + (f", {amount:g} spend" if amount is not None else ", no spend"))

    @staticmethod
    def _approval_amount(approval: dict) -> float | None:
        """Money at stake, if this approval spends any."""
        payload = approval.get("payload") or {}
        for key in ("budget", "amount", "total_budget", "spend", "value"):
            raw = payload.get(key)
            if raw is None:
                continue
            try:
                return float(str(raw).replace(",", "").strip())
            except (TypeError, ValueError):
                continue
        return None

    def review_approval(
        self,
        approval_id: str,
        company_id: str,
        status: str,
        feedback: str | None = None,
        *,
        reviewer_id: str | None = None,
        rbac: dict | None = None,
        edited_inputs: dict | None = None,
        via_slack: bool = False,
    ) -> dict | None:
        """Approve/reject. On approve, execute the stored action and resume workflows.

        via_slack means the decision came from a Slack approval card, which rewrites itself
        to the outcome - so the redundant Slack outcome nudge is suppressed to avoid a
        double post in the same channel."""
        approval = self._approvals.get_by_id(approval_id, company_id)
        if not approval:
            return None

        if rbac and reviewer_id:
            company = self._companies.find_one(id=company_id)
            owner_id = company.get("owner_id") if company else None
            if not self._rbac.can_review_approval(
                {**rbac, "user_id": reviewer_id}, approval, owner_id,
            ):
                from app.core.exceptions import ForbiddenException
                raise ForbiddenException("You cannot review this approval")

        if (approval.get("status") or "").lower() != "pending":
            log.info(f"Approval {approval_id} already {approval.get('status')} - no-op")
            return approval

        updated = self._approvals.review(
            approval_id, company_id, status, feedback, reviewer_id=reviewer_id,
        )
        log.info(f"Approval {approval_id} -> {status}")

        reviewer_name = self._reviewer_name(reviewer_id)
        stage = (approval.get("approval_stage") or "ceo").lower()

        # Department authority approved → final if it sits inside the authority their
        # department carries, otherwise up to the CEO. Escalating everything made the
        # head a speed bump rather than a decision-maker; escalating nothing would put
        # spend and high-risk actions beyond the founder's sight. The line between
        # those is what a department's authority actually means.
        if status == "approved" and stage == "department_authority":
            payload = dict(approval.get("payload") or {})
            payload["department_review"] = {
                "approved_by": reviewer_id,
                "feedback": feedback,
            }
            if edited_inputs:
                # The head's edits become the new baseline, whether this executes now
                # or the CEO reviews it next.
                payload["edited_inputs"] = {**(payload.get("edited_inputs") or {}), **edited_inputs}
                payload["inputs"] = {**(payload.get("inputs") or {}), **edited_inputs}

            within, reason = self._within_department_authority(company_id, approval)
            if not within:
                company = self._companies.find_one(id=company_id)
                owner_id = company.get("owner_id") if company else None
                payload["escalated_because"] = reason
                self._approvals.update_routing(approval_id, company_id, {
                    "approval_stage": "ceo",
                    "assigned_to_user_id": owner_id,
                    "status": "pending",
                    "payload": payload,
                })
                log.info(f"Approval {approval_id} escalated to CEO - {reason}")
                return self._approvals.get_by_id(approval_id, company_id)

            # Final at the department: record the decision and fall through to execute.
            payload["decided_at_department"] = True
            self._approvals.update_routing(approval_id, company_id, {"payload": payload})
            approval = {**approval, "payload": payload}
            log.info(f"Approval {approval_id} finalised by department authority - {reason}")

        payload = dict(approval.get("payload") or {})
        workflow_run_id = payload.get("workflow_run_id")

        if status == "approved":
            if stage != "ceo" and (approval.get("approval_stage") or "").lower() != "ceo":
                return updated
            result = self._execute_approved(approval)
            payload["execution_result"] = result
            # Tell Slack the outcome - an approval nudge without a resolution leaves the
            # team wondering. Skip it when the decision came from a Slack card, which already
            # rewrites itself to the outcome. Fire-and-forget.
            if not via_slack:
                try:
                    from app.services.slack_service import notify
                    from app.core.config import SLACK_APPROVALS_CHANNEL
                    st = result.get("status", "done")
                    notify(company_id,
                           f":white_check_mark: *Approved:* {approval.get('title', 'request')}"
                           f" - {st.replace('_', ' ')}.",
                           channel=SLACK_APPROVALS_CHANNEL)
                except Exception:
                    pass
            # Combine any manager edits (stored earlier) with the CEO's own edits.
            combined_edits = {**(payload.get("edited_inputs") or {}), **(edited_inputs or {})}
            if combined_edits and stage == "ceo":
                payload["edited_inputs"] = combined_edits
            try:
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Approved: {approval.get('title', 'request')}",
                    actor_type="user",
                    actor_id=reviewer_id,
                    actor_name=reviewer_name,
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

            if workflow_run_id and approval.get("type") == "human_task_review":
                try:
                    from app.services.workflow_service import WorkflowService
                    output = (combined_edits or {}).get("output", payload.get("submitted_output"))
                    task = {
                        "id": payload.get("task_id"),
                        "workflow_run_id": workflow_run_id,
                        "workflow_step_id": payload.get("workflow_step_id"),
                        "assigned_to": None,
                        "output": output,
                    }
                    wf_run = WorkflowService().resume_from_human_task(task)
                    if updated is not None:
                        updated["workflow_run"] = wf_run
                        if wf_run:
                            updated["workflow_resumed"] = True
                except Exception as e:
                    log.error(f"Workflow resume (human_task_review) failed for approval {approval_id}: {e}")
                    if updated is not None:
                        updated["workflow_resume_error"] = str(e)[:200]
            elif workflow_run_id:
                try:
                    from app.services.workflow_service import WorkflowService
                    wf = WorkflowService()
                    wf_run = wf.resume_from_approval(
                        approval, approved=True, feedback=feedback,
                        edited_inputs=combined_edits if stage == "ceo" else None,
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

        elif status == "rejected" and approval.get("type") == "human_task_review":
            try:
                from app.services.task_service import TaskService
                task_id = payload.get("task_id")
                if task_id:
                    TaskService().update_task(task_id, company_id, {"status": "in_progress"})
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Rejected: {approval.get('title', 'request')}",
                    actor_type="user",
                    actor_id=reviewer_id,
                    actor_name=reviewer_name,
                    entity_type="approval",
                    entity_id=approval_id,
                    payload={"status": status, "feedback": feedback, "type": approval.get("type")},
                    workflow_run_id=workflow_run_id,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"human_task_review reject handling failed: {e}")

        elif status == "rejected":
            try:
                from app.services.learning_service import LearningService
                LearningService().capture_approval_rejection(
                    company_id, approval, feedback,
                    department_id=approval.get("department_id"),
                )
            except Exception as e:
                log.warning(f"rejection learning capture failed: {e}")
            if not via_slack:
                try:
                    from app.services.slack_service import notify
                    from app.core.config import SLACK_APPROVALS_CHANNEL
                    notify(company_id,
                           f":x: *Rejected:* {approval.get('title', 'request')}"
                           + (f" - {feedback[:120]}" if feedback else ""),
                           channel=SLACK_APPROVALS_CHANNEL)
                except Exception:
                    pass
            try:
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "approval_reviewed",
                    f"Rejected: {approval.get('title', 'request')}",
                    actor_type="user",
                    actor_id=reviewer_id,
                    actor_name=reviewer_name,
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
                    content = "Approved - still one more gate before we continue."
                elif status in ("completed", "failed", "cancelled"):
                    content = f"Workflow finished with status: {status.replace('_', ' ')}."
                else:
                    content = "Approved - the team is continuing the workflow."
            else:
                content = "Rejected - the workflow was stopped."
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
            if type_ == "human_task_review":
                return {
                    "status": "human_task_review_approved",
                    "task_id": payload.get("task_id"),
                    "workflow_run_id": payload.get("workflow_run_id"),
                }
            if type_ == "hiring_step_action":
                # Anything a candidate can see waits for a person. The step recorded what
                # it wanted; approving is what makes it happen.
                from app.services.hiring.automation import HiringAutomation

                return HiringAutomation().execute_approved(payload)
            if type_ == "social_post":
                return self._execute_social_post(payload)
            if type_ == "multi_channel_post":
                return self._execute_multi_channel_post(payload)
            if type_ == "email_campaign":
                return self._execute_email_campaign(payload)
            if type_ == "outreach_email":
                return self._execute_outreach_email(payload)
            if type_ == "outreach_sequence":
                return self._execute_outreach_sequence(payload)
            if type_ == "blog_publish":
                return self._execute_blog_publish(payload)
            if type_ == "landing_page_publish":
                return self._execute_landing_page_publish(payload)
            return {"status": "no_executor", "message": f"No executor wired for type '{type_}'."}
        except Exception as e:
            log.error(f"Approval execution failed [{type_}]: {e}")
            return {"status": "error", "message": str(e)}

    def _execute_ads_campaign(self, payload: dict) -> dict:
        """Launch an approved paid campaign. Runs ONLY after human approval and a spend-cap
        check, then attempts the real launch through the connected ad platform via the same
        dynamic discovery path the social/email publishers use. Honest by construction: if
        the platform isn't connected, or doesn't expose a create-campaign action, or the API
        rejects it, it says so and hands back the plan to launch manually - it never claims a
        campaign is live that isn't, because that would be spending (or pretending to spend)
        real money on a lie."""
        platform = payload.get("platform") or "google_ads"
        budget = payload.get("budget")
        company_id = payload.get("company_id")
        objective = (payload.get("objective") or payload.get("goal") or "").strip()
        audience = (payload.get("audience") or "").strip()

        # 1. Spend guardrail - the hard cap on how much can go out unattended.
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

        # 2. Can't launch what isn't connected.
        from app.utils.provider_utils import is_provider_connected
        from app.repositories.integration_repository import IntegrationRepository
        if not (company_id and is_provider_connected(IntegrationRepository(), company_id, platform)):
            return {
                "status": "not_connected", "platform": platform, "budget": budget,
                "message": (f"{platform.replace('_',' ').title()} isn't connected, so I can't "
                            "launch this automatically. The plan is ready - connect it in "
                            "Integrations and I'll launch + monitor it, or set it up on the "
                            "platform yourself and I'll watch the spend."),
            }

        # 3. Attempt the real launch via discovery (finds the create-campaign action for the
        # platform and fills its props). Money-touching, so every non-success is reported
        # honestly rather than dressed up as launched.
        goal = (f"Create and launch a {platform.replace('_',' ')} advertising campaign. "
                f"Objective: {objective or 'drive results'}. Budget: {budget}. "
                f"Target audience: {audience or 'the core audience'}.")
        try:
            from app.services.integration_discovery_service import IntegrationDiscoveryService
            res = IntegrationDiscoveryService().run_for_goal(company_id, platform, goal)
        except Exception as e:
            log.error(f"[ads] launch failed: {e}")
            return {"status": "error", "platform": platform, "message": str(e)}

        if res.get("no_action"):
            return {
                "status": "launch_unavailable", "platform": platform, "budget": budget,
                "message": (f"{platform.replace('_',' ').title()} is connected, but it doesn't "
                            "expose a create-campaign action through the integration, so it "
                            "can't be launched from here. The full plan is ready - create the "
                            "campaign on the platform directly and I'll monitor it and "
                            "auto-pause it if it starts to bleed."),
            }
        if not res.get("success"):
            return {"status": "not_launched", "platform": platform, "budget": budget,
                    "error": res.get("error"),
                    "message": (f"Couldn't launch on {platform.replace('_',' ')}: "
                                f"{res.get('error') or 'the platform rejected it'}. The plan is "
                                "ready to launch manually.")}
        log.info(f"[ads] launched campaign on {platform}, budget={budget}")
        return {
            "status": "launched", "platform": platform, "budget": budget,
            "link": res.get("link"),
            "message": res.get("message") or f"Campaign launched on {platform.replace('_',' ')}.",
        }

    # A personal-profile post action per platform. The generic discovery LLM sometimes
    # picks the ORGANISATION variant (which needs a company page id and posts nowhere the
    # user sees) - so for a personal post we call the personal action directly.
    _PERSONAL_POST_ACTIONS = {
        "linkedin": ("linkedin-create-text-post-user",
                     lambda copy: {"text": copy, "visibility": "PUBLIC"}),
    }

    def _execute_multi_channel_post(self, payload: dict) -> dict:
        """One piece of content, every channel it was written for, one decision.

        Previously a single "Feature Launch" produced three separate `social_post`
        approvals - linkedin, instagram, twitter - so the founder made the same call three
        times, and in the real queue they approved none of them. This carries the variants
        together.

        Per-channel outcomes are reported individually and a partial success stays a partial
        success: LinkedIn going live must not be reported as "posted everywhere", and one
        channel refusing must not discard the two that worked. Each variant reuses
        _execute_social_post, so an approved multi-channel publish and a single one cannot
        drift apart.
        """
        company_id = payload.get("company_id")
        variants = [v for v in (payload.get("variants") or []) if isinstance(v, dict)]
        if not company_id or not variants:
            return {"status": "error", "message": "missing company or variants"}

        results, live, failed = [], [], []
        for v in variants:
            platform = (v.get("platform") or "").strip().lower()
            res = self._execute_social_post({
                "company_id": company_id, "platform": platform,
                "post_copy": v.get("post_copy") or payload.get("post_copy") or "",
            })
            ok = res.get("status") in ("published", "submitted_unverified", "success")
            (live if ok else failed).append(platform)
            results.append({"platform": platform, "status": res.get("status"),
                            "link": res.get("link"),
                            "error": res.get("error") or (None if ok else res.get("message"))})
            item_id = v.get("calendar_item_id")
            if item_id and ok:
                try:
                    # published_at is stamped by update_item when status becomes published.
                    from app.services.calendar_service import CalendarService
                    CalendarService().update_item(company_id, item_id,
                                                  {"status": "published"})
                except Exception as e:
                    log.warning(f"[social] calendar not updated for {item_id}: {e}")

        if live and failed:
            status, message = "partially_published", (
                f"Published to {', '.join(live)}. Could NOT publish to {', '.join(failed)} - "
                f"see per-channel errors.")
        elif live:
            status, message = "published", f"Published to {', '.join(live)}."
        else:
            status, message = "not_published", (
                f"Could not publish to any channel ({', '.join(failed)}).")
        log.info(f"[social] multi-channel: {status} live={live} failed={failed}")
        return {"status": status, "message": message, "channels": results}

    def _execute_social_post(self, payload: dict) -> dict:
        """Publish an approved social post via the existing Pipedream integration (free,
        already connected) - never a paid aggregator. Honest by construction: a bare
        {"success": true} with no post URN is NOT treated as published, because LinkedIn
        connected without posting permission returns exactly that while nothing appears.
        """
        company_id = payload.get("company_id")
        platform = (payload.get("platform") or "").strip().lower()
        copy = (payload.get("post_copy") or "").strip()
        if not company_id or not platform or not copy:
            return {"status": "error", "message": "missing platform or post copy"}

        try:
            direct = self._PERSONAL_POST_ACTIONS.get(platform)
            if direct:
                # Deterministic: personal-profile action with the exact props it needs.
                import asyncio
                from app.services.integration_action_service import IntegrationActionService
                action_key, props_fn = direct
                res = asyncio.run(IntegrationActionService().execute(
                    company_id, platform, action_key, props_fn(copy)))
                res.setdefault("link", None)
            else:
                from app.services.integration_discovery_service import IntegrationDiscoveryService
                res = IntegrationDiscoveryService().run_for_goal(
                    company_id, platform, goal=f"Publish this post to {platform}:\n\n{copy}")
        except Exception as e:
            log.error(f"[social] publish failed: {e}")
            return {"status": "error", "message": str(e)}

        if not res.get("success"):
            return {"status": "not_published", "platform": platform,
                    "error": res.get("error") or "could not publish",
                    "needs_reconnect": res.get("needs_reconnect", False)}

        # Proof it actually posted: either a post URL/URN, or Pipedream's own confirmation
        # ($summary, e.g. "Successfully created a new Post as User"). Many post components
        # return the summary but no URN - that summary IS the confirmation. Only when there
        # is neither do we stay cautious rather than claim a publish that may not have run.
        link = res.get("link") or self._extract_post_url(res.get("data"))
        summary = res.get("summary")
        confirmed = bool(summary and any(
            w in summary.lower() for w in ("success", "created", "posted", "published")))
        if not link and not confirmed:
            log.warning(f"[social] {platform} action returned success but no proof")
            return {
                "status": "submitted_unverified", "platform": platform,
                "message": (f"Submitted to {platform}, but it returned no confirmation - I "
                            "can't confirm it went live. Check your profile; if it's not "
                            f"there, reconnect {platform.title()} granting POST permission."),
            }
        log.info(f"[social] published approved post to {platform}: {link or summary}")
        return {"status": "published", "platform": platform, "link": link,
                "message": summary or res.get("message")}

    @staticmethod
    def _extract_post_url(data) -> str | None:
        """A real post id/URN/URL out of a provider response, if present."""
        import re
        blob = str(data)
        m = re.search(r"urn:li:(?:share|ugcPost|activity):\d+", blob)
        if m:
            return m.group(0)
        m = re.search(r"https?://[^\s\"']+", blob)
        return m.group(0) if m else None

    def _execute_landing_page_publish(self, payload: dict) -> dict:
        """Take an approved landing page live so it can start capturing leads."""
        company_id = payload.get("company_id")
        page_id = payload.get("page_id")
        if not company_id or not page_id:
            return {"status": "error", "message": "page_id is required"}
        try:
            from app.repositories.landing_page_repository import LandingPageRepository
            repo = LandingPageRepository()
            if not repo.get_by_id(page_id, company_id):
                return {"status": "error", "message": "that draft no longer exists"}
            published = repo.publish(page_id, company_id)
            if not published:
                return {"status": "error", "message": "could not publish the page"}
        except Exception as e:
            log.error(f"[landing page] publish failed: {e}")
            return {"status": "error", "message": str(e)}

        slug = published.get("slug")
        log.info(f"[landing page] published /p/{slug}")
        return {"status": "published", "slug": slug, "title": published.get("title"),
                "url_path": f"/p/{slug}", "message": f"Live at /p/{slug}."}

    def _execute_blog_publish(self, payload: dict) -> dict:
        """Take an approved draft live on the site."""
        company_id = payload.get("company_id")
        post_id = payload.get("post_id")
        if not company_id or not post_id:
            return {"status": "error", "message": "post_id is required"}
        try:
            from app.repositories.blog_repository import BlogRepository
            repo = BlogRepository()
            post = repo.get_by_id(post_id, company_id)
            if not post:
                return {"status": "error", "message": "that draft no longer exists"}
            published = repo.publish(post_id, company_id)
            if not published:
                return {"status": "error", "message": "could not publish the draft"}
        except Exception as e:
            log.error(f"[blog] publish failed: {e}")
            return {"status": "error", "message": str(e)}

        slug = published.get("slug")
        log.info(f"[blog] published /blog/{slug}")
        return {"status": "published", "slug": slug, "title": published.get("title"),
                "url_path": f"/blog/{slug}",
                "message": f"Live at /blog/{slug}."}

    def _execute_outreach_sequence(self, payload: dict) -> dict:
        """Hand an approved person to the cold-email platform's campaign.

        The platform sends, paces and follows up from here - which is the point: warmup
        and inbox rotation are what keep mail out of spam, and neither is something to
        reimplement.
        """
        company_id = payload.get("company_id")
        provider = (payload.get("provider") or "").strip().lower()
        campaign_id = (payload.get("campaign_id") or "").strip()
        to = (payload.get("to") or "").strip()
        if not company_id or not provider or not to or not campaign_id:
            return {"status": "error",
                    "message": "provider, recipient and campaign id are all required"}

        try:
            from app.services.outreach_send_service import OutreachSendService
            import asyncio
            result = asyncio.run(OutreachSendService().push_to_sequence(
                company_id, provider,
                {"email": to, "name": payload.get("name"),
                 "company_name": payload.get("company_name")},
                campaign_id,
            ))
        except Exception as e:
            log.error(f"[outreach] sequence push failed: {e}")
            return {"status": "error", "message": str(e)}

        if not result.get("success"):
            return {"status": "not_added", "to": to, "provider": provider,
                    "error": result.get("error"),
                    "message": f"Approved, but the push failed: {result.get('error')}"}

        lead_id = payload.get("lead_id")
        if lead_id:
            try:
                from app.repositories.lead_repository import LeadRepository
                LeadRepository().update(lead_id, company_id, {"status": "contacted"})
            except Exception as e:
                log.warning(f"[outreach] lead status not updated: {e}")
        return {"status": "added_to_campaign", "to": to, "provider": provider,
                "campaign_id": campaign_id, "message": result.get("message")}

    def _execute_outreach_email(self, payload: dict) -> dict:
        """Send one approved outreach email to one person.

        Deliberately one recipient per approval, unlike a campaign blast. Cold outreach
        is the one send where a mistake is unrecoverable - you cannot unsend to a
        prospect - so each message is read by a human before it leaves, and a failure to
        send is reported rather than swallowed.
        """
        company_id = payload.get("company_id")
        to = (payload.get("to") or "").strip()
        subject = (payload.get("subject") or "").strip()
        body = (payload.get("body") or "").strip()
        if not company_id or not to or not subject or not body:
            return {"status": "error", "message": "recipient, subject and body are all required"}

        provider = (payload.get("provider") or "gmail").strip().lower()
        try:
            from app.services.integration_action_service import IntegrationActionService
            import asyncio
            result = asyncio.run(IntegrationActionService().execute(
                company_id, provider, f"{provider}-send-email",
                {"to": to, "subject": subject, "body": body, "bodyType": "plain"},
            ))
        except Exception as e:
            log.error(f"[outreach] send failed: {e}")
            return {"status": "error", "message": str(e)}

        if not result.get("success"):
            return {"status": "not_sent", "to": to, "provider": provider,
                    "error": result.get("error"),
                    "message": f"Approved, but the send failed: {result.get('error')}"}

        # Mark the lead as contacted so nobody emails them twice from a different screen.
        lead_id = payload.get("lead_id")
        if lead_id:
            try:
                from app.repositories.lead_repository import LeadRepository
                LeadRepository().update(lead_id, company_id, {"status": "contacted"})
            except Exception as e:
                log.warning(f"[outreach] lead status not updated: {e}")
        log.info(f"[outreach] sent to {to} via {provider}")
        return {"status": "sent", "to": to, "provider": provider,
                "message": f"Sent to {to}."}

    def _execute_email_campaign(self, payload: dict) -> dict:
        """Send an approved email via the connected provider (Gmail today, an ESP later),
        through the same Pipedream integration path - not a paid send service."""
        company_id = payload.get("company_id")
        esp = (payload.get("esp") or "gmail").strip().lower()
        subject = (payload.get("subject_line") or "").strip()
        segment = (payload.get("segment") or "").strip()
        if not company_id or not subject:
            return {"status": "error", "message": "missing subject"}
        # Gmail sends to a recipient, not a segment - so a true list blast needs a real
        # ESP (Mailchimp/SendGrid). Be honest about that rather than pretend a blast went.
        if esp in ("gmail", "google", "googlemail"):
            return {"status": "needs_esp", "esp": esp,
                    "message": ("Approved. Gmail can send individual emails, but a segment "
                                "blast needs an email platform (Mailchimp/SendGrid) "
                                "connected. Connect one to send to the whole list.")}
        try:
            from app.services.integration_discovery_service import IntegrationDiscoveryService
            res = IntegrationDiscoveryService().run_for_goal(
                company_id, esp,
                goal=f"Send the approved email campaign '{subject}' to segment: {segment}",
            )
        except Exception as e:
            log.error(f"[email] send failed: {e}")
            return {"status": "error", "message": str(e)}
        if not res.get("success"):
            return {"status": "not_sent", "esp": esp, "error": res.get("error")}
        return {"status": "sent", "esp": esp, "message": res.get("message")}
