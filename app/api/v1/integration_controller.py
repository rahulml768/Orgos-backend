from fastapi import APIRouter, Depends, Body
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success
from app.core.logger import get_logger
from app.core.exceptions import AppException

router = APIRouter(prefix="/integrations", tags=["integrations"])
log = get_logger(__name__)


@router.get("/catalog")
async def get_integration_catalog():
    """Connector metadata (names, icons). Actions are loaded per-provider."""
    return success(data=container.integration.get_catalog())


@router.get("/{provider}/actions")
async def get_provider_actions(provider: str):
    """List actions for a connector — fetched from Pipedream with static fallback."""
    actions = await container.integration.list_provider_actions(provider)
    return success(data=actions)


@router.post("/connect")
async def connect_integration(
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    if not company_id:
        raise AppException(400, "NO_WORKSPACE", "No active workspace")
    provider = body["provider"]
    log.info(f"Initiating {provider} connect token for company {company_id}")
    result = await container.integration.create_connect_token(company_id, provider)
    return success(data=result)


@router.post("/save")
async def save_integration(
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    saved = container.integration.save_integration(
        company_id=company_id,
        department_id=body.get("department_id"),
        provider=body["provider"],
        account_id=body["account_id"],
    )
    log.info(f"Integration saved: {body['provider']} for company {company_id}")
    return success(data=saved, message="Integration connected")


@router.get("/")
async def get_integrations(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    integrations = container.integration.get_company_integrations(company_id)
    return success(data=integrations)


@router.delete("/{provider}")
async def disconnect_integration(
    provider: str,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    result = container.integration.disconnect_integration(company_id, provider)
    if not result:
        return success(message="Integration not found or already disconnected")
    log.info(f"Integration disconnected: {provider} for company {company_id}")
    return success(data=result, message="Integration disconnected")


@router.put("/{provider}/permissions")
async def update_action_permissions(
    provider: str,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    permissions = body.get("permissions") or {}
    saved = container.integration.save_action_permissions(
        company_id=company_id,
        provider=provider,
        permissions=permissions,
    )
    log.info(f"Action permissions updated for {provider} (company {company_id})")
    return success(data=saved, message="Permissions saved")
