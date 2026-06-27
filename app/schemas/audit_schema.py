from pydantic import BaseModel
from typing import Optional


class ReverseActionRequest(BaseModel):
    actor_name: Optional[str] = None
