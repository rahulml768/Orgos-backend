"""One row per tool an agent ran: who, which tool, how long, whether it worked, and why not.

Until now "what did the agents do and where did it fail" lived only in log text. Answering it
for a 50-request test meant parsing log files; answering it for production meant nobody could.
The rows go into `agent_runs` so a failure rate, a slow tool or one workspace's bad hour is
a query, not an archaeology.

Recording must never be the reason a run fails or slows: calls only enqueue, a daemon
thread writes in batches, a full queue drops rows rather than blocking, and if the table is
missing (migration not run yet) it switches itself off after saying so once.
"""

from __future__ import annotations

import queue
import threading
import time
from contextvars import ContextVar
from typing import Any

from app.core.logger import get_logger

log = get_logger(__name__)

# One id per founder request, shared by every agent that works on it, so a delegation chain
# (Alex -> lead -> specialist) reads as one story. A plain thread does not inherit it, which
# is why the agent runtime also passes it down by hand when it creates a child.
current_run: ContextVar[str | None] = ContextVar("agent_run_id", default=None)

_QUEUE_MAX = 2000
_BATCH = 50
_FLUSH_SECONDS = 2.0
_ERROR_CHARS = 300

_q: "queue.Queue[dict]" = queue.Queue(maxsize=_QUEUE_MAX)
_started = False
_start_lock = threading.Lock()
_disabled = False
_dropped = 0


def outcome(result: Any) -> tuple[bool, str]:
    """(worked, reason) for a tool's `(payload, action)` result - the shape every tool returns."""
    payload, action = (result if isinstance(result, tuple) and len(result) == 2 else (result, {}))
    payload = payload if isinstance(payload, dict) else {}
    action = action if isinstance(action, dict) else {}
    failed = action.get("type") == "error" or bool(payload.get("error")) or payload.get("success") is False
    if not failed:
        return True, ""
    why = payload.get("error") or action.get("message") or action.get("type") or "failed"
    return False, str(why)[:_ERROR_CHARS]


_DELEGATIONS = {"delegate_to", "delegate_to_specialist", "delegate_to_department",
                "consult_teammate", "consult_department"}
_DETAIL_CHARS = 200


def delegation_of(tool: str, args: dict | None) -> tuple[str, str]:
    """(who the work went to, the brief) when `tool` hands work to someone, else ("", "")."""
    if tool not in _DELEGATIONS or not isinstance(args, dict):
        return "", ""
    target = args.get("role") or args.get("target") or args.get("department") or args.get("teammate") or ""
    brief = args.get("task") or args.get("subtask") or args.get("question") or ""
    return str(target)[:60], str(brief).strip()[:_DETAIL_CHARS]


def record(*, company_id: str | None, tool: str, ok: bool, duration_ms: int, error: str = "",
           agent_role: str = "", agent_name: str = "", depth: int = 0,
           run_id: str | None = None, session_id: str | None = None,
           args: dict | None = None) -> None:
    """Queue one row. Never raises, never blocks."""
    global _dropped
    if _disabled or not company_id or not tool:
        return
    target, brief = delegation_of(tool, args)
    row = {
        "target_role": target or None, "detail": brief or None,
        "company_id": str(company_id), "run_id": run_id or current_run.get(),
        "session_id": str(session_id) if session_id else None,
        "agent_role": agent_role or None, "agent_name": agent_name or None, "depth": depth,
        "tool": tool[:80], "ok": bool(ok), "duration_ms": int(duration_ms),
        "error": (error or "")[:_ERROR_CHARS] or None,
    }
    try:
        _q.put_nowait(row)
    except queue.Full:
        _dropped += 1
        return
    _ensure_writer()


def _ensure_writer() -> None:
    global _started
    if _started:
        return
    with _start_lock:
        if _started:
            return
        threading.Thread(target=_writer, name="agent-runs-writer", daemon=True).start()
        _started = True


def _writer() -> None:
    global _disabled
    while True:
        batch: list[dict] = []
        try:
            batch.append(_q.get(timeout=_FLUSH_SECONDS * 5))
        except queue.Empty:
            continue
        deadline = time.monotonic() + _FLUSH_SECONDS
        while len(batch) < _BATCH and time.monotonic() < deadline:
            try:
                batch.append(_q.get(timeout=max(0.05, deadline - time.monotonic())))
            except queue.Empty:
                break
        try:
            from app.db.client import supabase
            supabase.table("agent_runs").insert(batch).execute()
        except Exception as e:
            text = str(e)
            if "agent_runs" in text and ("does not exist" in text or "PGRST205" in text or "42P01" in text):
                _disabled = True
                log.warning("agent_runs table is missing - run migration 133; tool recording is off")
                return
            log.warning(f"agent_runs write failed ({len(batch)} rows dropped): {text[:160]}")


def stats() -> dict:
    """Queue state for the health endpoint."""
    return {"queued": _q.qsize(), "dropped": _dropped, "disabled": _disabled}
