from pydantic import BaseModel
from typing import Optional


class CreateTaskRequest(BaseModel):
    title: str
    description: Optional[str] = None
    department_id: Optional[str] = None
    assigned_to: Optional[str] = None
    due_date: Optional[str] = None  # YYYY-MM-DD
    estimated_minutes: Optional[int] = None


class UpdateTaskRequest(BaseModel):
    status: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    assigned_to: Optional[str] = None
    due_date: Optional[str] = None  # YYYY-MM-DD
    estimated_minutes: Optional[int] = None
    # Free-form result the assignee submits when completing the task
    # (e.g. the campaign data update they made).
    output: Optional[dict] = None
