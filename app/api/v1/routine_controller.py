"""Routines over HTTP: thin handlers, every rule lives in RoutineService."""
from fastapi import APIRouter, Depends, Path, Query

from app.core.dependencies import get_current_user_with_session, get_rbac_context
from app.core.response import error, success
from app.schemas.routine_schema import CreateRoutineRequest, RoutineActionRequest
from app.services.company.rbac_service import RbacService
from app.services.routines.service import RoutineError, RoutineService

router = APIRouter(prefix="/routines", tags=["routines"])

_START_PERMISSION = "approvals.review_ceo"     # whoever may approve for the founder may start a routine


def _service() -> RoutineService:
    return RoutineService()


def _may_start(rbac: dict) -> bool:
    return RbacService().has_permission(rbac or {}, _START_PERMISSION)


@router.get("/")
def list_routines(auth: dict = Depends(get_current_user_with_session)):
    return success(data=_service().list(auth["session"]["active_company_id"]))


@router.post("/")
def create_routine(body: CreateRoutineRequest, auth: dict = Depends(get_current_user_with_session),
                   rbac: dict = Depends(get_rbac_context)):
    """Made on this page by someone who may approve, it starts now; anyone else's waits in Approvals."""
    company_id = auth["session"]["active_company_id"]
    from app.services.company.company_clock import company_timezone
    try:
        routine = _service().create(
            company_id, title=body.title, brief=body.brief, cadence=body.cadence,
            run_at=body.run_at, tz=body.timezone or company_timezone(company_id) or "UTC",
            weekday=body.weekday, month_day=body.month_day, team=body.team,
            created_by=auth.get("user_id"), approved=_may_start(rbac))
    except RoutineError as e:
        return error(str(e), code="ROUTINE_INVALID", status_code=400)
    if routine.get("duplicate"):
        return error("A routine with this title already exists.", code="ROUTINE_EXISTS", status_code=409)
    return success(data=routine, status_code=201)


@router.patch("/{routine_id}")
def act_on_routine(body: RoutineActionRequest, routine_id: str = Path(...),
                   auth: dict = Depends(get_current_user_with_session),
                   rbac: dict = Depends(get_rbac_context)):
    """start (the one approval), pause or resume; starting and resuming need approval rights."""
    company_id = auth["session"]["active_company_id"]
    if body.action in ("start", "resume") and not _may_start(rbac):
        return error("Only someone who can approve for the company can start a routine.",
                     code="FORBIDDEN", status_code=403)
    service = _service()
    try:
        if body.action == "start":
            return success(data=service.activate(company_id, routine_id)["routine"])
        return success(data=getattr(service, body.action)(company_id, routine_id))
    except RoutineError as e:
        return error(str(e), code="ROUTINE_INVALID", status_code=400)


@router.delete("/{routine_id}")
def cancel_routine(routine_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    try:
        return success(data=_service().cancel(auth["session"]["active_company_id"], routine_id))
    except RoutineError as e:
        return error(str(e), code="ROUTINE_INVALID", status_code=400)


@router.get("/{routine_id}/runs")
def routine_runs(routine_id: str = Path(...), limit: int = Query(10, ge=1, le=50),
                 auth: dict = Depends(get_current_user_with_session)):
    try:
        return success(data=_service().runs(auth["session"]["active_company_id"], routine_id, limit))
    except RoutineError as e:
        return error(str(e), code="ROUTINE_INVALID", status_code=404)
