"""Post-apply hiring behaviour: resume validation, pipeline landing, receipt mail."""

from app.services.hiring.candidate_document_service import (
    CandidateDocumentService,
    validate_resume_bytes,
)


def test_valid_pdf_accepted():
    assert validate_resume_bytes("cv.pdf", b"%PDF-1.4 fake but ok") is None


def test_pdf_with_bom_prefix_accepted():
    # Some exporters put a few bytes before %PDF — still a real PDF.
    assert validate_resume_bytes("cv.pdf", b"\xef\xbb\xbf%PDF-1.7\n") is None
    assert validate_resume_bytes("cv.pdf", b"\x00\x00%PDF-1.5") is None


def test_any_real_pdf_ok_even_if_not_a_resume():
    # Invoice / offer letter / random PDF — we do not content-judge "is résumé".
    assert validate_resume_bytes("invoice.pdf", b"%PDF-1.4\nInvoice #99") is None


def test_fake_pdf_refused():
    err = validate_resume_bytes("cv.pdf", b"not a pdf at all")
    assert err and "doesn't look like a PDF" in err


def test_jpeg_renamed_as_pdf_refused():
    err = validate_resume_bytes("cv.pdf", b"\xff\xd8\xff\xe0JFIF")
    assert err and "JPEG" in err


def test_wrong_extension_refused():
    err = validate_resume_bytes("malware.exe", b"MZ")
    assert err and "isn't one we accept" in err


def test_empty_resume_refused():
    err = validate_resume_bytes("cv.pdf", b"")
    assert err and "empty" in err.lower()


def test_save_refuses_fake_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.hiring.candidate_document_service._STORAGE_ROOT", tmp_path,
    )
    monkeypatch.setattr(
        "app.services.hiring.candidate_document_service._ensure_bucket",
        lambda: (_ for _ in ()).throw(RuntimeError("no remote")),
    )
    svc = CandidateDocumentService()
    try:
        svc.save("co1", "cand1", "cv.pdf", b"JPEG fake text")
        assert False, "should have refused"
    except Exception as e:
        assert "PDF" in str(e) or "pdf" in str(e).lower() or "JPEG" in str(e)


def test_save_stores_real_pdf_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.hiring.candidate_document_service._STORAGE_ROOT", tmp_path,
    )

    class _FakeBucket:
        def remove(self, _keys): return None
        def upload(self, *_a, **_k): raise RuntimeError("no remote in tests")

    class _FakeStorage:
        def from_(self, _name): return _FakeBucket()

    monkeypatch.setattr(
        "app.db.client.supabase",
        type("S", (), {"storage": _FakeStorage()})(),
    )
    svc = CandidateDocumentService()
    stored = svc.save("co1", "cand1", "cv.pdf", b"%PDF-1.7\ncontent")
    assert stored["name"] == "cv.pdf"
    assert (tmp_path / "co1" / "cand1" / "cv.pdf").read_bytes().startswith(b"%PDF")


def test_extract_reads_plain_text():
    from app.services.hiring.candidate_document_service import extract_resume_text
    assert extract_resume_text("note.txt", b"Five years of SEO and Google Analytics.") \
        .startswith("Five years")


def test_evidence_ignores_file_metadata_alone():
    from app.services.hiring.hiring_tick_service import HiringTick
    empty = HiringTick._evidence({
        "profile": {
            "email": "a@b.com",
            "location": "Mohali, India",
            "phone": "+91 99999 11111",
            "resume_file": {"name": "cv.pdf", "size_bytes": 999999},
        },
    })
    assert empty == ""
    rich = HiringTick._evidence({
        "profile": {
            "email": "a@b.com",
            "resume_text": "Led SEO for a D2C brand; Search Console, Ahrefs, content briefs.",
        },
    })
    assert "RESUME TEXT" in rich and "Ahrefs" in rich
