from fastapi import APIRouter, Depends, Path

from app.schemas.invitation_schema import CreateInvitationRequest, AcceptInvitationRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session, get_rbac_context, require_permission, get_optional_user
from app.core.response import success, error
from app.core.exceptions import AppException

router = APIRouter(prefix="/invitations", tags=["invitations"])


@router.get("/public/{token}")
def get_public_invitation(token: str = Path(...)):
    try:
        data = container.invitation.get_public_invite(token)
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=data)


@router.get("/")
def list_invitations(
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_permission(rbac, "team.invite")
    company_id = auth["session"]["active_company_id"]
    invites = container.invitation.list_invitations(company_id)
    authorities = container.invitation.list_authorities(company_id)
    return success(data={"invitations": invites, "authorities": authorities})


@router.get("/departments/{department_id}/roles")
def list_department_roles(
    department_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Roles this department actually has — for the invite form's role picker.
    The picker is a starting point, not a limit: any other role can be typed in."""
    require_permission(rbac, "team.invite")
    company_id = auth["session"]["active_company_id"]
    try:
        roles = container.invitation.list_department_roles(company_id, department_id)
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=roles)


@router.post("/")
async def create_invitation(
    body: CreateInvitationRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_permission(rbac, "team.invite")
    company_id = auth["session"]["active_company_id"]
    try:
        row = await container.invitation.create_invitation(
            company_id,
            auth["user_id"],
            email=body.email,
            department_id=body.department_id,
            first_name=body.first_name,
            last_name=body.last_name,
            authority_type=body.authority_type,
            department_role=body.department_role,
            role_name=body.role_name,
        )
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    except Exception as e:
        from app.core.logger import get_logger
        get_logger(__name__).error(f"create_invitation: {e}")
        return error(str(e)[:200], code="INVITE_FAILED", status_code=500)
    return success(data=row, status_code=201)


@router.post("/{token}/accept")
def accept_invitation(
    body: AcceptInvitationRequest,
    token: str = Path(...),
    auth: dict | None = Depends(get_optional_user),
):
    user_id = auth["user_id"] if auth else None
    try:
        result = container.invitation.accept_invitation(
            token,
            user_id=user_id,
            email=body.email,
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
        )
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=result)


@router.delete("/{invitation_id}")
def cancel_invitation(
    invitation_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_permission(rbac, "team.invite")
    company_id = auth["session"]["active_company_id"]
    ok = container.invitation.cancel_invitation(company_id, invitation_id)
    if not ok:
        return error("Invitation not found or already used", status_code=404)
    return success(message="Invitation cancelled")


@router.post("/{invitation_id}/resend")
async def resend_invitation(
    invitation_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_permission(rbac, "team.invite")
    company_id = auth["session"]["active_company_id"]
    try:
        result = await container.invitation.resend_invitation(company_id, invitation_id)
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data=result)
