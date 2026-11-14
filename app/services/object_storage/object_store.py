"""Files in S3, reached only through short-lived presigned URLs.

The browser sends a file straight to S3 with a presigned POST and reads one back with a presigned GET,
so file bytes never pass through this server and the bucket stays private. Everything about WHERE a file
lives is decided here, in one place: `key_for` is the only function that builds a key.

Keys:  <prefix>companies/<company_id>/<area>/<owner_id>/<file_id>/<filename>

  company_id  every key starts with the company, so one company's files can be listed, exported or
              deleted as a unit, and a bucket policy can be written per prefix.
  area        what the file is for (documents, assets, tasks, candidates, brand, deliverables).
  owner_id    what it belongs to inside that area (a task, a candidate, a document set).
  file_id     unique per upload, so re-uploading a name never overwrites the first file.

Configuration (server `.env`; credentials come from the standard AWS chain - environment keys or an
instance role, never written in code):

  S3_BUCKET             the bucket. Unset = file storage is off and the files API says so.
  S3_REGION             defaults to AWS_REGION, then us-east-1.
  S3_PREFIX             optional key prefix, e.g. "prod/".
  S3_ENDPOINT_URL       optional, for S3-compatible stores (MinIO, LocalStack).
  S3_MAX_UPLOAD_MB      largest accepted file, default 25.
  S3_UPLOAD_URL_SECONDS how long an upload URL works, default 900.
  S3_DOWNLOAD_URL_SECONDS how long a download URL works, default 300.
"""
from __future__ import annotations

import os
import re
import uuid
from functools import lru_cache

from app.core.logger import get_logger

log = get_logger(__name__)

#: What a file can be for. A new area is added here on purpose, not by whatever a client sends.
AREAS = ("documents", "assets", "tasks", "candidates", "brand", "deliverables")

#: Types that run in a browser or on a machine. Not stored: a presigned URL serves them from the
#: bucket's own origin, which is where a script in an uploaded page would run.
_BLOCKED_SUFFIXES = {
    ".exe", ".bat", ".cmd", ".com", ".msi", ".sh", ".ps1", ".js", ".mjs", ".html", ".htm",
    ".svg", ".jar", ".dll", ".scr", ".vbs",
}
#: Served inline (shown in the browser); everything else is offered as a download.
_INLINE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif", "application/pdf"}


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def bucket() -> str:
    return (os.getenv("S3_BUCKET") or "").strip()


def enabled() -> bool:
    return bool(bucket())


def max_upload_bytes() -> int:
    return _int_env("S3_MAX_UPLOAD_MB", 25) * 1024 * 1024


def upload_url_seconds() -> int:
    return _int_env("S3_UPLOAD_URL_SECONDS", 900)


def download_url_seconds() -> int:
    return _int_env("S3_DOWNLOAD_URL_SECONDS", 300)


class FileRefused(ValueError):
    """A file or request this store will not take, with the reason for the person who sent it."""


def safe_filename(name: str) -> str:
    """A name that is safe in a key and in a Content-Disposition header: no folders, no odd characters."""
    base = re.split(r"[\\/]", str(name or ""))[-1].strip()
    base = re.sub(r"[^A-Za-z0-9._ \-()]", "_", base)
    base = re.sub(r"\s+", " ", base).strip(" .")
    return base[:120] or "file"


def check_upload(filename: str, content_type: str, size_bytes: int) -> str:
    """Validate a file before any URL is issued; returns the safe filename."""
    name = safe_filename(filename)
    suffix = os.path.splitext(name)[1].lower()
    if suffix in _BLOCKED_SUFFIXES:
        raise FileRefused(f"{suffix} files can't be uploaded.")
    if size_bytes <= 0:
        raise FileRefused("That file is empty.")
    if size_bytes > max_upload_bytes():
        raise FileRefused(f"That file is larger than {max_upload_bytes() // (1024 * 1024)} MB.")
    if not re.fullmatch(r"[A-Za-z0-9.+\-]+/[A-Za-z0-9.+\-]+", (content_type or "").strip()):
        raise FileRefused("The file type is missing or not valid.")
    return name


