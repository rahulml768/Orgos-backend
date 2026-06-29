"""
Developer Agent — writes, runs, and debugs code.

Has access to an execute_code sandbox (Python subprocess, 15s timeout)
so it can actually verify its output instead of just guessing.
"""

from __future__ import annotations

import os
import sys
import subprocess
import tempfile

from app.agents.base import EmployeeAgent, tool
from app.core.logger import get_logger

log = get_logger(__name__)

# Libraries that are always available in the sandbox
_AVAILABLE_STDLIB = (
    "os", "sys", "json", "math", "re", "datetime", "collections",
    "itertools", "functools", "pathlib", "io", "csv", "random",
    "hashlib", "base64", "urllib", "http", "string", "time",
    "statistics", "decimal", "fractions", "enum", "dataclasses",
    "typing", "copy", "pprint",
)

_BANNED_IMPORTS = (
    "subprocess", "socket", "shutil", "ctypes", "multiprocessing",
    "threading", "signal", "pty", "fcntl", "resource",
)


def _is_safe(code: str) -> tuple[bool, str]:
    """Very light safety check — blocks obvious shell/network abuse."""
    lower = code.lower()
    for banned in _BANNED_IMPORTS:
        if f"import {banned}" in lower or f"from {banned}" in lower:
            return False, f"import '{banned}' is not allowed in the sandbox"
    dangerous = ("__import__", "eval(", "exec(", "compile(", "open(", "os.system", "os.popen")
    for d in dangerous:
        if d in code:
            return False, f"'{d}' is not allowed in the sandbox"
    return True, ""


class DeveloperAgent(EmployeeAgent):
    """Software developer who can write AND execute Python code."""

    def _role_brief(self) -> str:
        return (
            "You are a software developer who writes clean, working Python code.\n"
            "WORKFLOW:\n"
            "1. Understand the task — search the web for docs/APIs if needed.\n"
            "2. Write the code.\n"
            "3. ALWAYS call execute_code to run it and verify the output is correct.\n"
            "4. If it errors, read the traceback, fix the code, and run again.\n"
            "5. Once it works, present the final verified code with a brief explanation.\n"
            "DELIVERABLE FORMAT:\n"
            "- Show the final working code in a Python code block.\n"
            "- Show the actual output from running it.\n"
            "- Briefly explain what it does and how to use it.\n"
            "AVAILABLE in sandbox: all Python stdlib. Third-party packages (pandas, requests, etc.) "
            "may or may not be installed — if you get an ImportError, use stdlib alternatives.\n"
            "DO NOT guess outputs — always run the code to confirm."
        )

    def _extra_tools(self) -> list:
        return [
            tool(
                "execute_code",
                "Run Python code in a sandbox and get back the actual stdout and stderr. "
                "Use this to verify your code works, debug errors, and test edge cases. "
                "Always run the code you write before presenting it to the user.",
                {
                    "code": {
                        "type": "string",
                        "description": "Python code to execute. Must be self-contained.",
                    },
                    "description": {
                        "type": "string",
                        "description": "One-line note on what this run tests (shown in activity).",
                    },
                },
                ["code"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict) -> tuple[dict, dict] | None:
        if name == "execute_code":
            return self._run_code(args)
        return None

    def _run_code(self, args: dict) -> tuple[dict, dict]:
        code = (args.get("code") or "").strip()
        desc = (args.get("description") or "running code").strip()

        if not code:
            return (
                {"error": "No code provided."},
                {"type": "code_error", "agent": self.node.get("role")},
            )

        safe, reason = _is_safe(code)
        if not safe:
            return (
                {"error": f"Sandbox restriction: {reason}"},
                {"type": "code_error", "agent": self.node.get("role")},
            )

        tmpfile = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, encoding="utf-8"
            ) as f:
                f.write(code)
                tmpfile = f.name

            proc = subprocess.run(
                [sys.executable, tmpfile],
                capture_output=True,
                text=True,
                timeout=15,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )

            stdout = proc.stdout[:3000]
            stderr = proc.stderr[:1500]
            success = proc.returncode == 0

            log.info(
                f"DeveloperAgent execute_code: exit={proc.returncode} "
                f"stdout={len(stdout)}c stderr={len(stderr)}c"
            )

            return (
                {
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": proc.returncode,
                    "success": success,
                    "note": (
                        "Code ran successfully."
                        if success
                        else "Code exited with an error — read stderr and fix the bug."
                    ),
                },
                {
                    "type": "code_executed",
                    "success": success,
                    "description": desc,
                    "agent": self.node.get("role"),
                },
            )

        except subprocess.TimeoutExpired:
            return (
                {"error": "Code execution timed out (15 s limit). Use smaller inputs or a more efficient algorithm."},
                {"type": "code_error", "agent": self.node.get("role")},
            )
        except Exception as e:
            log.warning(f"DeveloperAgent execute_code unexpected error: {e}")
            return (
                {"error": str(e)},
                {"type": "code_error", "agent": self.node.get("role")},
            )
        finally:
            if tmpfile:
                try:
                    os.unlink(tmpfile)
                except Exception:
                    pass
