from pydantic import BaseModel
from typing import Optional


class UpdateApprovalRequest(BaseModel):
    status: str  # 'approved' | 'rejected'
    feedback: Optional[str] = None
