from fastapi import APIRouter, Depends, Body
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success

router = APIRouter(prefix="/departments", tags=["departments"])


@router.get("/")
def get_departments(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    data = container.department.get_departments_overview(company_id)
    return success(data=data)


@router.post("/{department_id}/tools")
def add_department_tool(
    department_id: str,
    body: dict = Body(...),
    auth: dict = Depends(get_current_user_with_session),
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
):
    company_id = auth["session"]["active_company_id"]
    container.department.remove_department_tool(company_id, department_id, provider)
    return success(message="Tool removed")
