"""Company documents API - browse generated deliverables + uploaded files."""

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel
from typing import Optional

from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import error, success
from app.core.exceptions import AppException

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/")
def list_documents(
    category: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    """List the company's documents (generated deliverables + uploads), recent first."""
    company_id = auth["session"]["active_company_id"]
    docs = container.document.list_documents(company_id, category=category)
    return success(data=docs)


class FolderBody(BaseModel):
    name: str
    parent_id: Optional[str] = None


class MoveBody(BaseModel):
    folder_id: Optional[str] = None


def _company(auth: dict) -> str:
    return auth["session"]["active_company_id"]


@router.get("/folders")
def list_folders(auth: dict = Depends(get_current_user_with_session)):
    return success(data=container.document.list_folders(_company(auth)))


@router.post("/folders")
def create_folder(body: FolderBody, auth: dict = Depends(get_current_user_with_session)):
    try:
        return success(data=container.document.create_folder(_company(auth), body.name, auth.get("user_id"), body.parent_id))
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)


@router.patch("/folders/{folder_id}")
def rename_folder(body: FolderBody, folder_id: str = Path(...),
                  auth: dict = Depends(get_current_user_with_session)):
    try:
        return success(data=container.document.rename_folder(_company(auth), folder_id, body.name))
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    try:
        container.document.delete_folder(_company(auth), folder_id)
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data={"deleted": True})


@router.patch("/{doc_id}/folder")
def move_document(body: MoveBody, doc_id: str = Path(...),
                  auth: dict = Depends(get_current_user_with_session)):
    """Put a file in a folder, or back at the top level with folder_id null."""
    try:
        container.document.move_document(_company(auth), doc_id, body.folder_id)
    except AppException as e:
        return error(e.message, code=e.code, status_code=e.status_code)
    return success(data={"moved": True})
