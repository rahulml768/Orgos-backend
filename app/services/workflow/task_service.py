from app.repositories.task_repository import TaskRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class TaskService:

    def __init__(self):
        self._tasks = TaskRepository()

    def get_tasks(self, company_id: str, status: str | None = None) -> list:
        return self._tasks.get_by_company(company_id, status)

    def get_task(self, task_id: str, company_id: str) -> dict | None:
        """Full task incl. the `output` deliverable (e.g. a delegated department's work)."""
        return self._tasks.get_by_id(task_id, company_id)

    def create_task(self, company_id: str, data: dict) -> dict:
        task = self._tasks.create(company_id, data)
        log.info(f"Task created: {task['id']} company={company_id}")
        return task

    def update_task(self, task_id: str, company_id: str, data: dict) -> dict | None:
        # 'completed' is the UI/agent word; storage uses 'done'.
        if data.get("status") == "completed":
            data = {**data, "status": "done"}
        was_done = data.get("status") == "done"
        updated = self._tasks.update(task_id, company_id, data)
        if updated and was_done and updated.get("workflow_run_id"):
            if updated.get("used_ai_assistance"):
                # AI touched this - route through a CEO review/edit gate before resuming.
                try:
                    from app.services.workflow.approval_service import ApprovalService
                    ApprovalService().request_approval(
                        company_id,
                        f"Review AI-assisted task: {updated.get('title', 'task')}",
                        "human_task_review",
                        {
                            "task_id": task_id,
                            "workflow_run_id": updated.get("workflow_run_id"),
                            "workflow_step_id": updated.get("workflow_step_id"),
                            "submitted_output": updated.get("output"),
                        },
                        risk_level="medium",
                        created_by="task_service",
                    )
                except Exception as e:
                    log.error(f"Could not create CEO review for AI-assisted task {task_id}: {e}")
            else:
                try:
                    from app.services.workflow.workflow_service import WorkflowService
                    WorkflowService().resume_from_human_task({**updated, "company_id": company_id})
                except Exception as e:
                    log.error(f"Workflow resume failed for task {task_id}: {e}")
        return updated

    @staticmethod
    def _assignee_role(company_id: str, task: dict) -> str | None:
        """The department role the task's assignee holds, if they are a person."""
        user_id = task.get("assigned_to")
        if not user_id:
            return None
        try:
            from app.repositories.department_authority_repository import (
                DepartmentAuthorityRepository,
            )
            for row in (DepartmentAuthorityRepository().get_active_for_user(company_id, user_id) or []):
                if row.get("department_id") == task.get("department_id"):
                    return (row.get("department_role") or "").strip().lower() or None
        except Exception:
            return None
        return None

    def request_assistance(self, task_id: str, company_id: str,
                           *, unattended: bool = False) -> str:
        """Draft a response from the most relevant AI agent in the task's
        department - the assignee reviews/edits it before submitting.

        `unattended` means nobody is waiting to answer: the assignee is absent and a
        workflow is blocked on this. Asking clarifying questions is the right move
        when a person is sitting there to answer them, and useless when there is no
        one - it turns "cover the work" into a note that helps nobody. In that mode
        the agent must produce the actual deliverable and name its assumptions.
        """
        task = self._tasks.get_by_id(task_id, company_id)
        if not task:
            raise ValueError("Task not found")
        department_id = task.get("department_id")
        if not department_id:
            raise ValueError("Task has no department - cannot pick an AI helper")

        from app.repositories.agent_repository import AgentRepository
        from app.agents.registry import agent_for

        nodes = AgentRepository().get_by_department(department_id)
        if not nodes:
            raise ValueError("No AI agents available in this department")

        # Cover someone with their counterpart, not with their manager. A director's
        # job is to delegate, so asking one to "do" a writing task returns a delegation
        # instruction rather than the writing - useless as a draft. Match the AI to the
        # role the assignee actually holds, and fall back to the director only when the
        # department has no such specialist.
        peer_role = self._assignee_role(company_id, task)
        node = None
        if peer_role:
            node = next((n for n in nodes if (n.get("role") or "").lower() == peer_role), None)
        if not node:
            node = next((n for n in nodes if (n.get("role") or "").endswith("_director")), nodes[0])

        agent = agent_for(company_id, node, depth=0)
        task_text = task.get("description") or task.get("title") or ""
        context = ""
        if unattended:
            context = (
                "The teammate this task belongs to is unavailable and a workflow is "
                "blocked waiting on it, so you are covering for them. NOBODY WILL ANSWER "
                "QUESTIONS: do not ask any, and do not return a list of things you need. "
                "Produce the finished deliverable itself, using the company context you "
                "already have to fill the gaps. Where you had to assume something that "
                "matters, state it in one short line at the end under 'Assumptions', so "
                "the reviewer can correct it - a stated assumption is useful, an unasked "
                "question is not."
            )
        result = agent.run(task_text, context)
        draft = (result.get("output") or "").strip()

        self._tasks.update(task_id, company_id, {"used_ai_assistance": True})
        return draft
