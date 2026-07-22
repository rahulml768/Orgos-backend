"""
NoopBackend - the default when no execution sandbox is configured.

It exists so that run_command / write_file / read_file are always present on
the agent (the architecture is dynamic from day one), but nothing is ever
executed on the host. The agent is told, via the command result, that
execution is unavailable - so it writes and explains the code instead of
pretending it ran.

Swap to a real backend (e2b, docker) by setting SANDBOX_BACKEND - no agent
code changes.
"""

from __future__ import annotations

from app.agents.sandbox.base import CmdResult


_UNAVAILABLE = (
    "Code execution is not available in this environment. "
    "Write the complete, correct code and explain exactly how to run it - "
    "do NOT claim you executed it or invent its output."
)


class NoopBackend:
    """A backend that safely refuses to execute anything."""

    def start(self, session_id: str) -> None:
        return None

    def run(self, session_id: str, command: str, timeout: int = 30) -> CmdResult:
        return {"stdout": "", "stderr": _UNAVAILABLE, "exit_code": 1, "executed": False}

    def write_file(self, session_id: str, path: str, content: str) -> None:
        return None

    def read_file(self, session_id: str, path: str) -> str:
        return ""

    def stop(self, session_id: str) -> None:
        return None
