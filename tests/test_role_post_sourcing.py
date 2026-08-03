"""Sourcing from a post the company already made.

LinkedIn stopped taking new partners for its Job Posting API and Indeed's free feed
visibility ended, so job BOARDS are closed. Posting is not: a job post on a company page
is an ordinary post, and reading its comments is something this product already does
elsewhere. The loop runs on the door that is open.
"""

import pytest

from app.agents.hr.specialists import TalentSourcer
from app.services.role_post_service import RolePostService


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """LinkedIn and the company lookup are stubbed for every test in this file.

    What is being tested is what the tool does with comments, not whether this machine can
    reach LinkedIn - and a test that quietly falls through to a failed API call passes for
    the wrong reason, which is worse than failing.
    """
    monkeypatch.setattr(RolePostService, "read_comments",
                        lambda self, urn: {"raw": '{"comments": []}'})
    monkeypatch.setattr(
        "app.repositories.company_repository.CompanyRepository.find_one",
        lambda self, **kw: {"id": "co1", "public_slug": "orgos"})


def _sourcer(*, connected=True, requisition=None, found=None, comments=None):
    s = TalentSourcer.__new__(TalentSourcer)
    s.company_id = "co1"
    s.node = {"name": "Quinn", "department_id": "hr"}
    s.provider_connected = lambda p: connected
    s.llm_json = lambda instruction, evidence="", **kw: dict(found or {"interested": []})
    s._err = lambda tool, msg: ({"error": msg}, {"type": "error", "tool": tool})

    req = requisition or {"id": "req1", "title": "QA Engineer", "public_slug": "qa-engineer",
                          "published_at": "2026-08-01T00:00:00Z",
                          "role_spec": {"post": {"urn": "urn:li:activity:1"}}}

    class Hiring:
        def get_requisition(self, rid):
            return dict(req) if rid == req["id"] else None

    s._hiring_stub = Hiring()
    type(s)._hiring = property(lambda self: self._hiring_stub)
    return s


# ── Finding the post again later ─────────────────────────────────────────────

def test_a_post_url_is_turned_into_something_that_can_be_read_back():
    for url in ("https://www.linkedin.com/feed/update/urn:li:activity:7123456789012345678/",
                "https://www.linkedin.com/posts/acme_hiring-activity-7123456789012345678-AbCd"):
        assert RolePostService.extract_urn(url) == "urn:li:activity:7123456789012345678"


def test_the_post_is_remembered_on_the_requisition():
    """The interesting comments arrive over days, and a link that lives in one chat message
    is one nobody can find on Thursday."""
    spec = RolePostService.remember_post({"role_spec": {"mission": "own quality"}},
                                         "urn:li:activity:99")
    assert spec["post"]["urn"] == "urn:li:activity:99"
    assert spec["mission"] == "own quality"        # nothing else was trampled


# ── Not posting into a void ──────────────────────────────────────────────────

def test_a_role_not_on_the_careers_page_is_not_posted():
    """Sending people to a page that does not exist is worse than not asking them."""
    s = _sourcer(requisition={"id": "req1", "title": "QA", "published_at": None,
                              "role_spec": {}})
    res, _ = s._post_role({"requisition_id": "req1", "post_text": "we are hiring"})

    assert "careers page" in res["error"]


def test_nothing_is_posted_when_linkedin_is_not_connected():
    s = _sourcer(connected=False)
    res, _ = s._post_role({"requisition_id": "req1", "post_text": "we are hiring"})
    assert "isn't connected" in res["error"]


# ── What a comment is, and is not ────────────────────────────────────────────

def test_commenters_are_never_written_in_as_candidates():
    """A comment gives a name and nothing else - no résumé, no address, no way to tell
    whether they applied last month. As a candidate row it cannot be screened or emailed."""
    s = _sourcer(found={"interested": [{"name": "Asha", "comment": "how do I apply?"}]})
    res, _ = s._read_role_interest({"requisition_id": "req1"})

    assert res["count"] == 1
    assert "not candidates" in res["note"]
    assert "careers" in res["suggested_reply"]


def test_the_reply_carries_the_link_that_makes_it_an_application():
    s = _sourcer(found={"interested": [{"name": "Asha", "comment": "interested"}]})
    res, _ = s._read_role_interest({"requisition_id": "req1"})
    assert "/careers/" in res["suggested_reply"]


def test_with_no_public_page_it_refuses_to_reply_at_all():
    """A reply with no way to apply wastes the one message they will read."""
    s = _sourcer(requisition={"id": "req1", "title": "QA", "public_slug": None,
                              "published_at": "2026-08-01T00:00:00Z",
                              "role_spec": {"post": {"urn": "urn:li:activity:1"}}},
                 found={"interested": [{"name": "Asha", "comment": "interested"}]})
    res, _ = s._read_role_interest({"requisition_id": "req1"})

    assert res["suggested_reply"] is None
    assert "publish it first" in res["instruction"]


def test_nobody_interested_is_reported_as_nobody():
    s = _sourcer(found={"interested": []})
    res, _ = s._read_role_interest({"requisition_id": "req1"})

    assert res["interested"] == []
    assert "invent" in res["instruction"]


def test_a_role_with_no_recorded_post_says_so_rather_than_guessing():
    s = _sourcer(requisition={"id": "req1", "title": "QA", "public_slug": "qa",
                              "published_at": "2026-08-01T00:00:00Z", "role_spec": {}})
    res, _ = s._read_role_interest({"requisition_id": "req1"})
    assert "No post is recorded" in res["error"]


def test_replying_is_always_put_to_a_person_first():
    """One agent-shaped reply under a job post is public in a way an email never is."""
    s = _sourcer(found={"interested": [{"name": "Asha", "comment": "interested"}]})
    res, _ = s._read_role_interest({"requisition_id": "req1"})

    assert "ask the owner before posting" in res["instruction"].lower()
