"""The talent pool: one record per person, across every role they apply to.

Before this, three applications from the same person were three strangers. The tests that
matter are therefore about identity - that a returning applicant is recognised, that
recognising them never destroys what was already known, and that recognition stops at the
company boundary.
"""

import types

import pytest

from app.services.hiring import careers as careers_module
from app.services.hiring.hiring_service import HiringService


def _svc(*, reqs=None, listings=None, candidates=None):
    """A HiringService with its repositories stubbed - no DB, no network."""
    reqs = list(reqs or [])
    listings = list(listings or [])
    candidates = list(candidates or [])
    created_listings = []
    patched_listings = []

    def find_by_email(company_id, email):
        email = (email or "").strip().lower()
        return next((l for l in listings
                     if l.get("company_id") == company_id
                     and (l.get("contact_email") or "").lower() == email), None)

    def create_listing(data):
        row = {"id": f"list{len(listings) + 1}", "created_at": "2026-08-01T00:00:00Z", **data}
        listings.append(row)
        created_listings.append(row)
        return row

    def patch_listing(listing_id, data):
        row = next(l for l in listings if l["id"] == listing_id)
        row.update(data)
        patched_listings.append((listing_id, data))
        return row

    def create_candidate(data):
        row = {"id": f"cand{len(candidates) + 1}", "created_at": "2026-08-02T00:00:00Z", **data}
        candidates.append(row)
        return row

    svc = HiringService.__new__(HiringService)
    svc._reqs = types.SimpleNamespace(
        get_by_id=lambda rid: next((r for r in reqs if r.get("id") == rid), None),
        get_by_slug=lambda cid, slug, published_only=True: next(
            (r for r in reqs if r.get("company_id") == cid and r.get("public_slug") == slug), None),
        set_status=lambda rid, status: None,
    )
    def list_all(cid, kind=None, limit=200):
        return [l for l in listings if l.get("company_id") == cid]

    def search(cid, query="", limit=200):
        """Stands in for the SQL the repository now runs.

        Filtering moved into the database so the pool stays searchable past the first
        page of rows - see ListingRepository.search. This fake mirrors that predicate
        exactly (company scope, then a substring over the same five fields) so these
        tests keep asserting the search CONTRACT rather than an implementation that no
        longer exists in the service.
        """
        rows = list_all(cid, limit=limit)
        term = (query or "").strip().lower()
        if not term:
            return rows
        out = []
        for l in rows:
            profile = l.get("profile") or {}
            haystack = " ".join(str(v) for v in [
                l.get("title"), l.get("contact_email"), l.get("source"),
                profile.get("resume_text"), profile.get("location"),
            ] if v).lower()
            if term in haystack:
                out.append(l)
        return out

    svc._listings = types.SimpleNamespace(
        find_by_email=find_by_email,
        create_listing=create_listing,
        patch=patch_listing,
        get_by_id=lambda lid: next((l for l in listings if l["id"] == lid), None),
        list_all=list_all,
        search=search,
    )
    def get_candidate(cid):
        return next((c for c in candidates if c.get("id") == cid), None)

    def patch_candidate(cid, data):
        row = get_candidate(cid)
        if row is None:
            return None
        row.update(data)
        return row

    svc._cands = types.SimpleNamespace(
        create_candidate=create_candidate,
        list_for_requisition=lambda rid, stage=None: [c for c in candidates
                                                      if c.get("requisition_id") == rid],
        list_for_listing=lambda lid: [c for c in candidates if c.get("listing_id") == lid],
        list_for_listings=lambda ids: [c for c in candidates if c.get("listing_id") in set(ids)],
        # Applying now runs the intake steps, which re-read the row they just wrote so
        # the parse sees the extracted text. A fake that cannot be read back would make
        # every application look like a torn one.
        get_by_id=get_candidate,
        patch=patch_candidate,
    )
    return svc, types.SimpleNamespace(listings=listings, candidates=candidates,
                                      created_listings=created_listings,
                                      patched_listings=patched_listings)


