"""The files API: upload in three steps (ask for a URL, send to S3, confirm), read through a fresh
download link, all scoped to the company. The store and the index are stand-ins."""
import json

import pytest

from app.api.v1 import file_controller as ctl
from app.services.object_storage import object_store as store

AUTH = {"user_id": "u1", "session": {"active_company_id": "co"}}


def _data(resp):
    return resp["data"] if isinstance(resp, dict) else json.loads(resp.body)["data"]


class FakeRepo:
    rows: dict = {}

    def create_pending(self, **kw):
        row = {"id": kw["file_id"], "company_id": kw["company_id"], "area": kw["area"], "owner_id": kw["owner_id"],
               "s3_key": kw["s3_key"], "filename": kw["filename"], "content_type": kw["content_type"],
               "size_bytes": kw["size_bytes"], "status": "pending", "created_at": "2026-11-14T10:00:00+00:00"}
        self.rows[row["id"]] = row
        return row

    def get(self, company_id, file_id):
        r = self.rows.get(file_id)
        return r if r and r["company_id"] == company_id else None

    def mark_ready(self, company_id, file_id, size_bytes, content_type):
        self.rows[file_id].update(status="ready", size_bytes=size_bytes, content_type=content_type)
        return self.rows[file_id]

    def listing(self, company_id, area, owner_id=None, limit=200):
        return [r for r in self.rows.values() if r["company_id"] == company_id and r["area"] == area
                and r["status"] == "ready" and (not owner_id or r["owner_id"] == owner_id)]

    def remove(self, company_id, file_id):
        return self.rows.pop(file_id, None) is not None


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    FakeRepo.rows = {}
    monkeypatch.setenv("S3_BUCKET", "agentra-test")
    monkeypatch.setattr(ctl, "_repo", lambda: FakeRepo())
    stored = {"present": True}
    monkeypatch.setattr(store, "presign_upload", lambda key, ctype, max_bytes=None:
                        {"url": "https://s3.example/post", "fields": {"key": key}, "expires_in": 900})
    monkeypatch.setattr(store, "presign_download", lambda key, name, ctype="":
                        {"url": f"https://s3.example/get/{key}", "expires_in": 300})
    monkeypatch.setattr(store, "head", lambda key: {"size_bytes": 1234, "content_type": "application/pdf"} if stored["present"] else None)
    monkeypatch.setattr(store, "delete", lambda key: True)
    return stored


def _ask(**kw):
    body = {"area": "documents", "owner_id": "task-1", "filename": "Plan.pdf", "content_type": "application/pdf", "size_bytes": 1234}
    return ctl.upload_url(ctl.UploadUrlRequest(**{**body, **kw}), AUTH)


def test_the_three_step_upload_ends_with_a_ready_file_under_the_companys_key():
    asked = _data(_ask())
    f = asked["file"]
    assert f["status"] == "pending" and asked["upload"]["url"].startswith("https://s3.example")
    assert asked["upload"]["fields"]["key"] == f"companies/co/documents/task-1/{f['id']}/Plan.pdf"
    done = _data(ctl.complete_upload(f["id"], AUTH))
    assert done["status"] == "ready" and done["size_bytes"] == 1234
    assert [x["id"] for x in _data(ctl.list_files("documents", "task-1", AUTH))] == [f["id"]]


def test_completing_before_the_file_arrived_is_a_clear_409(setup):
    f = _data(_ask())["file"]
    setup["present"] = False
    assert ctl.complete_upload(f["id"], AUTH).status_code == 409
    assert _data(ctl.list_files("documents", None, AUTH)) == []        # still pending: not listed


def test_bad_requests_are_refused_before_anything_is_recorded():
    assert _ask(filename="run.exe").status_code == 400
    assert _ask(area="secrets").status_code == 400
    assert _ask(size_bytes=0).status_code == 400
    assert FakeRepo.rows == {}


def test_a_download_link_is_made_only_for_a_ready_file_of_this_company():
    f = _data(_ask())["file"]
    assert ctl.download_url(f["id"], AUTH).status_code == 404            # still pending
    ctl.complete_upload(f["id"], AUTH)
    link = _data(ctl.download_url(f["id"], AUTH))
    assert link["url"].startswith("https://s3.example/get/companies/co/") and link["expires_in"] == 300
    other = {"user_id": "u2", "session": {"active_company_id": "someone-else"}}
    assert ctl.download_url(f["id"], other).status_code == 404


def test_deleting_removes_the_file_and_the_object():
    f = _data(_ask())["file"]
    ctl.complete_upload(f["id"], AUTH)
    ctl.delete_file(f["id"], AUTH)
    assert ctl.download_url(f["id"], AUTH).status_code == 404


def test_without_a_bucket_the_api_says_storage_is_not_set_up(monkeypatch):
    monkeypatch.delenv("S3_BUCKET")
    out = _ask()
    assert out.status_code == 503 and json.loads(out.body)["code"] == "STORAGE_OFF"
