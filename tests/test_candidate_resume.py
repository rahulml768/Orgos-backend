"""Résumés attached to a public application.

The file arrives from the open internet with no account behind it and belongs to someone
who is not a customer, so the questions worth testing are: what is accepted, where does
it land, and can a crafted name or id reach anything outside that candidate's folder.
"""

import types

import pytest

from app.services.hiring import candidate_document_service as cds
from app.services.hiring.candidate_document_service import (
    CandidateDocumentService, ResumeTooLarge, ResumeTypeRefused, safe_name,
)
from app.services.hiring import hiring_service as hs
from app.services.hiring.hiring_service import HiringService


@pytest.fixture(autouse=True)
def storage_in_tmp(tmp_path, monkeypatch):
    """Never write into the real storage folder from a test."""
    monkeypatch.setattr(cds, "_STORAGE_ROOT", tmp_path / "candidates")

    class _FakeBucket:
        def remove(self, _keys): return None
        def upload(self, *_a, **_k): raise RuntimeError("no remote in tests")
        def download(self, _key): raise RuntimeError("no remote in tests")

    class _FakeStorage:
        def from_(self, _name): return _FakeBucket()
        def list_buckets(self): return []
        def create_bucket(self, *_a, **_k): return {"name": cds._BUCKET}

    monkeypatch.setattr(
        "app.db.client.supabase",
        type("S", (), {"storage": _FakeStorage()})(),
    )
    return tmp_path / "candidates"


# ── What the store accepts ───────────────────────────────────────────────────

def test_a_resume_lands_under_its_own_candidate_folder(storage_in_tmp):
    rec = CandidateDocumentService().save("co1", "cand1", "Alex CV.pdf", b"%PDF-1.4 ...")

    assert rec["name"] == "Alex_CV.pdf"
    assert rec["size_bytes"] == 12
    assert (storage_in_tmp / "co1" / "cand1" / "Alex_CV.pdf").read_bytes() == b"%PDF-1.4 ..."
    assert rec["relative_path"] == "storage/candidates/co1/cand1/Alex_CV.pdf"


@pytest.mark.parametrize("filename,data", [
    ("cv.pdf", b"%PDF-1.4 ok"),
    ("cv.docx", b"PK\x03\x04" + b"x" * 20),
    ("cv.odt", b"PK\x03\x04" + b"x" * 20),
    ("cv.rtf", b"{\\rtf1}"),
    ("cv.txt", b"plain text resume"),
    ("cv.md", b"# Resume"),
])
def test_document_types_are_accepted(filename, data):
    assert CandidateDocumentService().save("co1", "c1", filename, data)["name"] == filename


@pytest.mark.parametrize("filename", [
    "cv.exe", "cv.html", "cv.svg", "cv.zip", "cv.js", "payload.sh", "noextension",
])
def test_everything_that_is_not_a_document_is_refused(filename):
    with pytest.raises(ResumeTypeRefused):
        CandidateDocumentService().save("co1", "c1", filename, b"data")


def test_an_oversized_resume_is_refused():
    with pytest.raises(ResumeTooLarge):
        CandidateDocumentService().save("co1", "c1", "cv.pdf", b"x" * (10 * 1024 * 1024 + 1))


def test_an_empty_file_is_refused():
    with pytest.raises(ValueError):
        CandidateDocumentService().save("co1", "c1", "cv.pdf", b"")


def test_re_uploading_replaces_rather_than_piling_up(storage_in_tmp):
    svc = CandidateDocumentService()
    svc.save("co1", "c1", "cv.pdf", b"%PDF-1.4 first")
    svc.save("co1", "c1", "cv.pdf", b"%PDF-1.4 second")

    folder = storage_in_tmp / "co1" / "c1"
    assert [p.name for p in folder.iterdir()] == ["cv.pdf"]
    assert (folder / "cv.pdf").read_bytes() == b"%PDF-1.4 second"


# ── Nothing escapes the company's folder ─────────────────────────────────────

def test_a_traversing_filename_cannot_climb_out():
    # The directory part is dropped entirely rather than escaped - what is left is a bare
    # filename, and one with no document suffix, so the save refuses it anyway.
    assert safe_name("../../../etc/passwd") == "passwd"
    assert safe_name("..\\..\\windows\\system32\\cfg.ini") == "cfg.ini"
    with pytest.raises(ResumeTypeRefused):
        CandidateDocumentService().save("co1", "c1", "../../../etc/passwd", b"data")