def _req(**over):
    return {"id": "r1", "company_id": "c1", "title": "Backend Engineer",
            "public_slug": "backend-engineer", "published_at": "2026-08-01T00:00:00Z",
            "status": "open", "hire_type": "human", "role_spec": {}, **over}


@pytest.fixture(autouse=True)
def no_department_lookup(monkeypatch):
    monkeypatch.setattr(careers_module, "dept_names", lambda ids: {})


# ── Recognising the same person ──────────────────────────────────────────────

def test_a_returning_applicant_reuses_their_pool_record():
    svc, db = _svc(reqs=[_req(), _req(id="r2", public_slug="data-engineer", title="Data Engineer")])

    svc.apply_to_job("c1", "backend-engineer", {"name": "Alex Doe", "email": "alex@example.com"})
    svc.apply_to_job("c1", "data-engineer", {"name": "Alex Doe", "email": "ALEX@Example.com "})

    # Two applications, one person.
    assert len(db.created_listings) == 1
    assert len(db.candidates) == 2
    assert {c["listing_id"] for c in db.candidates} == {db.created_listings[0]["id"]}


def test_a_first_time_applicant_creates_a_pool_record_with_their_email():
    svc, db = _svc(reqs=[_req()])
    svc.apply_to_job("c1", "backend-engineer", {"name": "Alex Doe", "email": "Alex@Example.com"})

    listing = db.created_listings[0]
    assert listing["contact_email"] == "alex@example.com"
    assert listing["title"] == "Alex Doe"
    assert listing["kind"] == "human" and listing["source"] == "careers"


def test_a_newer_application_merges_over_the_old_one_without_erasing_it():
    """The résumé they sent last year is still the only copy we have."""
    svc, db = _svc(
        reqs=[_req()],
        listings=[{"id": "list1", "company_id": "c1", "contact_email": "alex@example.com",
                   "title": "Alex Doe", "kind": "human",
                   "profile": {"email": "alex@example.com", "phone": "+91 111",
                               "resume_file": {"name": "old_cv.pdf"}}}],
    )
    svc.apply_to_job("c1", "backend-engineer",
                     {"name": "Alex Doe", "email": "alex@example.com", "location": "Bengaluru"})

    merged = db.listings[0]["profile"]
    assert merged["location"] == "Bengaluru"          # the new detail
    assert merged["phone"] == "+91 111"               # kept, though this application omitted it
    assert merged["resume_file"] == {"name": "old_cv.pdf"}


def test_recognition_stops_at_the_company_boundary():
    svc, db = _svc(
        reqs=[_req()],
        listings=[{"id": "list1", "company_id": "c2", "contact_email": "alex@example.com",
                   "title": "Alex Doe", "kind": "human", "profile": {}}],
    )
    svc.apply_to_job("c1", "backend-engineer", {"name": "Alex Doe", "email": "alex@example.com"})

    # Another company's pool record is not ours to match against.
    assert len(db.created_listings) == 1
    assert db.created_listings[0]["company_id"] == "c1"


# ── The history a recruiter actually reads ───────────────────────────────────

def test_history_shows_every_role_and_how_far_they_got():
    svc, _ = _svc(
        reqs=[_req(), _req(id="r2", title="Data Engineer")],
        listings=[{"id": "list1", "company_id": "c1", "contact_email": "alex@example.com",
                   "title": "Alex Doe", "created_at": "2026-01-01T00:00:00Z",
                   "profile": {"phone": "+91 111", "resume_file": {"name": "cv.pdf"}}}],
        candidates=[
            {"id": "cand1", "listing_id": "list1", "requisition_id": "r1", "stage": "rejected",
             "screen_score": 4, "reject_reason": "not enough depth on APIs"},
            {"id": "cand2", "listing_id": "list1", "requisition_id": "r2", "stage": "interviewed",
             "interview_score": 8},
        ],
    )
    out = svc.talent_history("c1", "list1")

    assert out["name"] == "Alex Doe" and out["total_applications"] == 2
    assert out["has_resume"] is True
    roles = {a["role"]: a for a in out["applications"]}
    assert roles["Backend Engineer"]["reject_reason"] == "not enough depth on APIs"
    assert roles["Data Engineer"]["stage"] == "interviewed"


