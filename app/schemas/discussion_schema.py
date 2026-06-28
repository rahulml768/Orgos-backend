from pydantic import BaseModel
from typing import Optional


class CreateChannelRequest(BaseModel):
    name: str
    department_id: Optional[str] = None


class PostMessageRequest(BaseModel):
    content: str