def key_for(company_id: str, area: str, owner_id: str, file_id: str, filename: str) -> str:
    """The one place a key is built."""
    if area not in AREAS:
        raise FileRefused(f"Unknown file area '{area}'.")
    for label, part in (("company", company_id), ("owner", owner_id), ("file", file_id)):
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,80}", str(part or "")):
            raise FileRefused(f"Invalid {label} id.")
    prefix = (os.getenv("S3_PREFIX") or "").strip().lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    return f"{prefix}companies/{company_id}/{area}/{owner_id}/{file_id}/{safe_filename(filename)}"


def new_file_id() -> str:
    return str(uuid.uuid4())


@lru_cache(maxsize=1)
def _client():
    import boto3
    from botocore.config import Config

    region = (os.getenv("S3_REGION") or os.getenv("AWS_REGION") or "us-east-1").strip()
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=(os.getenv("S3_ENDPOINT_URL") or "").strip() or None,
        # Signature v4 and virtual-hosted style: required in newer regions, and what presigned POST needs.
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"},
                      retries={"max_attempts": 3, "mode": "standard"}),
    )


def presign_upload(key: str, content_type: str, max_bytes: int | None = None) -> dict:
    """A presigned POST: the browser sends the file to `url` with `fields`, and S3 itself refuses a body
    over the size limit or of another type than the one declared."""
    limit = max_bytes or max_upload_bytes()
    post = _client().generate_presigned_post(
        Bucket=bucket(), Key=key,
        Fields={"Content-Type": content_type},
        Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, limit]],
        ExpiresIn=upload_url_seconds(),
    )
    return {"url": post["url"], "fields": post["fields"], "expires_in": upload_url_seconds()}


def presign_download(key: str, filename: str, content_type: str = "") -> dict:
    """A short-lived link to read one file. Images and PDFs open in the browser; anything else downloads."""
    disposition = "inline" if content_type in _INLINE_TYPES else "attachment"
    params = {"Bucket": bucket(), "Key": key,
              "ResponseContentDisposition": f'{disposition}; filename="{safe_filename(filename)}"'}
    if content_type:
        params["ResponseContentType"] = content_type
    url = _client().generate_presigned_url("get_object", Params=params, ExpiresIn=download_url_seconds())
    return {"url": url, "expires_in": download_url_seconds()}


def head(key: str) -> dict | None:
    """The stored object's size and type, or None if nothing is there."""
    from botocore.exceptions import ClientError

    try:
        out = _client().head_object(Bucket=bucket(), Key=key)
    except ClientError as e:
        if str((e.response or {}).get("Error", {}).get("Code")) not in ("404", "NoSuchKey", "NotFound"):
            log.warning(f"S3 head failed for {key}: {e}")
        return None
    except Exception as e:                       # noqa: BLE001 - no network, bad credentials: not a file
        log.warning(f"S3 head failed for {key}: {type(e).__name__}")
        return None
    return {"size_bytes": int(out.get("ContentLength") or 0), "content_type": out.get("ContentType") or ""}


def put_bytes(key: str, data: bytes, content_type: str) -> None:
    """For files this server makes itself (a generated image, a report): same bucket, same key rules."""
    _client().put_object(Bucket=bucket(), Key=key, Body=data, ContentType=content_type,
                         ServerSideEncryption="AES256")


def get_bytes(key: str) -> bytes:
    return _client().get_object(Bucket=bucket(), Key=key)["Body"].read()


def delete(key: str) -> bool:
    try:
        _client().delete_object(Bucket=bucket(), Key=key)
        return True
    except Exception as e:                       # noqa: BLE001
        log.warning(f"S3 delete failed for {key}: {type(e).__name__}")
        return False
