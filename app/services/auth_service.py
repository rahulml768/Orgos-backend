from app.repositories.user_repository import UserRepository, UserSessionRepository
from app.core.jwt_utils import create_access_token
from app.core.exceptions import NotFoundException, AppException
from app.core.logger import get_logger

log = get_logger(__name__)


class AuthService:

    def __init__(self):
        self._user_repo = UserRepository()
        self._session_repo = UserSessionRepository()

    def signup(
        self,
        email: str,
        password: str,
        first_name: str = "",
        last_name: str = "",
    ) -> dict:
        if len(password) < 8:
            raise AppException(400, "WEAK_PASSWORD", "Password must be at least 8 characters")
        existing = self._user_repo.find_by_email(email)
        if existing:
            raise AppException(409, "EMAIL_EXISTS", "An account with this email already exists")

        profile = self._user_repo.create_user(
            email=email,
            password=password,
            first_name=first_name,
            last_name=last_name,
        )
        token = create_access_token(user_id=profile["id"], email=profile["email"])
        log.info(f"User signed up: {profile['id']}")
        return {
            "access_token": token,
            "user": self._public_profile(profile),
            "has_workspace": False,
        }

    def login(self, email: str, password: str) -> dict:
        profile = self._user_repo.find_by_email(email)
        if not profile or not self._user_repo.verify_password(profile, password):
            raise AppException(401, "INVALID_CREDENTIALS", "Invalid email or password")

        token = create_access_token(user_id=profile["id"], email=profile["email"])
        session = self._session_repo.get_active_session(profile["id"])
        log.info(f"User logged in: {profile['id']}")
        return {
            "access_token": token,
            "user": self._public_profile(profile),
            "has_workspace": session is not None,
            "active_workspace": session,
        }

    def me(self, user_id: str) -> dict:
        profile = self._user_repo.get_by_user_id(user_id)
        if not profile:
            raise NotFoundException("User profile not found")

        session = self._session_repo.get_active_session(user_id)
        return {
            "profile": self._public_profile(profile),
            "active_workspace": session,
        }

    @staticmethod
    def _public_profile(profile: dict) -> dict:
        return {
            k: v for k, v in profile.items()
            if k not in ("password_hash", "clerk_id")
        }
