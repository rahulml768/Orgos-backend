from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import JWT_SECRET, JWT_ALGORITHM, JWT_EXPIRE_HOURS
from app.core.exceptions import UnauthorizedException


def create_access_token(*, user_id: str, email: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": now,
        "exp": now + timedelta(hours=JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except Exception as exc:
        raise UnauthorizedException("Invalid or expired token") from exc
