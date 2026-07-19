"""
Files a person attaches when submitting a task.

A human's work is rarely a paragraph of text: a writer hands over a doc, a designer
a PNG, an analyst a spreadsheet. Before this, tasks carried only a text `output`, so
that work had nowhere to go and the workflow step after it never saw the actual
artefact. Files live beside the task and are listed on it, so the next step and the
reviewer both get the real thing.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from app.core.logger import get_logger
from app.repositories.task_repository import TaskRepository

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "tasks"
_MAX_BYTES = 25 * 1024 * 1024          # 25 MB — a doc or an image, not a video reel
_MAX_PER_TASK = 10
# Anything executable is refused: these files are handed to teammates and rendered in
# a browser, so the risk isn't worth the convenience of allowing them.
_BLOCKED_SUFFIXES = frozenset({
    ".exe", ".bat", ".cmd", ".com", ".msi", ".scr", ".ps1", ".sh", ".jar",
    ".js", ".vbs", ".dll", ".app", ".apk", ".html", ".htm", ".svg",
})


def safe_name(filename: str) -> str:
    """A filename that cannot escape its folder or carry surprises."""
    name = unicodedata.normalize("NFKD", filename or "").encode("ascii", "ignore").decode()
    name = name.replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"
    return name[:120]


class TaskAttachmentService:

    def __init__(self):
        self._tasks = TaskRepository()

    def add(self, company_id: str, task_id: str, filename: str, data: bytes) -> dict:
        task = self._tasks.get_by_id(task_id, company_id)
        if not task:
            raise ValueError("Task not found")

        name = safe_name(filename)
        suffix = Path(name).suffix.lower()
        if suffix in _BLOCKED_SUFFIXES:
            raise ValueError(f"{suffix} files can't be attached")
        if not data:
            raise ValueError("Empty file")
        if len(data) > _MAX_BYTES:
            raise ValueError(f"File is larger than {_MAX_BYTES // (1024 * 1024)} MB")

        existing = self.list(company_id, task_id)
        if len(existing) >= _MAX_PER_TASK:
            raise ValueError(f"A task can hold {_MAX_PER_TASK} attachments")

        folder = _STORAGE_ROOT / company_id / task_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        # Never silently overwrite someone's earlier upload — a second v2.docx is a
        # different file, not a correction, unless they say so by deleting the first.
        stem, i = path.stem, 2
        while path.exists():
            path = folder / f"{stem}-{i}{suffix}"
            i += 1
        path.write_bytes(data)

        record = {"name": path.name, "size_bytes": len(data),
                  "relative_path": f"storage/tasks/{company_id}/{task_id}/{path.name}"}
        output = task.get("output")
        output = dict(output) if isinstance(output, dict) else ({"note": output} if output else {})
        output["attachments"] = [*existing, record]
        self._tasks.update(task_id, company_id, {"output": output})
        log.info(f"Task {task_id}: attached {path.name} ({len(data)} bytes)")
        return record

    def list(self, company_id: str, task_id: str) -> list[dict]:
        task = self._tasks.get_by_id(task_id, company_id)
        output = (task or {}).get("output")
        if not isinstance(output, dict):
            return []
        items = output.get("attachments")
        return [a for a in items if isinstance(a, dict)] if isinstance(items, list) else []

    def remove(self, company_id: str, task_id: str, name: str) -> bool:
        name = safe_name(name)
        remaining = [a for a in self.list(company_id, task_id) if a.get("name") != name]
        task = self._tasks.get_by_id(task_id, company_id)
        if not task:
            return False
        output = dict(task.get("output") or {})
        output["attachments"] = remaining
        self._tasks.update(task_id, company_id, {"output": output})
        path = _STORAGE_ROOT / company_id / task_id / name
        try:
            if path.exists():
                path.unlink()
        except OSError as e:
            log.warning(f"could not delete {path}: {e}")
        return True

    @staticmethod
    def resolve_path(company_id: str, task_id: str, name: str) -> Path | None:
        """Path to a stored file, or None if it would escape the company's folder."""
        name = safe_name(name)
        if ".." in task_id or "/" in task_id or "\\" in task_id:
            return None
        path = (_STORAGE_ROOT / company_id / task_id / name).resolve()
        root = (_STORAGE_ROOT / company_id).resolve()
        if not str(path).startswith(str(root)):
            return None
        return path if path.exists() and path.is_file() else None
