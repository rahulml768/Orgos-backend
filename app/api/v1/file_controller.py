from typing import Optional

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel

from app.core.dependencies import get_current_user_with_session
from app.core.response import error, success

router = APIRouter(prefix="/files", tags=["files"])


class UploadUrlRequest(BaseModel):
    area: str
    owner_id: str
    filename: str
    content_type: str
    size_bytes: int


def _store():
    from app.services.object_storage import object_store
    return object_store


def _repo():
    from app.repositories.file_repository import FileRepository
    return FileRepository()


def _out(row: dict) -> dict:
    return {"id": row["id"], "area": row["area"], "owner_id": row["owner_id"], "filename": row["filename"],
            "content_type": row["content_type"], "size_bytes": row["size_bytes"], "status": row["status"],
            "created_at": row["created_at"]}


def _off():
    return error("File storage is not set up on this server yet.", code="STORAGE_OFF", status_code=503)


@router.post("/upload-url")
def upload_url(body: UploadUrlRequest, auth: dict = Depends(get_current_user_with_session)):
    """Step 1 of an upload: record the file as pending and hand back a presigned POST for S3."""
    store = _store()
    if not store.enabled():
        return _off()
    company_id = auth["session"]["active_company_id"]
    try:
        filename = store.check_upload(body.filename, body.content_type, body.size_bytes)
        file_id = store.new_file_id()
        key = store.key_for(company_id, body.area, body.owner_id, file_id, filename)
    except store.FileRefused as e:
        return error(str(e), code="FILE_REFUSED", status_code=400)
    row = _repo().create_pending(
        file_id=file_id, company_id=company_id, area=body.area, owner_id=body.owner_id, s3_key=key,
        filename=filename, content_type=body.content_type.strip(), size_bytes=body.size_bytes,
        uploaded_by=auth.get("user_id"))
    if not row:
        return error("Could not start the upload.", code="NOT_RECORDED", status_code=500)
    upload = store.presign_upload(key, body.content_type.strip())
    return success(data={"file": _out(row), "upload": upload})


@router.post("/{file_id}/complete")
def complete_upload(file_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    """Step 3: after the browser has sent the file to S3, confirm it is really there and make it usable."""
    store = _store()
    if not store.enabled():
        return _off()
    company_id = auth["session"]["active_company_id"]
    row = _repo().get(company_id, file_id)
    if not row:
        return error("File not found", status_code=404)
    found = store.head(row["s3_key"])
    if not found:
        return error("The file has not arrived in storage yet. Try the upload again.", code="NOT_UPLOADED",
                     status_code=409)
    if found["size_bytes"] > store.max_upload_bytes():
        store.delete(row["s3_key"])
        return error("That file is too large.", code="FILE_REFUSED", status_code=400)
    ready = _repo().mark_ready(company_id, file_id, found["size_bytes"], found["content_type"] or row["content_type"])
    if row["area"] == "documents":
        _index_for_search(company_id, row, found["size_bytes"], auth.get("user_id"))
    return success(data=_out(ready or row))


def _index_for_search(company_id: str, row: dict, size_bytes: int, user_id: str | None) -> None:
    """A document dropped on the Documents page becomes something Alex and the team can
    search, in the background so the upload is not held up by reading and embedding it."""
    import threading

    def run():
        try:
            from app.services.knowledge_base.ingest import index_stored_file
            index_stored_file(company_id, row["id"], row["filename"], row["s3_key"],
                              size_bytes=size_bytes, created_by=user_id)
        except Exception as e:  # noqa: BLE001 - the file is stored; only search is missing
            from app.core.logger import get_logger
            get_logger(__name__).warning(f"documents: {row['filename']} not indexed for search: {e}")

    threading.Thread(target=run, name=f"kb-file-{row['id'][:8]}", daemon=True).start()


@router.get("")
def list_files(
    area: str = Query(...),
    owner_id: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    store = _store()
    if area not in store.AREAS:
        return error(f"Unknown file area '{area}'.", code="FILE_REFUSED", status_code=400)
    return success(data=[_out(r) for r in _repo().listing(company_id, area, owner_id)])


@router.get("/{file_id}/download-url")
def download_url(file_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    """A link that works for a few minutes. It is made fresh on each ask, so a leaked link is short-lived."""
    store = _store()
    if not store.enabled():
        return _off()
    company_id = auth["session"]["active_company_id"]
    row = _repo().get(company_id, file_id)
    if not row or row["status"] != "ready":
        return error("File not found", status_code=404)
    out = store.presign_download(row["s3_key"], row["filename"], row["content_type"])
    return success(data={**out, "filename": row["filename"]})


@router.delete("/{file_id}")
def delete_file(file_id: str = Path(...), auth: dict = Depends(get_current_user_with_session)):
    store = _store()
    company_id = auth["session"]["active_company_id"]
    row = _repo().get(company_id, file_id)
    if not row:
        return error("File not found", status_code=404)
    if store.enabled():
        store.delete(row["s3_key"])
    _repo().remove(company_id, file_id)
    if row["area"] == "documents":
        # Deleted means deleted: the text indexed for search goes with the file.
        try:
            from app.services.knowledge_base.ingest import forget_stored_file
            forget_stored_file(company_id, file_id)
        except Exception as e:  # noqa: BLE001
            from app.core.logger import get_logger
            get_logger(__name__).warning(f"documents: search index not cleared for {file_id}: {e}")
    return success(data={"id": file_id}, message="File deleted")
