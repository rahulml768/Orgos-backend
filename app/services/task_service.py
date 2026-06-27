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
        return self._tasks.update(task_id, company_id, data)
