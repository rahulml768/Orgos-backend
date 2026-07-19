from pydantic import BaseModel, EmailStr, Field


class CreateInvitationRequest(BaseModel):
    email: EmailStr
    department_id: str
    first_name: str = ""
    last_name: str = ""
    authority_type: str = Field(default="head", pattern="^(head|member)$")
    # A specific role that exists in the department (e.g. "content_writer").
    # None + authority_type="head" == the department manager.
    department_role: str | None = None
    # Their standing in the workspace, which is not the same as the job they do:
    # a human content writer needs no approval rights, a marketing head does.
    # Defaults to manager, matching how invitations behaved before this existed.
    role_name: str | None = Field(default=None, pattern="^(admin|manager|member)$")


class AcceptInvitationRequest(BaseModel):
    password: str | None = None
    first_name: str = ""
    last_name: str = ""
    email: EmailStr | None = None
