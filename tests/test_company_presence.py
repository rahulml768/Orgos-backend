"""Where a company already posts (LinkedIn, X) and two signup answers (migration 145).

All optional, typed by hand at signup, so every usual shape of a LinkedIn link and an X
handle is taken and stored one way; anything else is refused with an example. They are saved
in their own update, so a database a migration behind still saves the rest of the profile.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.company_schema import CreateCompanyRequest, UpdateCompanyProfileRequest
from app.services.company.company_service import CompanyService, save_presence

COMPANY_ID = "6f1c2c4e-1b2a-4c55-9a52-3d0f8e3f9a10"


@pytest.mark.parametrize("typed", [
    "linkedin.com/company/acme",
    "https://www.linkedin.com/company/acme/",
    "http://linkedin.com/company/acme?trk=public_profile",
    "  in.linkedin.com/company/acme  ",
])
def test_every_usual_linkedin_link_is_stored_one_way(typed):
    assert UpdateCompanyProfileRequest(linkedin_url=typed).linkedin_url == \
        "https://www.linkedin.com/company/acme"


@pytest.mark.parametrize("bad", ["acme", "https://facebook.com/acme", "linkedin.com",
                                 "https://notlinkedin.com/company/acme"])
def test_a_link_that_is_not_linkedin_is_refused_with_an_example(bad):
    with pytest.raises(ValidationError) as e:
        UpdateCompanyProfileRequest(linkedin_url=bad)
    assert "linkedin.com/company/" in str(e.value)


@pytest.mark.parametrize("typed", ["acme_hq", "@acme_hq", "x.com/acme_hq",
                                   "https://twitter.com/acme_hq?s=21", "https://www.x.com/acme_hq/"])
def test_every_usual_x_handle_is_stored_without_the_at(typed):
    assert UpdateCompanyProfileRequest(x_handle=typed).x_handle == "acme_hq"


@pytest.mark.parametrize("bad", ["acme hq", "@this_handle_is_far_too_long", "acme!", "@"])
def test_a_handle_x_would_not_allow_is_refused(bad):
    with pytest.raises(ValidationError) as e:
        UpdateCompanyProfileRequest(x_handle=bad)
    assert "@yourcompany" in str(e.value)


def test_empty_values_mean_clear_and_missing_ones_mean_untouched():
    body = UpdateCompanyProfileRequest(linkedin_url="  ", x_handle="")
    assert body.linkedin_url == "" and body.x_handle == ""
    assert "heard_about" not in body.model_dump(exclude_unset=True)


def test_tools_are_trimmed_kept_short_and_not_repeated():
    body = CreateCompanyRequest(name="Acme",
                                marketing_tools=[" HubSpot ", "hubspot", "Canva", "", "x" * 60])
    assert body.marketing_tools == ["HubSpot", "Canva", "x" * 40]
    assert len(CreateCompanyRequest(name="Acme",
                                    marketing_tools=[f"t{i}" for i in range(30)]).marketing_tools) == 20


def test_heard_about_is_capped():
    with pytest.raises(ValidationError):
        CreateCompanyRequest(name="Acme", heard_about="x" * 81)


class _Repo:
    def __init__(self, fail=None):
        self.updates: list[dict] = []
        self.fail = fail
        self.row = {"id": COMPANY_ID, "name": "Acme"}

    def update(self, _id, fields):
        if self.fail and set(fields) & {"linkedin_url", "x_handle", "heard_about", "marketing_tools"}:
            raise Exception(self.fail)
        self.updates.append(fields)
        self.row = {**self.row, **fields}
        return self.row

    def get_by_id(self, _id):
        return self.row


def test_only_what_was_sent_is_written_and_empty_clears():
    repo = _Repo()
    save_presence(repo, COMPANY_ID, {"linkedin_url": "", "x_handle": "acme_hq",
                                     "heard_about": None, "name": "Acme"})
    assert repo.updates == [{"linkedin_url": None, "x_handle": "acme_hq"}]


def test_nothing_sent_writes_nothing():
    repo = _Repo()
    assert save_presence(repo, COMPANY_ID, {"name": "Acme"}) is None and repo.updates == []


class _Cfg:
    def get(self, _id):
        return {}

    def upsert(self, *_a, **_k):
        pass


def _service(repo):
    svc = CompanyService.__new__(CompanyService)
    svc._company_repo = repo
    svc._search_cfg = _Cfg()
    return svc


def test_a_database_without_migration_145_still_saves_the_rest():
    """The PostgREST error for an unknown column. The name must still be saved."""
    repo = _Repo(fail="{'code': 'PGRST204', 'message': \"Could not find the 'x_handle' column\"}")
    out = _service(repo).save_profile(COMPANY_ID, {"name": "Acme Ltd", "x_handle": "acme_hq"})
    assert repo.updates == [{"name": "Acme Ltd"}]
    assert out["name"] == "Acme Ltd" and out["x_handle"] is None


def test_the_profile_reads_them_back():
    repo = _Repo()
    out = _service(repo).save_profile(COMPANY_ID, {"x_handle": "acme_hq",
                                                   "marketing_tools": ["Canva"]})
    assert out["x_handle"] == "acme_hq" and out["marketing_tools"] == ["Canva"]
    assert out["linkedin_url"] is None
