"""Where a deliverable file lives on disk, and who is allowed to reach it.

This exists so the answer is in one place. The rule - a file belongs to exactly one
company, and nothing may climb out of that company's folder - was written inside the
download endpoint, which was fine while HTTP was the only way to get a file. It stopped
being fine the moment WhatsApp started sending deliverables too: a second copy of a path
check is a second copy that can drift, and the copy that drifts is the one that hands one
company's report to another.

The company id must come from the caller's own session or resolved workspace, never from
anything the requester supplied.
"""

from __future__ import annotations

from pathlib import Path

#: storage/research lives at the repository root, two levels above `app/`.
STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "research"

MEDIA_TYPES = {
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

DEFAULT_MEDIA_TYPE = "application/octet-stream"


class DeliverableAccessError(Exception):
    """The path was refused. Carries `reason` so HTTP callers can choose a status and
    non-HTTP callers can just log it."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def media_type(filename: str) -> str:
    return MEDIA_TYPES.get(Path(filename).suffix.lower(), DEFAULT_MEDIA_TYPE)


def resolve(company_id: str, report_id: str, filename: str) -> Path:
    """The file, or an error explaining the refusal. Never returns a path outside the
    company's folder.

    Two checks, deliberately both: rejecting separators and `..` stops the obvious
    traversal, and re-checking the RESOLVED path stops the ones that are not obvious -
    a symlink, or an encoding the first check reads differently from the filesystem.
    """
    if not company_id:
        raise DeliverableAccessError("no company")
    if not (report_id and filename):
        raise DeliverableAccessError("invalid path")
    for part in (report_id, filename):
        if "/" in part or "\\" in part or ".." in part:
            raise DeliverableAccessError("invalid path")

    company_root = (STORAGE_ROOT / company_id).resolve()
    path = (company_root / report_id / filename).resolve()
    if not str(path).startswith(str(company_root)):
        raise DeliverableAccessError("access denied")
    if not (path.exists() and path.is_file()):
        raise DeliverableAccessError("not found")
    return path


def from_url(company_id: str, url: str) -> Path | None:
    """The file behind an artifact's `url`, or None if that url is not one of ours.

    Artifacts carry `/api/v1/deliverables/{report_id}/{name}`. External deliverables
    (a Google Slides link) carry an absolute URL and have no file to read - those are
    not an error, they are simply not a file, and the caller sends the link instead.
    """
    if not url or not url.startswith("/api/v1/deliverables/"):
        return None
    parts = url.split("/api/v1/deliverables/", 1)[1].split("/")
    if len(parts) != 2:
        return None
    try:
        return resolve(company_id, parts[0], parts[1])
    except DeliverableAccessError:
        return None
