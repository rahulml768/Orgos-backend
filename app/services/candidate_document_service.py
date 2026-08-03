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
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "candidates"
_MAX_BYTES = 10 * 1024 * 1024          # 10 MB - a résumé, not a portfolio export
# A positive allowlist: a résumé is a document. Anything else - archives, images with
# payloads, HTML that would run when opened - has no business arriving this way.
_ALLOWED_SUFFIXES = frozenset({".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md"})


def safe_name(filename: str) -> str:
    """A filename that cannot escape its folder or carry surprises."""
    name = unicodedata.normalize("NFKD", filename or "").encode("ascii", "ignore").decode()
    name = name.replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "resume"
    return name[:120]


class ResumeTooLarge(ValueError):
    pass


class ResumeTypeRefused(ValueError):
    pass


class CandidateDocumentService:
    """Stores one résumé per candidate, under that candidate's own folder."""

    def save(self, company_id: str, candidate_id: str, filename: str, data: bytes) -> dict:
        """Returns {name, size_bytes, relative_path}. Raises on refused type or size."""
        name = safe_name(filename)
        suffix = Path(name).suffix.lower()
        if suffix not in _ALLOWED_SUFFIXES:
            raise ResumeTypeRefused(
                "Attach a PDF, Word, ODT, RTF or text file - " f"'{suffix or 'that'}' isn't one we accept")
        if not data:
            raise ValueError("Empty file")
        if len(data) > _MAX_BYTES:
            raise ResumeTooLarge(f"Résumé is larger than {_MAX_BYTES // (1024 * 1024)} MB")

        folder = _STORAGE_ROOT / str(company_id) / str(candidate_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        # A re-upload from the same person replaces their previous file rather than
        # accumulating copies - unlike a task, a candidate has exactly one résumé here.
        path.write_bytes(data)

        log.info(f"Candidate {candidate_id}: résumé stored ({len(data)} bytes)")
        return {"name": path.name, "size_bytes": len(data),
                "relative_path": f"storage/candidates/{company_id}/{candidate_id}/{path.name}"}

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
