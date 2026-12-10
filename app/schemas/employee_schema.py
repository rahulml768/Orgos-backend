from pydantic import BaseModel
from typing import Optional


class EmployeeChatMessageRequest(BaseModel):
    message: str
    session_id: Optional[str] = None


class DepartmentStandupRequest(BaseModel):
    department_id: Optional[str] = None


class OnboardingCorrectionRequest(BaseModel):
    note: str
