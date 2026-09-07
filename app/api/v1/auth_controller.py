from fastapi import APIRouter, Depends
from app.schemas.auth_schema import SignupRequest, LoginRequest, SyncUserRequest
from app.core.container import container
from app.core.dependencies import get_current_user
from app.core.response import success, error
from app.core.exceptions import AppException
from app.core.logger import get_logger

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger(__name__)


@router.post("/signup")
def signup(body: SignupRequest):
    try:
        result = container.auth.signup(
            email=body.email,
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
        )
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=result, message="Account created", status_code=201)


@router.post("/login")
def login(body: LoginRequest):
    try:
        result = container.auth.login(email=body.email, password=body.password)
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=result)


@router.post("/sync")
def sync_user(
    body: SyncUserRequest = SyncUserRequest(),
    auth: dict = Depends(get_current_user),
):
    """Update profile fields for the authenticated user."""
    from app.repositories.user_repository import UserRepository
    repo = UserRepository()
    update: dict = {}
    if body.first_name:
        update["first_name"] = body.first_name
    if body.last_name:
        update["last_name"] = body.last_name
    if body.phone_number is not None:
        # Stored in the one shape WhatsApp will match. Normalising HERE rather than at
        # every read is what makes the lookup an indexed equality instead of a scan over
        # every profile - "+91 98765 43210" and "919876543210" are the same person, and
        # only one of them can be the stored form.
        from app.messaging.adapters.whatsapp import normalise_phone
        update["phone_number"] = normalise_phone(body.phone_number) or None
    if body.avatar_url is not None:
        raw = (body.avatar_url or "").strip()
        if raw and len(raw) > 700_000:
            return error("Photo is too large. Try a smaller image.", code="AVATAR_TOO_LARGE", status_code=400)
        update["avatar_url"] = raw or None
    try:
        profile = repo.update_profile(auth["user_id"], update) or repo.get_by_user_id(auth["user_id"])
    except Exception as e:
        # avatar_url lands only after migration 113. Name/phone must still save.
        log.warning(f"auth sync update failed, retrying without avatar: {e}")
        update.pop("avatar_url", None)
        profile = repo.update_profile(auth["user_id"], update) or repo.get_by_user_id(auth["user_id"])
    return success(data=container.auth._public_profile(profile or {}), message="Profile updated")


@router.get("/me")
def me(auth: dict = Depends(get_current_user)):
    result = container.auth.me(user_id=auth["user_id"])
    return success(data=result)
