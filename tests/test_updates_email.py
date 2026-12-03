"""Updates go to the address the workspace chose; without one, to the owner's login email as before."""
import pytest

from app.core.exceptions import BadRequestException
from app.services.social import digest_delivery as dd
from app.services.company.company_service import CompanyService


def test_a_chosen_address_wins_over_the_login_email(monkeypatch):
    monkeypatch.setattr(dd, "owner_email", lambda owner_id: "login@ourco.example")
    assert dd.updates_address({"id": "c1", "owner_id": "u1", "updates_email": "updates@ourco.example"}) == "updates@ourco.example"


def test_without_one_the_login_email_is_used(monkeypatch):
    monkeypatch.setattr(dd, "owner_email", lambda owner_id: "login@ourco.example")
    assert dd.updates_address({"id": "c1", "owner_id": "u1", "updates_email": None}) == "login@ourco.example"
    assert dd.updates_address({"id": "not-a-uuid", "owner_id": "u1"}) == "login@ourco.example"   # nothing stored to read


def test_a_partial_row_reads_the_saved_address(monkeypatch):
    monkeypatch.setattr(dd, "owner_email", lambda owner_id: "login@ourco.example")
    monkeypatch.setattr(dd, "_stored_updates_email", lambda cid: "updates@ourco.example")
    assert dd.updates_address({"id": "c1", "owner_id": "u1"}) == "updates@ourco.example"


class _Repo:
    def __init__(self, row):
        self.row, self.writes = row, []

    def update(self, _id, fields):
        self.writes.append(fields)
        return {**self.row, **fields}


def _service(row):
    svc = CompanyService.__new__(CompanyService)
    svc._company_repo = _Repo(row)
    return svc


def test_saving_validates_and_normalises_the_address():
    svc = _service({"id": "c1"})
    saved = svc._save_updates_email("00000000-0000-0000-0000-000000000001", {"id": "c1"}, "  Updates@OurCo.example ")
    assert saved["updates_email"] == "updates@ourco.example"
    with pytest.raises(BadRequestException):
        svc._save_updates_email("00000000-0000-0000-0000-000000000001", {"id": "c1"}, "not an email")


def test_an_empty_value_clears_it_and_an_unchanged_one_writes_nothing():
    svc = _service({"id": "c1", "updates_email": "updates@ourco.example"})
    uid = "00000000-0000-0000-0000-000000000001"
    assert svc._save_updates_email(uid, {"updates_email": "updates@ourco.example"}, "updates@ourco.example") is None
    assert svc._company_repo.writes == []
    assert svc._save_updates_email(uid, {"updates_email": "updates@ourco.example"}, "")["updates_email"] is None
    assert svc._save_updates_email(uid, {}, "") is None                  # before migration 155: nothing to clear, no write