def test_history_refuses_a_pool_record_from_another_company():
    svc, _ = _svc(listings=[{"id": "list1", "company_id": "c2", "title": "Alex"}])
    assert "error" in svc.talent_history("c1", "list1")


def test_the_board_shows_that_someone_has_applied_before():
    svc, _ = _svc(
        reqs=[_req()],
        listings=[{"id": "list1", "company_id": "c1", "title": "Alex Doe"}],
        candidates=[
            {"id": "cand1", "listing_id": "list1", "requisition_id": "r1", "stage": "sourced",
             "name": "Alex Doe", "kind": "human", "profile": {"email": "alex@example.com"}},
            {"id": "cand2", "listing_id": "list1", "requisition_id": "r-old", "stage": "rejected",
             "name": "Alex Doe", "kind": "human"},
        ],
    )
    card = svc.pipeline("r1")["candidates_by_stage"]["sourced"][0]

    # One OTHER application - the row for this very requisition is not counted.
    assert card["prior_applications"] == 1
    assert card["listing_id"] == "list1"


def test_a_first_time_applicant_shows_no_prior_history():
    svc, _ = _svc(
        reqs=[_req()],
        listings=[{"id": "list1", "company_id": "c1", "title": "Alex"}],
        candidates=[{"id": "cand1", "listing_id": "list1", "requisition_id": "r1",
                     "stage": "sourced", "name": "Alex", "kind": "human", "profile": {}}],
    )
    assert svc.pipeline("r1")["candidates_by_stage"]["sourced"][0]["prior_applications"] == 0


# ── Searching the pool ───────────────────────────────────────────────────────

def test_search_finds_people_by_email_name_or_what_is_in_their_profile():
    svc, _ = _svc(
        listings=[
            {"id": "list1", "company_id": "c1", "title": "Alex Doe", "kind": "human",
             "contact_email": "alex@example.com", "status": "open",
             "profile": {"location": "Bengaluru", "resume_text": "eight years of Django"}},
            {"id": "list2", "company_id": "c1", "title": "Sam Roe", "kind": "human",
             "contact_email": "sam@example.com", "status": "open",
             "profile": {"location": "Berlin", "resume_text": "React and design systems"}},
        ],
    )
    assert [p["name"] for p in svc.search_talent("c1", "django")] == ["Alex Doe"]
    assert [p["name"] for p in svc.search_talent("c1", "sam@example.com")] == ["Sam Roe"]
    assert [p["name"] for p in svc.search_talent("c1", "berlin")] == ["Sam Roe"]
    assert len(svc.search_talent("c1", "")) == 2


def test_search_does_not_reach_into_another_companys_pool():
    svc, _ = _svc(listings=[{"id": "list1", "company_id": "c2", "title": "Alex Doe",
                             "kind": "human", "profile": {}}])
    assert svc.search_talent("c1", "alex") == []


def test_search_includes_people_who_are_no_longer_open():
    """A pool whose whole point is history cannot hide the people who were hired or
    passed over - those are exactly the ones worth remembering."""
    svc, _ = _svc(
        listings=[{"id": "list1", "company_id": "c1", "title": "Alex Doe", "kind": "human",
                   "contact_email": "alex@example.com", "status": "hired", "profile": {}}],
        candidates=[{"id": "cand1", "listing_id": "list1", "requisition_id": "r1",
                     "stage": "onboarded"}],
    )
    found = svc.search_talent("c1", "alex")
    assert len(found) == 1
    assert found[0]["status"] == "hired" and found[0]["last_stage"] == "onboarded"
