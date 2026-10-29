from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from app.schemas.auth_schema import SignupRequest, LoginRequest, SyncUserRequest
from app.core.container import container
from app.core.dependencies import get_current_user
from app.core.response import success, error
from app.core.exceptions import AppException
from app.core.logger import get_logger

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger(__name__)


@router.get("/providers")
def providers():
    """Which ways of signing in this server offers - the buttons on the login page follow it."""
    from app.services.company import google_signin
    return success(data={"google": google_signin.enabled()})


@router.get("/google/start")
def google_start(next: str = ""):
    """Send the browser to Google. A nonce goes in a cookie so only this browser can finish it."""
    from app.services.company import google_signin
    from app.core.config import FRONTEND_URL
    try:
        url, nonce = google_signin.start(next)
    except AppException:
        return RedirectResponse(f"{FRONTEND_URL}/login?error=google_off", status_code=302)
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(google_signin.COOKIE, nonce, max_age=google_signin.STATE_TTL_SECONDS,
                        path=google_signin.COOKIE_PATH, httponly=True, samesite="lax",
                        secure=google_signin.REDIRECT_URI.startswith("https://"))
    return response


@router.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Google sends the browser back here. The session token goes to the page in the URL fragment,
    which is never sent to a server or written to an access log."""
    from urllib.parse import quote
    from app.services.company import google_signin
    from app.core.config import FRONTEND_URL
    if error or not code or not state:
        return RedirectResponse(f"{FRONTEND_URL}/login?error=google_cancelled", status_code=302)
    try:
        result, next_path = google_signin.finish(code, state, request.cookies.get(google_signin.COOKIE))
    except AppException as e:
        log.warning(f"Google sign-in refused: {e.code}")
        return RedirectResponse(f"{FRONTEND_URL}/login?error=google_failed", status_code=302)
    except Exception as e:
        log.error(f"Google sign-in failed: {type(e).__name__}: {e}")
        return RedirectResponse(f"{FRONTEND_URL}/login?error=google_failed", status_code=302)
    fragment = f"token={quote(result['access_token'])}"
    if next_path:
        fragment += f"&next={quote(next_path)}"
    response = RedirectResponse(f"{FRONTEND_URL}/sso-callback#{fragment}", status_code=302)
    response.delete_cookie(google_signin.COOKIE, path=google_signin.COOKIE_PATH)
    return response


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
