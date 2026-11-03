from app.repositories.user_repository import UserRepository, UserSessionRepository
from app.repositories.invitation_repository import InvitationRepository
from app.core.jwt_utils import create_access_token
from app.core.exceptions import NotFoundException, AppException
from app.core.logger import get_logger

log = get_logger(__name__)


class AuthService:

    def __init__(self):
        self._user_repo = UserRepository()
        self._session_repo = UserSessionRepository()
        self._invites = InvitationRepository()

    @staticmethod
    def _pending_invite_token(email: str | None) -> str | None:
        inv = InvitationRepository().find_pending_by_email(email or "")
        return inv.get("token") if inv else None

    @staticmethod
    def _workspace_payload(company_id: str, company_name: str) -> dict:
        return {
            "active_company_id": company_id,
            "companies": {
                "id": company_id,
                "name": company_name,
                "onboarding_completed": True,
            },
        }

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
            email=email.strip().lower(),
            password=password,
            first_name=first_name,
            last_name=last_name,
        )
        pending = self._pending_invite_token(profile.get("email"))
        if pending:
            from app.services.outreach.invitation_service import InvitationService
            accepted = InvitationService().accept_invitation(
                pending,
                user_id=profile["id"],
                email=profile.get("email"),
            )
            log.info(f"User signed up via invite: {profile['id']}")
            return {
                "access_token": accepted["access_token"],
                "user": accepted["user"],
                "has_workspace": True,
                "joined_via_invite": True,
                "active_workspace": self._workspace_payload(
                    accepted["company_id"],
                    accepted.get("company_name") or "Workspace",
                ),
                "access": accepted.get("access"),
            }

        token = create_access_token(user_id=profile["id"], email=profile["email"])
        log.info(f"User signed up: {profile['id']}")
        return {
            "access_token": token,
            "user": self._public_profile(profile),
            "has_workspace": False,
            "pending_invite_token": None,
        }

    def login(self, email: str, password: str) -> dict:
        profile = self._user_repo.find_by_email(email)
        if not profile or not self._user_repo.verify_password(profile, password):
            raise AppException(401, "INVALID_CREDENTIALS", "Invalid email or password")

        token = create_access_token(user_id=profile["id"], email=profile["email"])
        session = self._session_repo.get_active_session(profile["id"])
        pending = None if session else self._pending_invite_token(profile.get("email"))
        log.info(f"User logged in: {profile['id']}")
        return {
            "access_token": token,
            "user": self._public_profile(profile),
            "has_workspace": session is not None,
            "active_workspace": session,
            "pending_invite_token": pending,
        }

    def sign_in_with_google(self, email: str, first_name: str = "", last_name: str = "") -> dict:
        """The session for someone Google has vouched for: their account if they have one, a new one if not.

        The email is already verified by Google, so there is no password to check. A new account
        gets a random password nobody is told - it can be entered through Google until they set one.
        """
        import secrets
        profile = self._user_repo.find_by_email(email)
        if not profile:
            return self.signup(email=email, password=secrets.token_urlsafe(32),
                               first_name=first_name, last_name=last_name)
        token = create_access_token(user_id=profile["id"], email=profile["email"])
        session = self._session_repo.get_active_session(profile["id"])
        pending = None if session else self._pending_invite_token(profile.get("email"))
        log.info(f"User signed in with Google: {profile['id']}")
        return {
            "access_token": token,
            "user": self._public_profile(profile),
            "has_workspace": session is not None,
            "active_workspace": session,
            "pending_invite_token": pending,
        }

    def me(self, user_id: str) -> dict:
        profile = self._user_repo.get_by_user_id(user_id)
        if not profile:
            raise NotFoundException("User profile not found")

        session = self._session_repo.get_active_session(user_id)
        access = None
        pending = None
        if session and session.get("active_company_id"):
            try:
                from app.services.company.rbac_service import RbacService
                access = RbacService().get_access_context(
                    session["active_company_id"], user_id,
                )
            except Exception as e:
                log.warning(f"RBAC context failed: {e}")
        else:
            pending = self._pending_invite_token(profile.get("email"))
        return {
            "profile": self._public_profile(profile),
            "active_workspace": session,
            "access": access,
            "pending_invite_token": pending,
        }

    @staticmethod
    def _public_profile(profile: dict) -> dict:
        return {
            k: v for k, v in profile.items()
            if k not in ("password_hash", "clerk_id")
        }
