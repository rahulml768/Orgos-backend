from typing import Optional
from pydantic import BaseModel, EmailStr


class SyncUserRequest(BaseModel):
    first_name: Optional[str] = ""
    last_name: Optional[str] = ""


class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    first_name: str
    last_name: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    user: dict
