from pydantic import BaseModel
from typing import Optional, Any


class CreateCalendarItemRequest(BaseModel):
    title: str
    content_type: str = "post"
    platform: Optional[str] = None
    status: str = "draft"
    scheduled_at: Optional[str] = None
    body: Optional[str] = None
    department_id: Optional[str] = None
    author_name: Optional[str] = None
    author_role: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None


class UpdateCalendarItemRequest(BaseModel):
    title: Optional[str] = None
    content_type: Optional[str] = None
    platform: Optional[str] = None
    status: Optional[str] = None
    scheduled_at: Optional[str] = None
    published_at: Optional[str] = None
    body: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None
