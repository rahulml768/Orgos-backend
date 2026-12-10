from fastapi import APIRouter, Depends, Path, Query
from app.schemas.employee_schema import (EmployeeChatMessageRequest, DepartmentStandupRequest,
                                         OnboardingCorrectionRequest)
from app.core.container import container
from app.core.dependencies import (get_current_user_with_session, get_rbac_context,
                                   require_full_access, require_permission)
from app.core.response import success, error
from app.core.logger import get_logger

router = APIRouter(prefix="/employees", tags=["employees"])
log = get_logger(__name__)


@router.post("/{employee_id}/chat/sessions")
def create_employee_chat_session(
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_permission(rbac, "chat.employees")
    company_id = auth["session"]["active_company_id"]
    try:
        container.employee_chat.assert_access(company_id, employee_id, rbac)
        session = container.employee_chat.find_or_create_session(company_id, employee_id)
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=session, status_code=201)


@router.get("/{employee_id}/status")
def get_employee_status(
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    try:
        # What an employee is working on is that department's business.
        container.employee_chat.assert_access(company_id, employee_id, rbac)
        status = container.employee_chat.get_status(company_id, employee_id)
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=status)


@router.post("/{employee_id}/report")
def get_employee_report(
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    try:
        # What an employee is working on is that department's business.
        container.employee_chat.assert_access(company_id, employee_id, rbac)
        report = container.employee_chat.get_report(company_id, employee_id)
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=report)


@router.post("/{employee_id}/chat/message")
def send_employee_message(
    body: EmployeeChatMessageRequest,
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_permission(rbac, "chat.employees")
    company_id = auth["session"]["active_company_id"]
    try:
        container.employee_chat.assert_access(company_id, employee_id, rbac)
        result = container.employee_chat.send_message(
            company_id, employee_id, body.message, session_id=body.session_id,
        )
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=result)


@router.get("/{employee_id}/onboarding")
def get_employee_onboarding(
    employee_id: str = Path(...),
    refresh: bool = Query(False),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """What this agent was given, what it says it understood, and whether that is confirmed."""
    require_permission(rbac, "chat.employees")
    company_id = auth["session"]["active_company_id"]
    from app.services.company import agent_onboarding
    try:
        container.employee_chat.assert_access(company_id, employee_id, rbac)
    except ValueError as e:
        return error(str(e), status_code=404)
    card = agent_onboarding.card(company_id, employee_id, refresh=refresh)
    if card is None:
        return error("Employee not found", status_code=404)
    return success(data=card)


@router.post("/{employee_id}/onboarding/confirm")
def confirm_employee_onboarding(
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    # Saying what an agent's job is belongs to whoever runs the whole workspace.
    require_full_access(rbac)
    company_id = auth["session"]["active_company_id"]
    from app.services.company import agent_onboarding
    card = agent_onboarding.confirm(company_id, employee_id)
    if card is None:
        return error("Employee not found", status_code=404)
    return success(data=card)


@router.post("/{employee_id}/onboarding/correct")
def correct_employee_onboarding(
    body: OnboardingCorrectionRequest,
    employee_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    require_full_access(rbac)
    company_id = auth["session"]["active_company_id"]
    if not (body.note or "").strip():
        return error("Say what to change", status_code=400)
    from app.services.company import agent_onboarding
    card = agent_onboarding.correct(company_id, employee_id, body.note)
    if card is None:
        return error("Employee not found", status_code=404)
    return success(data=card)


@router.post("/standup")
def team_standup(
    body: DepartmentStandupRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    # No department means every department, which only someone with the whole company
    # may ask for. Anyone else gets a standup of a department that is theirs.
    if not rbac.get("is_full_access") and body.department_id not in (rbac.get("department_ids") or []):
        return error("You can only see your own department's standup", status_code=403)
    try:
        standup = container.employee_chat.team_standup(company_id, body.department_id)
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=standup)
