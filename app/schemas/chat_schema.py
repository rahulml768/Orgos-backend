from pydantic import BaseModel
from typing import Optional


class SendMessageRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    documents_enabled: bool = True   # memory / saved docs search
    auto_mode: bool = True           # agent tools (email, tasks, etc.)
    local_time: Optional[str] = None  # client's local datetime e.g. "Monday, 29 June 2026, 12:21 AM"
    confirm_agent_creation: bool = False  # user clicked "Create & run" on an agent proposal


class SaveMemoryRequest(BaseModel):
    content: str
    session_id: Optional[str] = None


class MessageFeedbackRequest(BaseModel):
    """A thumbs up/down on one of Alex's replies."""
    verdict: str            # "up" | "down"
    content: str            # the reply being rated
    session_id: Optional[str] = None


class ExecuteActionRequest(BaseModel):
    provider: str             # e.g. "gmail", "slack", "zoho_crm"
    action_name: str          # Pipedream action key e.g. "gmail-send-email"
    props: dict               # action-specific properties
    session_id: Optional[str] = None
    # Set when this send came FROM a playbook. A playbook's own use is not fresh evidence
    # for automating that playbook - without this it would count its own successes and
    # offer to automate something the founder is already happy to confirm each time.
    playbook_id: Optional[str] = None


class ResumeAfterConnectRequest(BaseModel):
    session_id: str
    provider: str
    documents_enabled: bool = True
    auto_mode: bool = True


class WorkflowIntakeSubmitRequest(BaseModel):
    session_id: Optional[str] = None
    department_id: str
    slug: str
    inputs: dict


class HireTermsIntakeSubmitRequest(BaseModel):
    session_id: Optional[str] = None
    requisition_id: str
    inputs: dict


class HiringProcessIntakeSubmitRequest(BaseModel):
    session_id: Optional[str] = None
    requisition_id: str
    #: [{key?, name, stage, owner?, required?, sla_days?, interview?{…}}] - the owner's
    #: own steps. Validated in HiringProcessService, which is also what the agent tools
    #: and the settings screen go through, so one definition of a valid step serves all
    #: three rather than a stricter model here and a looser one everywhere else.
    steps: list = []
    name: Optional[str] = ""
    save_as_default: bool = False


class WorkflowPlanApproveRequest(BaseModel):
    session_id: Optional[str] = None
    department_id: str
    plan: dict


class PinSessionRequest(BaseModel):
    pinned: bool
