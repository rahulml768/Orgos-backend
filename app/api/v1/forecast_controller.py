"""
Operational Forecasting API - task, workflow, and department forecasts.

All responses are pure data (no LLM) so they are fast and hallucination-free.
"""

from dataclasses import asdict
from fastapi import APIRouter, Depends, Query
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.services.ops_forecast_service import OpsForecastService

router = APIRouter(prefix="/forecasts", tags=["forecasts"])


def _svc() -> OpsForecastService:
    return OpsForecastService()


# ── Task Forecasting ──────────────────────────────────────────────────────────

@router.get("/task")
def forecast_task(
    department_id: str = Query(..., description="Department the task will run in"),
    task: str = Query(..., description="Natural-language task description"),
    auth: dict = Depends(get_current_user_with_session),
):
    """
    Estimate effort, likely agent, and risk for a single task.
    Returns: capability_tag, agent, score, estimated_minutes, risk, risk_flags.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        result = _svc().forecast_task(company_id, department_id, task)
        return success(data=asdict(result))
    except Exception as e:
        return error(str(e))


# ── Workflow Forecasting ──────────────────────────────────────────────────────

@router.get("/workflow")
def forecast_workflow(
    department_id: str = Query(...),
    template_slug: str = Query(..., description="Workflow template slug"),
    auth: dict = Depends(get_current_user_with_session),
):
    """
    Per-step risk breakdown and total duration estimate for a workflow.
    Returns: steps[], estimated_total_minutes, historical_avg, revision_probability,
             bottleneck_role, confidence.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        result = _svc().forecast_workflow(company_id, department_id, template_slug)
        return success(data=asdict(result))
    except Exception as e:
        return error(str(e))


# ── Department Forecasting ────────────────────────────────────────────────────

@router.get("/department")
def forecast_department(
    department_id: str = Query(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """
    Capacity, throughput, health score, and bottlenecks for a department.
    Returns: health_score, weekly_throughput, avg_completion_minutes, success_rate,
             bottleneck_role, weak_capabilities, pending_approvals, trend.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        result = _svc().forecast_department(company_id, department_id)
        return success(data=asdict(result))
    except Exception as e:
        return error(str(e))
