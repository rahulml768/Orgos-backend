"""Files in S3: how keys are built, what is refused before a URL is issued, what a presigned URL
carries - signed locally, nothing here reaches AWS."""
import base64
import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.services.object_storage import object_store as store

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture(autouse=True)
def s3(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "agentra-test")
    monkeypatch.setenv("S3_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIATESTONLY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret-for-signing-only")
    monkeypatch.delenv("S3_PREFIX", raising=False)
    store._client.cache_clear()
    yield
    store._client.cache_clear()


def test_it_is_off_until_a_bucket_is_named(monkeypatch):
    assert store.enabled()
    monkeypatch.delenv("S3_BUCKET")
    assert not store.enabled()


def test_the_key_starts_with_the_company_and_names_the_area_owner_and_file(monkeypatch):
    key = store.key_for("co-1", "documents", "task-9", "f-1", "Plan Q4.pdf")
    assert key == "companies/co-1/documents/task-9/f-1/Plan Q4.pdf"
    monkeypatch.setenv("S3_PREFIX", "prod")
    assert store.key_for("co-1", "tasks", "t", "f", "a.txt").startswith("prod/companies/co-1/tasks/")


def test_nothing_that_could_climb_out_of_its_folder_reaches_a_key():
    assert store.safe_filename("../../etc/passwd") == "passwd"
    assert store.safe_filename(r"C:\Users\x\report (1).pdf") == "report (1).pdf"
    assert store.safe_filename("") == "file"
    with pytest.raises(store.FileRefused):
        store.key_for("co/../x", "documents", "o", "f", "a.pdf")
    with pytest.raises(store.FileRefused):
        store.key_for("co", "secrets", "o", "f", "a.pdf")


@pytest.mark.parametrize("name,ctype,size", [
    ("run.exe", "application/octet-stream", 10),
    ("page.html", "text/html", 10),
    ("logo.svg", "image/svg+xml", 10),
    ("empty.pdf", "application/pdf", 0),
    ("big.pdf", "application/pdf", 26 * 1024 * 1024),
    ("a.pdf", "not a type", 10),
])
def test_unsafe_empty_oversize_or_untyped_files_are_refused_before_any_url(name, ctype, size):
    with pytest.raises(store.FileRefused):
        store.check_upload(name, ctype, size)


def test_a_normal_file_is_accepted_and_its_name_cleaned():
    assert store.check_upload("Brand deck.pptx", "application/vnd.ms-powerpoint", 5000) == "Brand deck.pptx"


def test_the_upload_url_is_a_signed_post_with_a_size_ceiling_and_a_fixed_type():
    out = store.presign_upload("companies/co/documents/o/f/a.pdf", "application/pdf")
    assert "agentra-test" in out["url"] and out["fields"]["key"] == "companies/co/documents/o/f/a.pdf"
    assert out["fields"]["Content-Type"] == "application/pdf"
    assert out["fields"]["policy"] and out["fields"]["x-amz-signature"]
    policy = json.loads(base64.b64decode(out["fields"]["policy"]))
    assert ["content-length-range", 1, store.max_upload_bytes()] in policy["conditions"]
    assert out["expires_in"] == 900


def test_the_download_url_is_signed_short_lived_and_images_open_inline_while_other_files_download():
    pdf = store.presign_download("companies/co/documents/o/f/a.pdf", "a.pdf", "application/pdf")
    q = parse_qs(urlparse(pdf["url"]).query)
    assert q["X-Amz-Expires"] == ["300"] and "X-Amz-Signature" in q
    assert q["response-content-disposition"][0].startswith("inline")
    doc = store.presign_download("companies/co/documents/o/f/a.docx", "a.docx", DOCX)
    assert parse_qs(urlparse(doc["url"]).query)["response-content-disposition"][0].startswith("attachment")
