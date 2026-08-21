"""The public careers page and the apply endpoint behind it.

Hiring is per-company: every workspace publishes its own roles at its own careers page,
so a role and an application must never cross workspaces. Everything here is also
reachable without an account, which makes two more questions the point of these tests:
what can a stranger READ (only roles a human deliberately published, and only the fields
written for them), and what can a stranger WRITE (one capped candidate row, on a role
that is actually still hiring).
"""

import types

import pytest

from app.services.hiring import careers as careers_module
from app.services.hiring.hiring_service import HiringService


def _svc(*, reqs=None, candidates=None):
    """A HiringService with its repositories stubbed - no DB, no network."""
    created: list[dict] = []
    patched: list[tuple] = []
    rows = list(reqs or [])

    def get_by_slug(company_id, slug, published_only=True):
        for r in rows:
            if r.get("company_id") != company_id or r.get("public_slug") != slug:
                continue
            if published_only and not r.get("published_at"):
                continue
            return r
        return None

    def create_candidate(data):
        created.append(data)
        return {"id": f"cand{len(created)}", **data}

    svc = HiringService.__new__(HiringService)
    svc._reqs = types.SimpleNamespace(
        get_by_id=lambda rid: next((r for r in rows if r.get("id") == rid), None),
        get_by_slug=get_by_slug,
        list_published=lambda cid, limit=50: [r for r in rows
                                              if r.get("company_id") == cid and r.get("published_at")],
        set_public=lambda rid, data: patched.append((rid, data)) or {**next(
            r for r in rows if r["id"] == rid), **data},
        set_status=lambda rid, status: None,
    )
    # Applying runs the intake steps after the row exists, and those re-read and update
    # the candidate they just created - so the fake has to be readable, not write-only.
    def get_candidate(cid):
        return next(({"id": f"cand{i + 1}", **row} for i, row in enumerate(created)
                     if f"cand{i + 1}" == cid), None)

    def patch_candidate(cid, data):
        row = get_candidate(cid)
        return {**row, **data} if row else None

    svc._cands = types.SimpleNamespace(
        list_for_requisition=lambda rid, stage=None: list(candidates or []),
        create_candidate=create_candidate,
        get_by_id=get_candidate,
        patch=patch_candidate,
    )
    # The pool is exercised in test_talent_pool; here it just has to exist so an
    # application can pass through it.
    pool: list[dict] = []
    svc._listings = types.SimpleNamespace(
        find_by_email=lambda cid, email: None,
        create_listing=lambda data: pool.append(data) or {"id": f"list{len(pool)}", **data},
        patch=lambda lid, data: None,
    )
    return svc, created, patched


def _req(**over):
    return {"id": "r1", "company_id": "c1", "title": "Backend Engineer",
            "public_slug": "backend-engineer", "published_at": "2026-08-01T00:00:00Z",
            "status": "open", "hire_type": "human", "target_department_id": "d1",
            "public_description": "Own the API.\nSecond line.",
            "role_spec": {"mission": "own the API", "must_haves": ["8y python"],
                          "internal_note": "budget is 30L",
                          # Publishing is gated on the company having said how it hires -
                          # a live role collects applications into a pipeline. These tests
                          # are about what gets published, not about that gate.
                          "hiring_process": {"name": "Ours", "steps": [
                              {"key": "screen", "name": "Screen", "stage": "screened"},
                              {"key": "offer", "name": "Offer", "stage": "offer"}]}},
            "location": "Remote", "employment_type": "Full-time", **over}


@pytest.fixture(autouse=True)
def no_department_lookup(monkeypatch):
    # Patched where the careers module reads it. The team name is the one field on a
    # public job that comes from another table, and these tests are about the shape of
    # what is published, not about a departments join.
    monkeypatch.setattr(careers_module, "dept_names", lambda ids: {"d1": "Engineering"})


# ── What a stranger can read ─────────────────────────────────────────────────

