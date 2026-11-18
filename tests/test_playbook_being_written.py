"""A week planned while the playbook is still being written is told which documents are coming."""
from app.services.departments import marketing_foundation as mf


class Repo:
    def __init__(self, job, keys):
        self._job, self._keys = job, keys

    def job(self, company_id):
        return self._job

    def list(self, company_id):
        return [{"document_key": k} for k in self._keys]


def test_the_documents_still_coming_are_named_while_the_setup_runs(monkeypatch):
    monkeypatch.setattr("app.repositories.marketing_foundation_repository.MarketingFoundationRepository",
                        lambda: Repo({"status": "running"}, ["product_information"]))
    note = mf.being_written("co")
    assert "Brand voice" in note and "Product information" not in note and "Do not hand anyone" in note


def test_nothing_is_said_once_the_setup_is_done_or_never_started(monkeypatch):
    for job in ({"status": "ready"}, None):
        monkeypatch.setattr("app.repositories.marketing_foundation_repository.MarketingFoundationRepository",
                            lambda job=job: Repo(job, []))
        assert mf.being_written("co") == ""
