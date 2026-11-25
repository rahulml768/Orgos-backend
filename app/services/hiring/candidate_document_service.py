"""
Résumés attached to an application.

A careers page that only takes typed text asks people to retype a document they already
have, so most of them don't apply. This stores the actual file.

Two things make this stricter than task attachments, which it otherwise mirrors. The
upload arrives from the open internet with no account behind it, so the allowlist is
positive - only document types a résumé is actually written in - rather than a blocklist
of the executables we happened to think of. And the file is personal data belonging to
someone who is not a customer, so it is stored outside anything the public routes can
reach and is only ever served back through an authenticated, company-scoped route.

Files are written to Supabase Storage (durable across deploys) and mirrored to local
disk when possible. Local-only storage used to "succeed" on apply and then 404 on
download after a Render restart wiped the disk - the metadata stayed, the bytes did not.
"""

from __future__ import annotations

import io
import re
import unicodedata
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "candidates"
_BUCKET = "candidate-resumes"
_MAX_BYTES = 10 * 1024 * 1024          # 10 MB - a résumé, not a portfolio export
# A positive allowlist: a résumé is a document. Anything else - archives, images with
# payloads, HTML that would run when opened - has no business arriving this way.
_ALLOWED_SUFFIXES = frozenset({".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md"})

# Cheap checks so a renamed .exe / JPEG is refused. We do NOT judge whether the
# PDF is a "résumé" vs any other document - a real PDF is enough to store.
_PDF_HEAD_SCAN = 2048
_OBVIOUS_FAKES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "JPEG image"),
    (b"\x89PNG", "PNG image"),
    (b"GIF8", "GIF image"),
    (b"MZ", "Windows executable"),
    (b"<!DOCTYPE", "HTML"),
    (b"<html", "HTML"),
)

_MIME = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".rtf": "application/rtf",
    ".txt": "text/plain",
    ".md": "text/markdown",
}


def safe_name(filename: str) -> str:
    """A filename that cannot escape its folder or carry surprises."""
    name = unicodedata.normalize("NFKD", filename or "").encode("ascii", "ignore").decode()
    name = name.replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "resume"
    return name[:120]


def mime_for(filename: str) -> str:
    return _MIME.get(Path(safe_name(filename)).suffix.lower(), "application/octet-stream")


def _looks_like_pdf(data: bytes) -> bool:
    """True for normal PDFs, including ones with a short BOM / junk prefix."""
    head = data[:_PDF_HEAD_SCAN]
    return b"%PDF" in head


def _obvious_fake(data: bytes) -> str | None:
    head = data[:64].lstrip()
    for magic, label in _OBVIOUS_FAKES:
        if head.startswith(magic) or data.startswith(magic):
            return label
    return None


def validate_resume_bytes(filename: str, data: bytes) -> str | None:
    """Return an applicant-facing error, or None if the file is acceptable.

    Any real PDF/DOC is accepted — we do not require the content to 'look like a résumé'.
    """
    name = safe_name(filename)
    suffix = Path(name).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        return (
            f"Attach a PDF, Word, ODT, RTF or text file - "
            f"'{suffix or 'that'}' isn't one we accept."
        )
    if not data:
        return "That file was empty - attach a document, or apply without a file."
    if len(data) > _MAX_BYTES:
        return f"File must be under {_MAX_BYTES // (1024 * 1024)} MB."

    fake = _obvious_fake(data)
    if fake:
        return (
            f"That attachment looks like a {fake}, not a document. "
            "Upload a PDF or Word file, or apply without an attachment."
        )

    if suffix == ".pdf":
        # Many real PDFs (phone export, some writers) don't put %PDF on byte 0.
        if not _looks_like_pdf(data):
            return (
                "That .pdf file doesn't look like a PDF. "
                "Re-export as PDF, or apply without an attachment."
            )
        return None

    if suffix in (".docx", ".odt"):
        if not data.startswith(b"PK\x03\x04"):
            return (
                f"That .{suffix.lstrip('.')} file looks corrupted or renamed. "
                "Re-export it, or apply without an attachment."
            )
        return None

    if suffix == ".doc":
        # Old Word OLE — or sometimes just text saved as .doc; allow either.
        if data.startswith(b"\xd0\xcf\x11\xe0") or data[:1].isascii():
            return None
        return (
            "That .doc file looks corrupted. Re-export as PDF/DOCX, "
            "or apply without an attachment."
        )

    # .rtf / .txt / .md — any bytes fine once size/type passed
    return None


def extract_resume_text(filename: str, data: bytes, *, limit: int = 20000,
                        max_pages: int | None = 40) -> str:
    """Best-effort plain text from a résumé, for auto-screening.

    Screening used to score only the profile JSON (email + that a file was attached),
    never the PDF itself - so every applicant with a résumé and no typed cover note
    looked empty and scored ~2. Extraction failure returns '' rather than inventing
    content; the tick then skips rather than inventing a verdict.
    """
    suffix = Path(safe_name(filename)).suffix.lower()
    text = ""
    try:
        if suffix == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    return ""
            parts: list[str] = []
            chars = 0
            # 40 pages is plenty for a résumé; company documents pass max_pages=None and are
            # bounded by `limit` instead - a 120-page handbook is read to the end.
            pages = reader.pages if max_pages is None else reader.pages[:max_pages]
            for i, page in enumerate(pages):
                try:
                    t = (page.extract_text() or "").strip()
                except Exception:
                    t = ""
                if t:
                    parts.append(t)
                    chars += len(t)
                if chars >= limit:
                    break
            text = "\n\n".join(parts)
        elif suffix in (".txt", ".md", ".rtf"):
            text = data.decode("utf-8", errors="replace")
        elif suffix == ".docx":
            # Minimal docx: word/document.xml inside the zip. Avoid a hard dependency
            # on python-docx when the file is only stored for download.
            import zipfile
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
            text = re.sub(r"</w:p>", "\n", xml)
            text = re.sub(r"<[^>]+>", "", text)
        # .doc / .odt: leave empty - download still works; screen uses cover note / links
    except Exception as e:
        log.warning(f"resume text extract failed ({filename}): {e}")
        return ""
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


