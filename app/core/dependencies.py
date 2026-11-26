import time as _time

from fastapi import Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.core.jwt_utils import decode_access_token
from app.core.exceptions import UnauthorizedException, ForbiddenException
from app.db.client import supabase
from app.services.company.rbac_service import RbacService

bearer = HTTPBearer()
optional_bearer = HTTPBearer(auto_error=False)

# ── Per-request auth caches ────────────────────────────────────────────────────
# Profile and session data almost never change between requests in the same
# session. Caching them with a short TTL cuts 2 round-trip Supabase queries
# (~300-600 ms combined) from every single API call down to ~0 ms on hit.
# Keys are user_id strings; values are (timestamp, data).
_PROFILE_TTL = 60   # seconds
_SESSION_TTL  = 30  # seconds
_profile_cache: dict[str, tuple[float, dict]] = {}
_session_cache: dict[str, tuple[float, dict]] = {}
# The role/permission context, keyed (company_id, user_id). Three queries on every request -
# membership, permissions, department authority - and the dashboard opens ~10 requests at
# once, so one page load re-read the same three rows ten times. Same TTL as the session.
_RBAC_TTL = 30  # seconds
_rbac_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def _bust_session_cache(user_id: str) -> None:
    """Call after any write that changes the session (onboarding, workspace switch)."""
    _session_cache.pop(user_id, None)
    _profile_cache.pop(user_id, None)
    for key in [k for k in _rbac_cache if k[1] == user_id]:
        _rbac_cache.pop(key, None)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
) -> dict:
    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedException("Invalid token payload")
    return {
        "user_id": user_id,
        "email": payload.get("email", ""),
        "token": credentials.credentials,
    }


def _single(result) -> dict | None:
    if result is None:
        return None
    return result.data or None


def _get_or_create_profile(user_id: str, email: str) -> dict:
    # Cache hit
    entry = _profile_cache.get(user_id)
    if entry and (_time.time() - entry[0]) < _PROFILE_TTL:
        return entry[1]

    profile_data = _single(
        supabase.table("users_profile")
        .select("*")
        .eq("id", user_id)
        .maybe_single()
        .execute()
    )
    if not profile_data:
        result = supabase.table("users_profile").insert({"id": user_id, "email": email}).execute()
        profile_data = result.data[0] if result and result.data else {"id": user_id, "email": email}

    _profile_cache[user_id] = (_time.time(), profile_data)
    return profile_data


def _get_session(user_id: str) -> dict | None:
    # Cache hit
    entry = _session_cache.get(user_id)
    if entry and (_time.time() - entry[0]) < _SESSION_TTL:
        return entry[1]

    session_data = _single(
        supabase.table("user_sessions")
        .select("*, companies(*)")
        .eq("user_id", user_id)
        .maybe_single()
        .execute()
    )

    if not session_data:
        member_result = (
            supabase.table("company_members")
            .select("company_id")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        members = member_result.data or []
        if members:
            company_id = members[0]["company_id"]
            supabase.table("user_sessions").upsert(
                {"user_id": user_id, "active_company_id": company_id},
                on_conflict="user_id",
            ).execute()
            session_data = _single(
                supabase.table("user_sessions")
                .select("*, companies(*)")
                .eq("user_id", user_id)
                .maybe_single()
                .execute()
            )

    if session_data:
        _session_cache[user_id] = (_time.time(), session_data)
    return session_data


# ── Sync dependencies - FastAPI runs `def` deps in a thread pool, which is
# correct for blocking I/O. `async def` with blocking calls would stall the
# event loop and prevent all other requests from being served concurrently.

def get_current_user_with_profile(auth: dict = Depends(get_current_user)) -> dict:
    user_id = auth["user_id"]
    profile_data = _get_or_create_profile(user_id, auth.get("email", ""))
    return {**auth, "user": profile_data}


def get_current_user_with_session(auth: dict = Depends(get_current_user)) -> dict:
    user_id = auth["user_id"]
    profile_data = _get_or_create_profile(user_id, auth.get("email", ""))
    session_data = _get_session(user_id)

    if not session_data:
        raise UnauthorizedException("No active workspace. Please complete onboarding.")

    return {**auth, "user_id": user_id, "profile": profile_data, "session": session_data}


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
) -> dict | None:
    if not credentials:
        return None
    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        return None
    return {
        "user_id": user_id,
        "email": payload.get("email", ""),
        "token": credentials.credentials,
    }


def get_rbac_context(auth: dict = Depends(get_current_user_with_session)) -> dict:
    import copy
    company_id = auth["session"]["active_company_id"]
    user_id = auth["user_id"]
    key = (str(company_id), str(user_id))
    hit = _rbac_cache.get(key)
    if hit and (_time.time() - hit[0]) < _RBAC_TTL:
        return copy.deepcopy(hit[1])        # a handler that edits its copy cannot edit the cache
    ctx = RbacService().enrich_context(RbacService().get_access_context(company_id, user_id), user_id)
    # Only a real membership is kept. "No role" is what a person sees in the seconds before
    # their invite or onboarding lands - cached, it would lock them out for the TTL.
    if ctx.get("role"):
        _rbac_cache[key] = (_time.time(), copy.deepcopy(ctx))
    return ctx


def require_permission(ctx: dict, slug: str) -> None:
    if not RbacService().has_permission(ctx, slug):
        raise ForbiddenException(f"Permission required: {slug}")


def require_full_access(ctx: dict) -> None:
    if not ctx.get("is_full_access"):
        raise ForbiddenException("Full workspace access required")


def require_full_access_ctx(rbac: dict = Depends(get_rbac_context)) -> dict:
    require_full_access(rbac)
    return rbac


def authed_with(slug: str):
    """A route dependency that checks one permission and returns the usual auth dict.

    Returning `auth` rather than the RBAC context is the point. Every hiring route reads
    `auth["session"]["active_company_id"]`, so a gate that handed back a different shape
    would mean editing the body of each route as well as its signature - and a hundred
    small edits is where a permission gets attached to the wrong endpoint. This way the
    only change per route is the dependency itself.

    Owner and admin pass everything via `is_full_access`; see RbacService.
    """

    def _dependency(
        auth: dict = Depends(get_current_user_with_session),
        rbac: dict = Depends(get_rbac_context),
    ) -> dict:
        require_permission(rbac, slug)
        return auth

    return _dependency


def require_alex_chat(rbac: dict = Depends(get_rbac_context)) -> dict:
    require_permission(rbac, "chat.alex")
    return rbac
