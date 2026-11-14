from pydantic import BaseModel
from typing import Optional


class ReviseApprovalRequest(BaseModel):
    """Change what is being approved without deciding it.

    One of the two, not both. `body` is the founder's own text and is taken literally -
    what they typed is what goes out. `instruction` is a change described in words ("say
    Friday not Thursday") and is redrafted, which is what a phone can realistically send.
    """
    body: Optional[str] = None
    instruction: Optional[str] = None


class UpdateApprovalRequest(BaseModel):
    status: str  # 'approved' | 'rejected'
    feedback: Optional[str] = None
    # Direct edits to the workflow run's input values (e.g. {"budget": 50000}).
    # A manager's edits carry forward as the baseline the CEO reviews; the CEO's
    # edits (if any) win on top, and are applied to the run once fully approved.
    edited_inputs: Optional[dict] = None


class PublishPostRequest(BaseModel):
    """A post the founder is publishing from the chat preview, by clicking Publish."""
    platform: str
    post_copy: str
    asset_id: Optional[str] = None
    campaign: Optional[str] = None
