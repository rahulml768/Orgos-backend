from pydantic import BaseModel
from typing import Any, Optional


class WorkspaceCompleteRequest(BaseModel):
    status: Optional[str] = "done"


class WorkspaceCommentRequest(BaseModel):
    content: str
