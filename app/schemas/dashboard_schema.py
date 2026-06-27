from pydantic import BaseModel
from typing import List, Optional


class DashboardStats(BaseModel):
    active_departments: int
    ai_employees: int
    pending_approvals: int
    tasks_in_progress: int


class DashboardDepartment(BaseModel):
    id: str
    name: str
    status: str
    employee_count: int


class DashboardApproval(BaseModel):
    id: str
    title: str
    type: str
    status: str
    department_name: Optional[str]
    created_by: Optional[str]
    created_at: str


class DashboardTask(BaseModel):
    id: str
    title: str
    status: str
    assigned_to: Optional[str]
    department_name: Optional[str]
    created_at: str


class DashboardResponse(BaseModel):
    stats: DashboardStats
    departments: List[dict]
    pending_approvals: List[dict]
    recent_tasks: List[dict]
