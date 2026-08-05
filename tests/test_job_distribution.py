"""Getting a published role onto job boards.

Two things can go wrong here and neither shows up as an error:

  * **The feed says more than the careers page does.** A feed built from the raw
    requisition row would carry the screening bar, the internal budget, a recruiter's
    note - straight onto Indeed. So every post goes through the same serializer the
    website uses, and the test for it asserts on the absence of things rather than the
    presence.
  * **The board claims more than it knows.** A feed is pulled, not pushed: publishing
    puts a role in a document, and whether anyone fetched it is a fact about the crawler.
    Reporting that as "live on Indeed" is a lie a recruiter will act on, so `listed` and
    `live` are different states and the feed adapter can only ever produce the first.

The salary tests are the third: boards rank paid posts higher, which is exactly the
pressure that produces an invented band.
"""

import types

import pytest

from app.services.distribution.base import DistributionResult, JobPost
from app.services.distribution.feed import JobFeedAdapter, build_json, build_xml
from app.services.distribution.registry import all_adapters, get_adapter
from app.services.distribution.service import DistributionService

COMPANY = {"id": "co1", "name": "Zavorik", "public_slug": "zavorik"}


def _req(**over):
    return {
        "id": "r1",
        "company_id": "co1",
        "title": "Backend Engineer",
        "public_slug": "backend-engineer",
        "published_at": "2026-08-01T00:00:00Z",
        "status": "open",
        "public_description": "Own the API and the data model.",
        "location": "Remote, India",
        "employment_type": "Full-time",
        "target_department_id": "d1",
        "role_spec": {
            "mission": "Own the API.",
            # The internal screening bar, which must never leave the building.
            "screening_skills": {"must": ["Node.js", "PostgreSQL"]},
            "budget_inr": "30L",
        },
        **over,
    }


def _svc(reqs=None):
    svc = DistributionService.__new__(DistributionService)
    rows = list(reqs or [])
    svc._reqs = types.SimpleNamespace(
        list_published=lambda cid, limit=50: [r for r in rows if r.get("company_id") == cid],
    )
    return svc


@pytest.fixture(autouse=True)
def no_department_lookup(monkeypatch):
    monkeypatch.setattr("app.services.distribution.service.dept_names",
                        lambda ids: {"d1": "Engineering"})


@pytest.fixture(autouse=True)
def no_distribution_writes(monkeypatch):
    monkeypatch.setattr(DistributionService, "_record", lambda *a, **k: None)


# ── The post carries only what the website carries ───────────────────────────

def test_a_post_is_built_from_the_public_view_and_nothing_else():
    from app.core.config import FRONTEND_URL

    post = _svc().build_post(COMPANY, _req())
    assert post.title == "Backend Engineer"
    # Built from the configured public address, so a deployed environment advertises the
    # deployed careers page rather than whatever a developer had running.
    assert post.url == f"{FRONTEND_URL}/careers/zavorik/backend-engineer"
    assert post.team == "Engineering"

    blob = str(post)
    assert "screening_skills" not in blob and "Node.js" not in blob
    assert "30L" not in blob and "budget" not in blob


def test_the_xml_feed_never_leaks_the_internal_record():
    svc = _svc([_req()])
    xml = svc.feed(COMPANY, "xml")
    assert "<title><![CDATA[Backend Engineer]]></title>" in xml
    for secret in ("screening_skills", "Node.js", "30L", "budget_inr", "role_spec"):
        assert secret not in xml


def test_a_role_with_no_description_is_left_out_rather_than_posted_empty():
    """Aggregators reject an empty post and candidates ignore one."""
    bare = _req(public_description=None, role_spec={})
    assert _svc().build_post(COMPANY, bare) is None


def test_only_published_still_hiring_roles_reach_the_feed():
    svc = _svc([
        _req(id="live"),
        _req(id="draft", published_at=None, public_slug="draft-role"),
        _req(id="filled", status="filled", public_slug="filled-role"),
    ])
    posts = svc.posts_for(COMPANY)
    assert [p.slug for p in posts] == ["backend-engineer"]


def test_a_workspace_with_no_public_slug_produces_no_posts():
    """There is nowhere for the job to link back to."""
    assert _svc().build_post({"id": "co1", "name": "X"}, _req()) is None


# ── Salary is never invented ─────────────────────────────────────────────────

def test_salary_is_absent_unless_the_owner_stated_one():
    xml = _svc([_req()]).feed(COMPANY, "xml")
    assert "<salary>" not in xml


