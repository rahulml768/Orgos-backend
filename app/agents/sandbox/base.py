"""
Sandbox backend interface - the seam between agents and code execution.

Any execution provider (noop, e2b, docker, …) implements SandboxBackend.
The agent runtime only ever talks to this interface, so swapping the
backend is a one-line config change and touches zero agent code.

A "session" is one agent's working environment for the duration of a task:
files written in one command are visible to the next, and the whole thing
is torn down (and billing stopped) when the task ends.
"""

from __future__ import annotations

from typing import Protocol, TypedDict


class CmdResult(TypedDict):
    stdout: str
    stderr: str
    exit_code: int
    # True when the command actually ran in a real sandbox; False when no
    # execution backend is configured (the agent should then explain the code
    # rather than claim it ran).
    executed: bool


class SandboxBackend(Protocol):
    """Minimal, language-agnostic execution surface shared by all agents."""

    def start(self, session_id: str) -> None:
        """Provision a fresh sandbox for this session (idempotent)."""
        ...

    def run(self, session_id: str, command: str, timeout: int = 30) -> CmdResult:
        """Run a shell command, return real stdout/stderr/exit_code."""
        ...

    def write_file(self, session_id: str, path: str, content: str) -> None:
        """Write a file into the session workspace."""
        ...

    def read_file(self, session_id: str, path: str) -> str:
        """Read a file back from the session workspace."""
        ...

    def stop(self, session_id: str) -> None:
        """Tear down the sandbox and stop any billing (idempotent)."""
        ...