def test_public_listing_only_shows_published_roles():
    svc, _, _ = _svc(reqs=[_req(), _req(id="r2", public_slug="draft-role", published_at=None)])
    jobs = svc.public_jobs("c1")
    assert [j["slug"] for j in jobs] == ["backend-engineer"]


def test_a_filled_role_stops_being_public():
    svc, _, _ = _svc(reqs=[_req(status="filled")])
    assert svc.public_jobs("c1") == []
    assert svc.public_job("c1", "backend-engineer") is None


def test_public_job_never_leaks_the_internal_record():
    svc, _, _ = _svc(reqs=[_req()])
    job = svc.public_job("c1", "backend-engineer")

    assert job["title"] == "Backend Engineer"
    assert job["team"] == "Engineering"
    assert job["description"] == "Own the API.\nSecond line."
    # The screening bar, the internal id and anything else on the row stay inside.
    assert "id" not in job and "role_spec" not in job
    assert "30L" not in str(job) and "must_haves" not in str(job)


# ── What a stranger can write ────────────────────────────────────────────────

def test_application_becomes_a_candidate_in_the_pipeline():
    svc, created, _ = _svc(reqs=[_req()])
    out = svc.apply_to_job("c1", "backend-engineer", {
        "name": "Alex Doe", "email": "Alex@Example.com ", "phone": "+91 99999 11111",
        "links": ["https://github.com/alex"], "cover_note": "I built an API once.",
    })

    assert out["applied"] is True
    row = created[0]
    assert row["requisition_id"] == "r1" and row["kind"] == "human"
    assert row["source"] == "careers" and row["stage"] == "sourced"
    # Email is normalised, because the duplicate check below compares on it.
    assert row["profile"]["email"] == "alex@example.com"


def test_applying_to_an_unpublished_role_is_refused():
    svc, created, _ = _svc(reqs=[_req(published_at=None)])
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "Alex", "email": "a@b.com"})
    assert "not accepting applications" in out["error"]
    assert created == []


def test_applying_to_a_closed_role_is_refused():
    svc, created, _ = _svc(reqs=[_req(status="closed")])
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "Alex", "email": "a@b.com"})
    assert "not accepting applications" in out["error"]
    assert created == []


def test_a_second_application_from_the_same_person_does_not_duplicate_the_card():
    svc, created, _ = _svc(
        reqs=[_req()],
        candidates=[{"id": "c9", "profile": {"email": "alex@example.com"}}],
    )
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "Alex", "email": "ALEX@example.com"})
    # No candidate_id comes back, which is also what stops a second receipt email going out.
    assert out == {"applied": True, "duplicate": True}
    assert created == []


def test_an_application_needs_a_name_and_a_real_email():
    svc, created, _ = _svc(reqs=[_req()])
    assert "name" in svc.apply_to_job("c1", "backend-engineer",
                                      {"name": "  ", "email": "a@b.com"})["error"]
    assert "email" in svc.apply_to_job("c1", "backend-engineer",
                                       {"name": "Alex", "email": "not-an-email"})["error"]
    assert created == []


def test_oversized_fields_are_capped_not_stored_whole():
    svc, created, _ = _svc(reqs=[_req()])
    svc.apply_to_job("c1", "backend-engineer", {
        "name": "A" * 500, "email": "a@b.com",
        "resume_text": "x" * 50000, "cover_note": "y" * 20000,
        "links": [f"https://site{i}.com" for i in range(20)],
    })
    row = created[0]
    assert len(row["name"]) == 120
    assert len(row["profile"]["resume_text"]) == 20000
    assert len(row["profile"]["cover_note"]) == 5000
    assert len(row["profile"]["links"]) == 5


# ── One careers page per company ─────────────────────────────────────────────

