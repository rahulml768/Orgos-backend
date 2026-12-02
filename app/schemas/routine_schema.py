"""Request bodies for routines; validation of the schedule itself lives in routines.cadence."""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class CreateRoutineRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    brief: str = Field(..., min_length=1, max_length=10000)
    cadence: Literal["daily", "weekly", "monthly"]
    run_at: str = Field("09:00", max_length=16)
    timezone: Optional[str] = Field(None, max_length=64)     # the company's when omitted
    weekday: Optional[str] = Field(None, max_length=16)
    month_day: Optional[int] = Field(None, ge=1, le=28)
    team: Optional[str] = Field(None, max_length=60)


class RoutineActionRequest(BaseModel):
    action: Literal["start", "pause", "resume"]
