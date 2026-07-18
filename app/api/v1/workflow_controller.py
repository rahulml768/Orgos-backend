from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel
from app.schemas.workflow_schema import (
    StartWorkflowRequest,
    SyncWorkflowTemplatesRequest,
    RebuildPlanRequest,
    SaveWorkflowTemplateRequest,
)
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error


class TakeoverRunRequest(BaseModel):
    note: str | None = None

router = APIRouter(prefix="/workflows", tags=["workflows"])


@router.get("/templates")
def list_workflow_templates(
    department_id: str = Query(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    templates = container.workflow.list_templates(company_id, department_id)
    return success(data=templates)


@router.get("/templates/{slug}")
def get_workflow_template(
    slug: str = Path(...),
    department_id: str = Query(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    tpl = container.workflow.get_template(company_id, department_id, slug)
    if not tpl:
        return error("Template not found", code="NOT_FOUND", status_code=404)
    return success(data=tpl)


@router.get("/roles")
def list_workflow_roles(
    department_id: str = Query(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    roles = container.workflow.list_roles(company_id, department_id)
    return success(data=roles)


@router.get("/templates/{slug}/plan")
def get_template_as_plan(
    slug: str = Path(...),
    department_id: str = Query(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    plan = container.workflow.template_as_plan(company_id, department_id, slug)
    if not plan:
        return error("Template not found", code="NOT_FOUND", status_code=404)
    return success(data=plan)


@router.post("/plan/rebuild")
def rebuild_workflow_plan(
    body: RebuildPlanRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        plan = container.workflow.rebuild_plan_from_steps(
            company_id, body.department_id, body.plan, body.steps,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        return error(str(e), status_code=500)
    return success(data=plan, message="Plan updated")


@router.post("/plan/save-template")
def save_workflow_template(
    body: SaveWorkflowTemplateRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    """Persist an edited plan as a reusable company template (gen-* slug)."""
    company_id = auth["session"]["active_company_id"]
    definition = (body.plan or {}).get("definition") or {}
    if not definition.get("steps"):
        return error("Plan has no steps", status_code=400)
    try:
        row = container.workflow.upsert_generated_template(
            company_id, body.department_id, definition,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(
        data={"slug": row.get("slug"), "name": row.get("name")},
        message="Workflow saved as template",
    )


@router.post("/templates/sync")
def sync_workflow_templates(
    body: SyncWorkflowTemplatesRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    if body.department == "Marketing":
        count = container.workflow.sync_marketing_templates()
    elif body.department == "Sales":
        count = container.workflow.sync_sales_templates()
        # Also (re)wire the agent hierarchy for already-installed Sales departments,
        # so delegation works for installs that predate the Sales agent classes.
        from app.services.sales_graph import wire_sales_hierarchy
        from app.repositories.department_repository import DepartmentRepository
        company_id = auth["session"]["active_company_id"]
        for d in DepartmentRepository().get_by_company(company_id) or []:
            if (d.get("name") or "").lower() == "sales":
                wire_sales_hierarchy(d["id"])
    else:
        return error("Only Marketing and Sales template sync are supported currently",
                     status_code=400)
    return success(data={"synced": count}, message=f"Synced {count} workflow templates")


@router.post("/runs")
def start_workflow_run(
    body: StartWorkflowRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    user = auth.get("user") or {}
    started_by = user.get("email") or user.get("id") or "user"
    try:
        run = container.workflow.start_run(
            company_id, body.department_id, body.slug, body.inputs, started_by=started_by,
            chat_session_id=body.chat_session_id,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        return error(str(e), status_code=500)
    return success(data=run, message="Workflow started")


@router.get("/runs")
def list_workflow_runs(
    department_id: str | None = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    runs = container.workflow.list_runs(company_id, department_id)
    return success(data=runs)


@router.get("/runs/resumable")
def list_resumable_workflow_runs(
    department_id: str | None = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    runs = container.workflow.list_resumable_runs(company_id, department_id)
    return success(data=runs)


@router.post("/runs/{run_id}/resume")
def resume_workflow_run(
    run_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        run = container.workflow.resume_run(company_id, run_id)
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        return error(str(e), status_code=500)
    return success(data=run, message="Workflow resumed from checkpoint")


@router.get("/runs/{run_id}")
def get_workflow_run(
    run_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    run = container.workflow.get_run(company_id, run_id)
    if not run:
        return error("Run not found", code="NOT_FOUND", status_code=404)
    return success(data=run)


@router.post("/runs/{run_id}/advance")
def advance_workflow_run(
    run_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        run = container.workflow.advance_run(company_id, run_id)
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=run)


@router.post("/runs/{run_id}/cancel")
def cancel_workflow_run(
    run_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    user = auth.get("user") or {}
    cancelled_by = user.get("email") or user.get("id")
    try:
        run = container.workflow.cancel_run(company_id, run_id, cancelled_by=cancelled_by)
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=run, message="Workflow cancelled")


@router.post("/runs/{run_id}/takeover")
def takeover_workflow_run(
    body: TakeoverRunRequest,
    run_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    user = auth.get("user") or {}
    taken_over_by = user.get("email") or user.get("id")
    try:
        result = container.workflow.takeover_run(
            company_id, run_id, note=body.note, taken_over_by=taken_over_by,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=result, message="Workflow taken over")


@router.get("/graph/{department_id}")
def get_agent_graph(
    department_id: str = Path(...),
    run_id: str | None = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    graph = container.workflow.get_agent_graph(company_id, department_id, run_id=run_id)
    return success(data=graph)
