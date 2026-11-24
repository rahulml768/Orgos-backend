"""The app side of Agentra's MCP connector: the consent page's API and connection settings.

The OAuth endpoints themselves (/authorize, /token, /register, /revoke) belong to the MCP
SDK and live at the API root (see app.mcp.server). /authorize sends the person to the
frontend consent page, which reads and answers the request here, signed in as themselves.
"""

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel

from app.core.config import MCP_RESOURCE_URL, MCP_SERVER_ENABLED
from app.core.dependencies import get_current_user_with_session, get_rbac_context
from app.core.logger import get_logger
from app.core.response import error, success

router = APIRouter(prefix="/mcp", tags=["mcp"])
log = get_logger(__name__)


class ConsentDecision(BaseModel):
    allow: bool


def _off():
    return error("The Agentra connector is not switched on yet.", code="MCP_DISABLED", status_code=404)


def _workspace(auth: dict) -> dict:
    company = auth["session"].get("companies") or {}
    return {"id": auth["session"]["active_company_id"], "name": company.get("name") or "Workspace"}


@router.get("/info")
def connector_info(auth: dict = Depends(get_current_user_with_session)):
    """The link to paste into Claude or ChatGPT, and whether it is live."""
    return success(data={"enabled": MCP_SERVER_ENABLED, "url": MCP_RESOURCE_URL})


@router.get("/consent/{request_id}")
def get_consent(
    request_id: str = Path(..., min_length=20, max_length=128),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    if not MCP_SERVER_ENABLED:
        return _off()
    from app.mcp.oauth_provider import ConsentError, consent_details

    if not rbac.get("role"):
        return error("You are not a member of this workspace.", code="NOT_MEMBER", status_code=403)
    try:
        details = consent_details(request_id)
    except ConsentError as e:
        return error(str(e), code="CONSENT_EXPIRED", status_code=410)
    profile = auth.get("profile") or {}
    return success(data={**details, "workspace": _workspace(auth),
                         "account": profile.get("email") or auth.get("email"),
                         "sales_replies_send_directly": _sales_sends_directly(
                             auth["session"]["active_company_id"])})


def _sales_sends_directly(company_id: str) -> bool:
    """Whether this workspace switched on Sales direct delivery. The consent page promises
    that what goes out waits for approval; for a workspace that let its Sales team reply to
    leads on its own, that promise needs its exception stated, not hidden."""
    try:
        from app.services.company.guardrail_service import GuardrailService
        rails = GuardrailService().get_guardrails(company_id) or {}
        return (rails.get("sales_delivery") or {}).get("enabled") is True
    except Exception:  # noqa: BLE001 - unknown is shown as the safer statement
        return True


@router.post("/consent/{request_id}")
def decide_consent(
    body: ConsentDecision,
    request_id: str = Path(..., min_length=20, max_length=128),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Answer the request. The browser is sent to the returned redirect_url either way -
    with a code on allow, with access_denied on deny."""
    if not MCP_SERVER_ENABLED:
        return _off()
    from app.mcp.oauth_provider import ConsentError, complete_consent

    if not rbac.get("role"):
        return error("You are not a member of this workspace.", code="NOT_MEMBER", status_code=403)
    try:
        url = complete_consent(request_id, user_id=auth["user_id"],
                               company_id=auth["session"]["active_company_id"], allow=body.allow)
    except ConsentError as e:
        return error(str(e), code="CONSENT_EXPIRED", status_code=410)
    return success(data={"redirect_url": url})


@router.get("/connections")
def list_connections(auth: dict = Depends(get_current_user_with_session)):
    """The assistants this person has connected to this workspace."""
    if not MCP_SERVER_ENABLED:
        return success(data=[])
    from app.mcp.oauth_provider import redirect_hosts
    from app.mcp.oauth_store import OAuthStore

    store = OAuthStore()
    out = []
    for row in store.list_connections(auth["user_id"], auth["session"]["active_company_id"]):
        info = store.get_client(row["client_id"]) or {}
        out.append({"id": row["family_id"], "client_name": info.get("client_name") or "An application",
                    "redirect_hosts": redirect_hosts(info), "connected_at": row.get("created_at")})
    return success(data=out)


@router.delete("/connections/{connection_id}")
def disconnect_one(
    connection_id: str = Path(..., min_length=32, max_length=40),
    auth: dict = Depends(get_current_user_with_session),
):
    if not MCP_SERVER_ENABLED:
        return success(data={"revoked": 0})
    from app.mcp.oauth_store import OAuthStore

    n = OAuthStore().revoke_family_for_user(connection_id, auth["user_id"],
                                            auth["session"]["active_company_id"])
    if not n:
        return error("No such connection.", code="NOT_FOUND", status_code=404)
    return success(data={"revoked": n}, message="Disconnected")


@router.delete("/connections")
def disconnect_all(auth: dict = Depends(get_current_user_with_session)):
    """Revoke every connector this person has for this workspace."""
    if not MCP_SERVER_ENABLED:
        return success(data={"revoked": 0})
    from app.mcp.oauth_store import OAuthStore

    n = OAuthStore().revoke_for_user(auth["user_id"], auth["session"]["active_company_id"])
    log.info(f"mcp: {auth['user_id']} disconnected all connectors ({n} tokens revoked)")
    return success(data={"revoked": n}, message="Disconnected")
