"""Post-apply hiring behaviour: resume validation, pipeline landing, receipt mail."""

from app.services.candidate_document_service import (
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
        "app.services.candidate_document_service._STORAGE_ROOT", tmp_path,
    )
    svc = CandidateDocumentService()
    try:
        svc.save("co1", "cand1", "cv.pdf", b"JPEG fake text")
        assert False, "should have refused"
    except Exception as e:
        assert "PDF" in str(e) or "pdf" in str(e).lower()


def test_save_stores_real_pdf_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.candidate_document_service._STORAGE_ROOT", tmp_path,
    )
    svc = CandidateDocumentService()
    stored = svc.save("co1", "cand1", "cv.pdf", b"%PDF-1.7\ncontent")
    assert stored["name"] == "cv.pdf"
    assert (tmp_path / "co1" / "cand1" / "cv.pdf").read_bytes().startswith(b"%PDF")
