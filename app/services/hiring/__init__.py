"""The hiring pipeline, split by the question each module answers.

    requisitions  What job are we hiring for, and is it already open?
    candidates    Who is in the pool, who applied, and what did the screen record?
    interviews    How did they do, and what are we offering?
    deployment    The approved hire becomes an employee, an invite or a subscription.
    careers       What the public can see, and what they can send us.
    reporting     Reading all of it back, without changing any of it.

Import the module you need. `HiringService` composes all six for callers that cross
several at once, and for everything written before the split.
"""

from app.services.hiring.candidates import CandidateService
from app.services.hiring.careers import CareersService
from app.services.hiring.deployment import DeploymentService
from app.services.hiring.facade import HiringService
from app.services.hiring.interviews import InterviewService
from app.services.hiring.reporting import ReportingService
from app.services.hiring.requisitions import RequisitionService

__all__ = [
    "HiringService",
    "RequisitionService",
    "CandidateService",
    "InterviewService",
    "DeploymentService",
    "CareersService",
    "ReportingService",
]