def test_resolve_refuses_a_candidate_id_that_is_really_a_path():
    for bad in ("../other-company", "..", "a/b", "a\\b"):
        assert CandidateDocumentService.resolve_path("co1", bad, "cv.pdf") is None


def test_resolve_finds_a_real_file_and_nothing_else():
    CandidateDocumentService().save("co1", "c1", "cv.pdf", b"%PDF-1.4 data")

    assert CandidateDocumentService.resolve_path("co1", "c1", "cv.pdf") is not None
    # Right file, wrong company - a resolve that ignored this would hand one workspace's
    # applicants to another.
    assert CandidateDocumentService.resolve_path("co2", "c1", "cv.pdf") is None
    assert CandidateDocumentService.resolve_path("co1", "c1", "nothere.pdf") is None


# ── The application carries it ───────────────────────────────────────────────

def _svc(req):
    created = []
    patched = []
    svc = HiringService.__new__(HiringService)
    svc._reqs = types.SimpleNamespace(
        get_by_slug=lambda cid, slug, published_only=True: req if req.get("company_id") == cid else None,
        set_status=lambda rid, status: None,
    )

    # One stored row, so the intake steps that re-read and update the candidate after it
    # is created see what the step before them wrote.
    store: dict = {}

    def create_candidate(data):
        created.append(data)
        store["cand1"] = {"id": "cand1", **data}
        return dict(store["cand1"])

    def patch_candidate(cid, data):
        patched.append((cid, data))
        store[cid] = {**store.get(cid, {"id": cid}), **data}
        return dict(store[cid])

    svc._cands = types.SimpleNamespace(
        list_for_requisition=lambda rid, stage=None: [],
        create_candidate=create_candidate,
        get_by_id=lambda cid: dict(store[cid]) if cid in store else None,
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


REQ = {"id": "r1", "company_id": "c1", "title": "Backend Engineer",
       "public_slug": "backend-engineer", "published_at": "2026-08-01T00:00:00Z",
       "status": "open", "hire_type": "human", "role_spec": {}}


def test_an_application_stores_the_resume_against_the_candidate(storage_in_tmp):
    svc, _, patched = _svc(REQ)
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "Alex", "email": "a@b.com"},
                           resume=("Alex CV.pdf", b"%PDF-1.4"))

    assert out["applied"] is True
    stored = patched[0][1]["profile"]["resume_file"]
    assert stored["name"] == "Alex_CV.pdf"
    assert (storage_in_tmp / "c1" / "cand1" / "Alex_CV.pdf").exists()


def test_a_refused_resume_does_not_throw_away_the_application(storage_in_tmp):
    """The application is already saved by then - losing the attachment is worth a log
    line, not the candidate."""
    svc, created, patched = _svc(REQ)
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "Alex", "email": "a@b.com"},
                           resume=("payload.exe", b"MZ..."))

    assert out["applied"] is True
    assert len(created) == 1
    assert not (storage_in_tmp / "c1").exists()

    # No résumé is recorded on the profile. The row IS still written to - intake records
    # that the step failed, which is the difference between a candidate who sent nothing
    # and one whose upload was refused. Silence there was the old behaviour and it is
    # what made a torn application indistinguishable from an empty one.
    written = {}
    for _, data in patched:
        written.update(data.get("profile") or {})
    assert "resume_file" not in written
    assert written["intake"]["resume_stored"]["ok"] is False


def test_a_rejected_application_never_leaves_a_file_behind(storage_in_tmp):
    svc, created, _ = _svc(REQ)
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "", "email": "a@b.com"},
                           resume=("cv.pdf", b"%PDF-1.4"))

    assert "name" in out["error"]
    assert created == []
    assert not (storage_in_tmp / "c1").exists()


def test_the_receipt_details_come_back_for_the_email_but_are_not_the_response():
    svc, _, _ = _svc(REQ)
    out = svc.apply_to_job("c1", "backend-engineer", {"name": "Alex Doe", "email": "A@B.com"})

    # The controller uses these to send the acknowledgment; it responds with {"applied": True}.
    assert out["applicant_email"] == "a@b.com"
    assert out["applicant_name"] == "Alex Doe"
    assert out["role_title"] == "Backend Engineer"
    assert out["candidate_id"] == "cand1"