def test_two_companies_can_hold_the_same_role_slug():
    """Slugs are only unique inside a workspace - 'backend-engineer' belongs to whoever
    published it, and each company's page must show its own."""
    svc, _, _ = _svc(reqs=[_req(), _req(id="r2", company_id="c2", title="Backend Engineer (Acme)")])

    assert svc.public_job("c1", "backend-engineer")["title"] == "Backend Engineer"
    assert svc.public_job("c2", "backend-engineer")["title"] == "Backend Engineer (Acme)"
    assert [j["title"] for j in svc.public_jobs("c2")] == ["Backend Engineer (Acme)"]


def test_an_application_cannot_land_in_another_companys_pipeline():
    svc, created, _ = _svc(reqs=[_req()])
    out = svc.apply_to_job("c2", "backend-engineer", {"name": "Alex", "email": "a@b.com"})
    assert "not accepting applications" in out["error"]
    assert created == []


def test_company_resolution_accepts_a_slug_or_the_workspace_id(monkeypatch):
    from app.api.v1 import hiring_controller as hc
    acme = {"id": "11111111-1111-1111-1111-111111111111", "public_slug": "acme-inc", "name": "Acme"}
    monkeypatch.setattr(hc._companies, "get_by_public_slug",
                        lambda s: acme if s == "acme-inc" else None)
    monkeypatch.setattr(hc._companies, "find_one",
                        lambda **kw: acme if kw.get("id") == acme["id"] else None)

    assert hc._resolve_company("acme-inc")["id"] == acme["id"]
    assert hc._resolve_company(acme["id"])["id"] == acme["id"]
    assert hc._resolve_company("nobody") is None
    assert hc._resolve_company("") is None


def test_the_public_brand_block_does_not_leak_the_company_row():
    from app.api.v1.hiring_controller import _company_brand
    brand = _company_brand({
        "id": "co1", "public_slug": "acme-inc", "name": "Acme", "website": "https://acme.com",
        "description": "We make things", "industry": "manufacturing",
        "owner_id": "user-1", "knowledge": "our margin is 12%",
    })
    assert brand["name"] == "Acme" and brand["slug"] == "acme-inc"
    assert "owner_id" not in brand and "id" not in brand
    assert "margin" not in str(brand)


# ── Publishing ───────────────────────────────────────────────────────────────

def test_publishing_mints_a_slug_once_and_then_keeps_it():
    svc, _, patched = _svc(reqs=[_req(public_slug=None, published_at=None)])
    out = svc.publish_requisition("c1", "r1", description="Own the API", location="Remote")
    assert out["published"] is True
    assert patched[0][1]["public_slug"] == "backend-engineer"

    svc2, _, patched2 = _svc(reqs=[_req(published_at=None)])
    svc2.publish_requisition("c1", "r1")
    # Already has an address - re-publishing must not move it.
    assert "public_slug" not in patched2[0][1]


def test_a_role_cannot_go_live_before_the_company_says_how_it_hires():
    """Applications arrive the hour a role is published. Whatever process is not agreed
    by then is one designed around the people already standing in it."""
    req = _req(published_at=None)
    req["role_spec"] = {k: v for k, v in req["role_spec"].items() if k != "hiring_process"}
    svc, _, patched = _svc(reqs=[req])
    out = svc.publish_requisition("c1", "r1")
    assert out["code"] == "PROCESS_REQUIRED"
    assert patched == []


def test_an_agent_requisition_cannot_be_put_on_the_careers_page():
    svc, _, patched = _svc(reqs=[_req(hire_type="agent", published_at=None)])
    out = svc.publish_requisition("c1", "r1")
    assert "agent hire" in out["error"]
    assert patched == []


def test_publishing_another_companys_requisition_is_refused():
    svc, _, patched = _svc(reqs=[_req()])
    out = svc.publish_requisition("someone-else", "r1")
    assert out["error"] == "requisition not found"
    assert patched == []


def test_unpublishing_takes_it_down_but_keeps_the_address():
    svc, _, patched = _svc(reqs=[_req()])
    out = svc.unpublish_requisition("c1", "r1")
    assert out["published"] is False
    assert patched[0][1] == {"published_at": None}
