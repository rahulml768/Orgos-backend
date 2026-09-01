"""
Marketplace API - the developer-facing publish surface for third-party agents
(Model A) plus the owner-facing hire action.

  PUBLIC (no session - third-party vendors, not necessarily Zavorik AI users):
    POST /marketplace/agents             register + auto-verify an agent
    POST /marketplace/agents/{id}/verify re-run the contract handshake
    GET  /marketplace/agents             browse the verified catalog
    GET  /marketplace/agents/{id}        one agent's public detail

  AUTHED (a Zavorik AI owner hiring into their company):
    POST /marketplace/agents/{id}/hire   import a verified agent into my pool

A registration only becomes visible once its endpoint passes the SAME contract the
runtime adapter uses, so the catalog can never surface a dead endpoint.
"""

from typing import Optional

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel

from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.services.integrations.marketplace_service import MarketplaceService

router = APIRouter(prefix="/marketplace", tags=["marketplace"])


def _svc() -> MarketplaceService:
    return MarketplaceService()


def _company(auth: dict) -> str:
    return auth["session"]["active_company_id"]


# ── Publish (public: third-party vendors) ─────────────────────────────────────

class RegisterAgentRequest(BaseModel):
    vendor: str
    name: str
    endpoint: dict                       # {url, auth_header?, timeout_s?}
    description: str = ""
    capabilities: list = []
    price_amount: Optional[float] = None  # publisher-set; never invented
    price_currency: str = "USD"
    price_period: str = "month"
    contact_email: Optional[str] = None


@router.post("/agents")
def register_agent(body: RegisterAgentRequest):
    result = _svc().register(
        vendor=body.vendor, name=body.name, endpoint=body.endpoint,
        description=body.description, capabilities=body.capabilities,
        price_amount=body.price_amount, price_currency=body.price_currency,
        price_period=body.price_period, contact_email=body.contact_email,
    )
    if result.get("error"):
        return error(result["error"], status_code=400)
    msg = ("Registered and verified - your agent is live in the catalog."
           if result.get("verified")
           else "Registered, but verification failed - fix the endpoint and re-verify. "
                f"({result.get('detail')})")
    return success(data=result, message=msg)


@router.post("/agents/{agent_id}/verify")
def verify_agent(agent_id: str = Path(...)):
    result = _svc().verify(agent_id)
    if result.get("error"):
        return error(result["error"], status_code=404)
    return success(data=result,
                   message="Verified" if result.get("verified") else "Verification failed")


@router.get("/agents")
def list_catalog():
    return success(data=_svc().catalog())


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str = Path(...)):
    row = _svc().get(agent_id)
    if not row:
        return error("Agent not found", status_code=404)
    return success(data=row)


# ── Hire (authed: Zavorik AI owner importing into their company) ────────────────────

@router.post("/agents/{agent_id}/hire")
def hire_agent(
    agent_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    result = _svc().import_to_company(_company(auth), agent_id)
    if result.get("error"):
        return error(result["error"], status_code=400)
    return success(data=result, message="Added to your hiring pool")
