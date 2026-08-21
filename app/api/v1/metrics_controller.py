"""
Agent Metrics & Token Budget API.

All endpoints require a valid session - company_id is pulled from the JWT.
"""

from datetime import date, timedelta
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from typing import Optional
from app.core.dependencies import get_current_user_with_session, require_full_access_ctx
from app.core.response import success, error
from app.services.company.metrics_service import MetricsService

router = APIRouter(prefix="/metrics", tags=["metrics"])


def _svc() -> MetricsService:
    return MetricsService()


# ── Usage endpoints ───────────────────────────────────────────────────────────

@router.get("/agents")
def get_agent_usage(
    date_from: str = Query(
        default=None,
        description="Start date YYYY-MM-DD (defaults to 30 days ago)",
    ),
    date_to: str = Query(
        default=None,
        description="End date YYYY-MM-DD (defaults to today)",
    ),
    agent_id: Optional[str] = Query(default=None),
    department_id: Optional[str] = Query(default=None),
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    """
    Per-agent token usage, LLM call count, cost, and task outcomes.
    Defaults to the last 30 days when no dates provided.
    """
    company_id = auth["session"]["active_company_id"]
    today = date.today()
    df = date_from or (today - timedelta(days=30)).isoformat()
    dt = date_to   or today.isoformat()
    try:
        data = _svc().get_agent_usage(
            company_id, df, dt,
            agent_id=agent_id, department_id=department_id,
        )
        return success(data=data)
    except Exception as e:
        return error(str(e))


@router.get("/budget")
def get_budget_status(
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    """
    Current month token/cost usage vs budget limits.
    Includes alert flags when usage crosses alert_threshold_pct.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        data = _svc().get_budget_status(company_id)
        return success(data=data)
    except Exception as e:
        return error(str(e))


# ── Budget management ─────────────────────────────────────────────────────────

class BudgetRequest(BaseModel):
    monthly_token_limit:    Optional[int]   = None
    monthly_cost_limit_usd: Optional[float] = None
    alert_threshold_pct:    int             = 80


@router.put("/budget")
def set_budget(
    body: BudgetRequest,
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_full_access_ctx),
):
    """
    Set or update the company's monthly token / cost budget.
    Pass null to remove a limit. alert_threshold_pct (default 80) controls
    when budget alerts start appearing in GET /budget.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        saved = _svc().set_budget(
            company_id,
            monthly_token_limit=body.monthly_token_limit,
            monthly_cost_limit_usd=body.monthly_cost_limit_usd,
            alert_threshold_pct=body.alert_threshold_pct,
        )
        return success(data=saved)
    except Exception as e:
        return error(str(e))
