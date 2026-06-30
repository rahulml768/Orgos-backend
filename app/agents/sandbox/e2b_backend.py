"""
E2B sandbox backend — runs agent commands in isolated cloud microVMs.

One sandbox per agent session (created lazily on first command, killed when the
agent's task ends so billing stops). The sandbox is disposable and has no access
to our server or secrets, so running LLM-generated code is safe.

Enable with:  SANDBOX_BACKEND=e2b  and  E2B_API_KEY=<key>
"""

from __future__ import annotations

import os

from app.agents.sandbox.base import CmdResult
from app.core.logger import get_logger

log = get_logger(__name__)

# Sandbox lifetime (seconds) before e2b auto-kills it — a safety net in case
# stop() is somehow missed. Per-command timeout is separate and smaller.
_SANDBOX_TTL = 600
_MAX_CMD_TIMEOUT = 60


class E2BBackend:
    """SandboxBackend backed by e2b cloud sandboxes."""

    def __init__(self) -> None:
        # Import here so the dependency is only required when this backend is used.
        from e2b import Sandbox  # noqa: F401  (raises ImportError if not installed)
        self._Sandbox = Sandbox
        self._api_key = os.getenv("E2B_API_KEY") or None
        if not self._api_key:
            log.warning("E2B_API_KEY is not set — e2b sandbox calls will fail.")
        self._boxes: dict[str, object] = {}  # session_id -> Sandbox

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def _ensure(self, session_id: str):
        sb = self._boxes.get(session_id)
        if sb is None:
            kwargs = {"timeout": _SANDBOX_TTL}
            if self._api_key:
                kwargs["api_key"] = self._api_key
            sb = self._Sandbox.create(**kwargs)
            self._boxes[session_id] = sb
            log.info(f"e2b sandbox started: session={session_id[:8]}")
        return sb

    def start(self, session_id: str) -> None:
        self._ensure(session_id)

    def stop(self, session_id: str) -> None:
        sb = self._boxes.pop(session_id, None)
        if sb is None:
            return
        try:
            sb.kill()
            log.info(f"e2b sandbox killed: session={session_id[:8]}")
        except Exception as e:
            log.warning(f"e2b sandbox kill failed: {e}")

    # ── operations ────────────────────────────────────────────────────────────

    def run(self, session_id: str, command: str, timeout: int = 30) -> CmdResult:
        sb = self._ensure(session_id)
        try:
            r = sb.commands.run(command, timeout=min(int(timeout), _MAX_CMD_TIMEOUT))
            return {
                "stdout": (getattr(r, "stdout", "") or "")[:6000],
                "stderr": (getattr(r, "stderr", "") or "")[:3000],
                "exit_code": int(getattr(r, "exit_code", 0) or 0),
                "executed": True,
            }
        except Exception as e:
            # A non-zero exit raises CommandExitException carrying the streams —
            # that's normal for an agent debugging code, so surface it, don't crash.
            code = getattr(e, "exit_code", None)
            return {
                "stdout": (getattr(e, "stdout", "") or "")[:6000],
                "stderr": (getattr(e, "stderr", "") or str(e))[:3000],
                "exit_code": code if isinstance(code, int) else 1,
                "executed": True,
            }

    def write_file(self, session_id: str, path: str, content: str) -> None:
        self._ensure(session_id).files.write(path, content)

    def read_file(self, session_id: str, path: str) -> str:
        try:
            return self._ensure(session_id).files.read(path) or ""
        except Exception as e:
            log.warning(f"e2b read_file failed: {e}")
            return ""
