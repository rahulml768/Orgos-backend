"""
Sandbox factory - picks the execution backend from the SANDBOX_BACKEND env var.

    SANDBOX_BACKEND=noop   (default) → NoopBackend, nothing executes
    SANDBOX_BACKEND=e2b              → E2BBackend (added in step 2)
    SANDBOX_BACKEND=docker           → DockerBackend (future)

The factory returns a single process-wide backend instance. Agents call it
through the SandboxBackend interface only, so the rest of the system is
completely decoupled from which provider is in use.
"""

from __future__ import annotations

import os

from app.agents.sandbox.base import SandboxBackend, CmdResult
from app.agents.sandbox.noop import NoopBackend
from app.core.logger import get_logger

log = get_logger(__name__)

__all__ = ["SandboxBackend", "CmdResult", "get_sandbox"]

_instance: SandboxBackend | None = None


def get_sandbox() -> SandboxBackend:
    """Return the process-wide sandbox backend (lazy singleton)."""
    global _instance
    if _instance is not None:
        return _instance

    backend = (os.getenv("SANDBOX_BACKEND") or "noop").strip().lower()

    if backend == "e2b":
        try:
            from app.agents.sandbox.e2b_backend import E2BBackend
            _instance = E2BBackend()
            log.info("Sandbox backend: e2b")
            return _instance
        except Exception as e:
            log.error(f"e2b sandbox unavailable ({e}); falling back to noop")

    if backend not in ("noop", "e2b"):
        log.warning(f"Unknown SANDBOX_BACKEND='{backend}'; using noop")

    _instance = NoopBackend()
    log.info("Sandbox backend: noop (no code execution)")
    return _instance
