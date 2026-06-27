from typing import Any, Optional
from pydantic import BaseModel, Field


class StartWorkflowRequest(BaseModel):
    department_id: str
    slug: str
    inputs: dict[str, Any] = Field(default_factory=dict)


class SyncWorkflowTemplatesRequest(BaseModel):
    department: str = "Marketing"
