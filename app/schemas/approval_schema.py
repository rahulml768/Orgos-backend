from pydantic import BaseModel
from typing import Optional


class UpdateApprovalRequest(BaseModel):
    status: str  # 'approved' | 'rejected'
    feedback: Optional[str] = None
    # Direct edits to the workflow run's input values (e.g. {"budget": 50000}).
    # A manager's edits carry forward as the baseline the CEO reviews; the CEO's
    # edits (if any) win on top, and are applied to the run once fully approved.
    edited_inputs: Optional[dict] = None