class ResumeTooLarge(ValueError):
    pass


class ResumeTypeRefused(ValueError):
    pass


def _object_key(company_id: str, candidate_id: str, name: str) -> str:
    return f"{company_id}/{candidate_id}/{safe_name(name)}"


def _ensure_bucket() -> None:
    from app.db.client import supabase
    try:
        names = {getattr(b, "name", None) or (b.get("name") if isinstance(b, dict) else None)
                 for b in (supabase.storage.list_buckets() or [])}
        if _BUCKET in names:
            return
        supabase.storage.create_bucket(
            _BUCKET, options={"public": False, "file_size_limit": _MAX_BYTES})
    except Exception as e:
        # Race: another worker created it; upload will still work if it exists.
        log.warning(f"candidate-resumes bucket ensure: {e}")


class CandidateDocumentService:
    """Stores one résumé per candidate, under that candidate's own folder."""

    def save(self, company_id: str, candidate_id: str, filename: str, data: bytes) -> dict:
        """Returns {name, size_bytes, relative_path, key, backend}. Raises on refuse."""
        err = validate_resume_bytes(filename, data)
        if err:
            name = safe_name(filename)
            suffix = Path(name).suffix.lower()
            if suffix not in _ALLOWED_SUFFIXES:
                raise ResumeTypeRefused(err)
            if len(data) > _MAX_BYTES:
                raise ResumeTooLarge(err)
            raise ResumeTypeRefused(err)

        name = safe_name(filename)
        folder = _STORAGE_ROOT / str(company_id) / str(candidate_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        # A re-upload from the same person replaces their previous file rather than
        # accumulating copies - unlike a task, a candidate has exactly one résumé here.
        path.write_bytes(data)

        key = _object_key(company_id, candidate_id, name)
        remote_ok = False
        try:
            from app.db.client import supabase
            _ensure_bucket()
            # Remove first so upsert works across supabase-py versions.
            try:
                supabase.storage.from_(_BUCKET).remove([key])
            except Exception:
                pass
            supabase.storage.from_(_BUCKET).upload(
                key, data,
                {"content-type": mime_for(name), "upsert": "true"},
            )
            remote_ok = True
        except Exception as e:
            # Local mirror kept so a single-box deploy can still serve; production
            # without Storage will keep losing files on restart - log loudly.
            log.error(f"résumé NOT persisted to Supabase Storage ({key}): {e}")

        log.info(
            f"Candidate {candidate_id}: résumé stored ({len(data)} bytes, "
            f"{'supabase+local' if remote_ok else 'local-only'})"
        )
        return {
            "name": path.name,
            "size_bytes": len(data),
            "relative_path": f"storage/candidates/{company_id}/{candidate_id}/{path.name}",
            "key": key,
            "backend": "supabase" if remote_ok else "local",
        }

    @staticmethod
    def delete(company_id: str, candidate_id: str, stored: dict) -> bool:
        """Remove a stored résumé from durable Storage AND the local mirror.

        Used as the compensating action when the row that was supposed to point at these
        bytes could not be written. A file nobody can reach from a candidate is worse than
        no file: the retention sweep walks candidates, so an orphan is never found and
        never deleted - it just sits there being personal data forever.

        Both backends, or it reports False: a deletion that only cleared one of the two
        is worse than none, because it is believed.
        """
        name = safe_name((stored or {}).get("name") or "")
        if not name:
            return False
        key = (stored or {}).get("key") or _object_key(company_id, candidate_id, name)
        removed = False
        try:
            from app.db.client import supabase

            supabase.storage.from_(_BUCKET).remove([key])
            removed = True
        except Exception as e:
            log.warning(f"résumé not removed from Storage ({key}): {e}")
        try:
            path = CandidateDocumentService.resolve_path(company_id, candidate_id, name)
            if path:
                path.unlink()
                removed = True
        except Exception as e:
            log.warning(f"résumé not removed from disk ({candidate_id}): {e}")
        return removed

    @staticmethod
    def read_bytes(company_id: str, candidate_id: str, stored: dict) -> bytes | None:
        """Bytes for download, preferring durable Storage then local disk."""
        name = safe_name((stored or {}).get("name") or "")
        if not name:
            return None
        key = (stored or {}).get("key") or _object_key(company_id, candidate_id, name)
        try:
            from app.db.client import supabase
            data = supabase.storage.from_(_BUCKET).download(key)
            if data:
                return bytes(data)
        except Exception as e:
            log.warning(f"résumé Storage download missed ({key}): {e}")

        path = CandidateDocumentService.resolve_path(company_id, candidate_id, name)
        if path:
            return path.read_bytes()
        return None

    @staticmethod
    def resolve_path(company_id: str, candidate_id: str, name: str) -> Path | None:
        """Path to a stored résumé, or None if it would escape the company's folder."""
        name = safe_name(name)
        if any(bad in str(candidate_id) for bad in ("..", "/", "\\")):
            return None
        root = (_STORAGE_ROOT / str(company_id)).resolve()
        path = (root / str(candidate_id) / name).resolve()
        if not str(path).startswith(str(root)):
            return None
        return path if path.exists() and path.is_file() else None
