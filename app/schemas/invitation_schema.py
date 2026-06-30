from pydantic import BaseModel, EmailStr, Field


class CreateInvitationRequest(BaseModel):
    email: EmailStr
    department_id: str
    first_name: str = ""
    last_name: str = ""
    authority_type: str = Field(default="head", pattern="^(head|member)$")


class AcceptInvitationRequest(BaseModel):
    password: str | None = None
    first_name: str = ""
    last_name: str = ""
    email: EmailStr | None = None
