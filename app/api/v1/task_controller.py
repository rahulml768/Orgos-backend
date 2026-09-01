from fastapi import APIRouter, Depends, File, HTTPException, Path, Query, UploadFile
from fastapi.responses import FileResponse
from typing import Optional
from app.schemas.task_schema import CreateTaskRequest, UpdateTaskRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error
from app.services.workflow.task_attachment_service import TaskAttachmentService

router = APIRouter(prefix="/tasks", tags=["tasks"])
_attachments = TaskAttachmentService()


@router.post("/{task_id}/attachments")
async def upload_task_attachment(
    task_id: str = Path(...),
    file: UploadFile = File(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Attach the actual work - a doc, image or spreadsheet - to a task."""
    company_id = auth["session"]["active_company_id"]
    try:
        record = _attachments.add(company_id, task_id, file.filename or "file",
                                  await file.read())
    except ValueError as e:
        return error(str(e), code="ATTACHMENT_REJECTED", status_code=400)
    return success(data=record)


@router.get("/{task_id}/attachments")
def list_task_attachments(
    task_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    return success(data=_attachments.list(company_id, task_id))


@router.get("/{task_id}/attachments/{name}")
def download_task_attachment(
    task_id: str = Path(...),
    name: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    path = TaskAttachmentService.resolve_path(company_id, task_id, name)
    if not path:
        raise HTTPException(404, "File not found")
    return FileResponse(path, filename=path.name)


@router.delete("/{task_id}/attachments/{name}")
def delete_task_attachment(
    task_id: str = Path(...),
    name: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    return success(data={"removed": _attachments.remove(company_id, task_id, name)})


@router.get("/")
def list_tasks(
    status: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    tasks = container.task.get_tasks(company_id, status)
    return success(data=tasks)


@router.get("/{task_id}")
def get_task(
    task_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Full task incl. the delegated deliverable (`output`)."""
    company_id = auth["session"]["active_company_id"]
    task = container.task.get_task(task_id, company_id)
    if not task:
        return error("Task not found", status_code=404)
    return success(data=task)


@router.post("/")
def create_task(
    body: CreateTaskRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    task = container.task.create_task(company_id, body.model_dump(exclude_none=True))
    return success(data=task, status_code=201)


@router.patch("/{task_id}")
def update_task(
    body: UpdateTaskRequest,
    task_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    task = container.task.update_task(task_id, company_id, body.model_dump(exclude_none=True))
    return success(data=task)


@router.post("/{task_id}/assist")
def assist_task(
    task_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    """Draft a response from an AI agent for the assignee to review/edit."""
    company_id = auth["session"]["active_company_id"]
    try:
        draft = container.task.request_assistance(task_id, company_id)
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data={"draft": draft})
