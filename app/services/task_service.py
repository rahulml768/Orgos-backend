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
                # AI touched this — route through a CEO review/edit gate before resuming.
                try:
                    from app.services.approval_service import ApprovalService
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
                    from app.services.workflow_service import WorkflowService
                    WorkflowService().resume_from_human_task({**updated, "company_id": company_id})
                except Exception as e:
                    log.error(f"Workflow resume failed for task {task_id}: {e}")
        return updated

    def request_assistance(self, task_id: str, company_id: str) -> str:
        """Draft a response from the most relevant AI agent in the task's
        department — the assignee reviews/edits it before submitting."""
        task = self._tasks.get_by_id(task_id, company_id)
        if not task:
            raise ValueError("Task not found")
        department_id = task.get("department_id")
        if not department_id:
            raise ValueError("Task has no department — cannot pick an AI helper")

        from app.repositories.agent_repository import AgentRepository
        from app.agents.registry import agent_for

        nodes = AgentRepository().get_by_department(department_id)
        if not nodes:
            raise ValueError("No AI agents available in this department")
        node = next((n for n in nodes if (n.get("role") or "").endswith("_director")), nodes[0])

        agent = agent_for(company_id, node, depth=0)
        task_text = task.get("description") or task.get("title") or ""
        result = agent.run(task_text, "")
        draft = (result.get("output") or "").strip()

        self._tasks.update(task_id, company_id, {"used_ai_assistance": True})
        return draft
