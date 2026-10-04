from fastapi import APIRouter, Depends, Body
from app.core.container import container
from app.core.dependencies import (
    get_current_user_with_session, get_rbac_context, require_full_access_ctx, require_permission,
)
from app.core.response import success

router = APIRouter(prefix="/departments", tags=["departments"])

# Reading is scoped per department (see get_departments). Changing what the workspace is made
# of - which departments exist, the tools they hold, which agents work in them - is for the
# owner and admins only: a teammate invited to one department could otherwise uninstall
# another one, and uninstalling deletes its employees and their history.


@router.get("/")
def get_departments(
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    data = container.department.get_departments_overview(company_id)
    if not rbac.get("is_full_access"):
        allowed = set(rbac.get("department_ids") or [])
        data = [d for d in data if d.get("id") in allowed]
    return success(data=data)


@router.delete("/{department_id}")
def uninstall_department(
    department_id: str,
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    company_id = auth["session"]["active_company_id"]
    try:
        container.department.uninstall_department(company_id, department_id)
    except ValueError as e:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=str(e))
    return success(message="Department uninstalled")


@router.post("/{department_id}/tools")
def add_department_tool(
    department_id: str,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    company_id = auth["session"]["active_company_id"]
    provider = body.get("provider")
    row = container.department.add_department_tool(company_id, department_id, provider)
    return success(data=row, message="Tool added")


@router.delete("/{department_id}/tools/{provider}")
def remove_department_tool(
    department_id: str,
    provider: str,
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    company_id = auth["session"]["active_company_id"]
    container.department.remove_department_tool(company_id, department_id, provider)
    return success(message="Tool removed")


@router.post("/sessions/{session_id}/promote")
def promote_ephemeral_session(
    session_id: str,
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    """Make all ephemeral agents/depts in a session permanent."""
    company_id = auth["session"]["active_company_id"]
    from app.services.company.ephemeral_agent_service import EphemeralAgentService
    count = EphemeralAgentService().promote_session(company_id, session_id)
    return success(data={"promoted": count}, message="Team saved permanently")


@router.post("/sessions/{session_id}/discard")
def discard_ephemeral_session(
    session_id: str,
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    """Delete all ephemeral agents/depts from a session."""
    company_id = auth["session"]["active_company_id"]
    from app.services.company.ephemeral_agent_service import EphemeralAgentService
    count = EphemeralAgentService().discard_session(company_id, session_id)
    return success(data={"discarded": count}, message="Team removed")


@router.get("/agents/search")
def search_agents(
    q: str = "",
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    results = container.department.search_agents(company_id, q)
    return success(data=results)


@router.patch("/agents/{agent_id}/activate")
def activate_agent(
    agent_id: str,
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    company_id = auth["session"]["active_company_id"]
    agent = container.department.activate_agent(company_id, agent_id)
    return success(data=agent, message="Agent activated")


@router.post("/agents")
def create_agent(
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    """Create a permanent custom AI agent, optionally in a new department."""
    company_id = auth["session"]["active_company_id"]
    try:
        agent = container.department.create_agent(
            company_id=company_id,
            name=body.get("name", "").strip(),
            role=body.get("role", "").strip(),
            description=body.get("description", "").strip(),
            department_id=body.get("department_id") or None,
            department_name=body.get("department_name") or None,
        )
        return success(data=agent, message="Agent created", status_code=201)
    except ValueError as e:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=str(e))