def test_a_stated_comp_band_is_carried_through_verbatim():
    req = _req(role_spec={**_req()["role_spec"],
                          "owner_terms": {"comp_band": "18-24 LPA"}})
    post = _svc().build_post(COMPANY, req)
    assert post.salary == "18-24 LPA"
    assert "18-24 LPA" in _svc([req]).feed(COMPANY, "xml")


def test_a_budget_is_not_treated_as_a_salary():
    """`budget_inr` is an internal number. It is not what the candidate is offered."""
    assert _svc().build_post(COMPANY, _req()).salary is None


# ── Feed mechanics ───────────────────────────────────────────────────────────

def test_a_description_containing_markup_cannot_break_the_document():
    req = _req(public_description="Use <b>React</b> & ship. Escape ]]> this.")
    xml = _svc([req]).feed(COMPANY, "xml")
    # The CDATA terminator is split rather than left to close the section early.
    assert "]]]]><![CDATA[>" in xml
    assert xml.count("<job>") == 1
    assert xml.strip().endswith("</source>")


def test_each_post_carries_a_stable_reference_so_a_recrawl_updates():
    post = _svc().build_post(COMPANY, _req())
    assert post.reference == "zavorik-backend-engineer"


def test_remote_is_read_off_the_role_not_guessed():
    assert _svc().build_post(COMPANY, _req()).remote is True
    onsite = _req(location="Chandigarh")
    assert _svc().build_post(COMPANY, onsite).remote is False


def test_the_json_feed_distinguishes_no_salary_from_no_salary_field():
    data = build_json([_svc().build_post(COMPANY, _req())],
                      company_name="Zavorik", company_slug="zavorik")
    assert data["jobs"][0]["salary"] is None
    assert data["job_count"] == 1


def test_an_empty_feed_is_still_a_valid_document():
    """A workspace with nothing published must serve a parseable feed, not a 500 - a
    board that gets malformed XML can drop the source entirely."""
    xml = build_xml([], company_name="Zavorik", company_slug="zavorik")
    assert xml.startswith("<?xml")
    assert "<source>" in xml and "</source>" in xml
    assert "<job>" not in xml


# ── The adapter seam ─────────────────────────────────────────────────────────

def test_publishing_to_a_feed_reports_listed_and_never_live():
    """The distinction the whole state vocabulary exists for."""
    post = _svc().build_post(COMPANY, _req())
    result = JobFeedAdapter().publish("co1", post)
    assert result.state == "listed"
    assert result.state != "live"
    assert result.ok is True
    assert "own schedule" in result.detail


def test_withdrawing_says_boards_may_still_show_it_for_a_while():
    post = _svc().build_post(COMPANY, _req())
    result = JobFeedAdapter().withdraw("co1", post)
    assert result.state == "withdrawn"
    assert "next crawl" in result.detail


def test_the_feed_channel_needs_no_configuration():
    assert JobFeedAdapter().is_configured("co1") is True
    assert JobFeedAdapter().delivery == "pull"


def test_a_failing_channel_is_recorded_rather_than_raised(monkeypatch):
    """A board having a bad afternoon must not stop a role going live on the careers
    page, which is the part the company actually owns."""
    class Broken(JobFeedAdapter):
        key = "broken"

        def publish(self, company_id, post):
            raise RuntimeError("their API is down")

    monkeypatch.setattr("app.services.distribution.service.enabled_for",
                        lambda cid: [Broken()])
    out = _svc().distribute(COMPANY, _req())
    assert out[0]["state"] == "failed"
    assert "their API is down" in out[0]["detail"]


def test_an_unconfigured_channel_is_skipped_not_attempted():
    """A push channel with no credentials must answer up front, so a role does not look
    distributed when it went nowhere."""
    class Unconfigured(JobFeedAdapter):
        key = "linkedin"

        def is_configured(self, company_id):
            return False

    from app.services.distribution import registry

    assert Unconfigured() not in registry.enabled_for("co1")


def test_the_registry_exposes_the_feed_and_can_look_it_up_by_key():
    assert get_adapter("feed") is not None
    assert "feed" in [a.key for a in all_adapters()]
    assert get_adapter("linkedin") is None      # not built yet, and does not pretend to be


def test_channels_hand_back_the_urls_to_give_a_board():
    out = _svc().channels("co1", "zavorik")
    assert out["feed_urls"]["xml"].endswith("/hiring/public/zavorik/feed.xml")
    assert out["feed_urls"]["json"].endswith("/hiring/public/zavorik/feed.json")
    assert any(c["key"] == "feed" for c in out["channels"])


def test_a_result_knows_whether_it_counts_as_success():
    assert DistributionResult(channel="feed", state="listed").ok is True
    assert DistributionResult(channel="feed", state="failed").ok is False
    assert DistributionResult(channel="feed", state="not_configured").ok is False
