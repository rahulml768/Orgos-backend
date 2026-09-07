from typing import Optional
from pydantic import BaseModel, EmailStr


class SyncUserRequest(BaseModel):
    first_name: Optional[str] = ""
    last_name: Optional[str] = ""
    # The number Alex reaches them on, and the one WhatsApp identifies them by. None means
    # "not provided, leave it alone"; an empty string means "remove it" - a distinction the
    # other fields don't need but this one does, because unlinking must be possible.
    phone_number: Optional[str] = None
    avatar_url: Optional[str] = None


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
