from pydantic import BaseModel
from typing import Optional


class CreateTaskRequest(BaseModel):
    title: str
    description: Optional[str] = None
    department_id: Optional[str] = None
    assigned_to: Optional[str] = None
    due_date: Optional[str] = None  # YYYY-MM-DD


class UpdateTaskRequest(BaseModel):
    status: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    assigned_to: Optional[str] = None
    due_date: Optional[str] = None  # YYYY-MM-DD
