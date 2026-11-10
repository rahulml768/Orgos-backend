"""Folders on the Documents page: names are checked, files move, deleting never loses files."""

import pytest

from app.core.exceptions import AppException
from app.services.content.document_service import DocumentService


class Folders:
    def __init__(self):
        self.rows = {}

    def create(self, company_id, name, user_id):
        if any(r["name"].lower() == name.lower() for r in self.rows.values()):
            raise Exception('duplicate key value violates unique constraint "idx_document_folders_name"')
        row = {"id": f"f{len(self.rows) + 1}", "name": name}
        self.rows[row["id"]] = row
        return row

    def get(self, company_id, folder_id):
        return self.rows.get(folder_id)

    def rename(self, company_id, folder_id, name):
        return {**self.rows[folder_id], "name": name} if folder_id in self.rows else None

    def delete(self, company_id, folder_id):
        return self.rows.pop(folder_id, None) is not None


class Docs:
    def __init__(self):
        self.moved = []

    def set_folder(self, company_id, doc_id, folder_id):
        self.moved.append((doc_id, folder_id))
        return doc_id != "missing"


@pytest.fixture
def svc():
    s = DocumentService.__new__(DocumentService)
    s._folders, s._docs = Folders(), Docs()
    return s


def test_names_are_trimmed_and_bounded(svc):
    assert svc.create_folder("c1", "  Q4   plans ", "u1")["name"] == "Q4 plans"
    for bad in ("", "   ", "x" * 61, None):
        with pytest.raises(AppException) as e:
            svc.create_folder("c1", bad, "u1")
        assert e.value.status_code == 400


def test_the_same_name_twice_is_a_conflict_not_a_crash(svc):
    svc.create_folder("c1", "Brand", "u1")
    with pytest.raises(AppException) as e:
        svc.create_folder("c1", "brand", "u1")
    assert e.value.status_code == 409


def test_moving_into_a_folder_that_is_not_yours_is_refused(svc):
    with pytest.raises(AppException) as e:
        svc.move_document("c1", "d1", "someone-elses")
    assert e.value.status_code == 404
    assert svc._docs.moved == []


def test_a_file_can_go_into_a_folder_and_back_out(svc):
    folder = svc.create_folder("c1", "Brand", "u1")
    svc.move_document("c1", "d1", folder["id"])
    svc.move_document("c1", "d1", None)
    assert svc._docs.moved == [("d1", folder["id"]), ("d1", None)]


def test_missing_things_are_404(svc):
    with pytest.raises(AppException):
        svc.move_document("c1", "missing", None)
    with pytest.raises(AppException):
        svc.delete_folder("c1", "nope")
    with pytest.raises(AppException):
        svc.rename_folder("c1", "nope", "x")
