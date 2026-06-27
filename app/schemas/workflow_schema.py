from typing import Any, Optional
from pydantic import BaseModel, Field


class StartWorkflowRequest(BaseModel):
    department_id: str
    slug: str
    inputs: dict[str, Any] = Field(default_factory=dict)


class SyncWorkflowTemplatesRequest(BaseModel):
    department: str = "Marketing"


class RebuildPlanRequest(BaseModel):
    department_id: str
    plan: dict[str, Any]
    steps: list[dict[str, Any]]


class SaveWorkflowTemplateRequest(BaseModel):
    department_id: str
    plan: dict[str, Any]
    save_as_template: bool = True
