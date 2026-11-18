"""Search for competitors again, when the founder asks for it.

The first search runs once, while the playbook is written, and its list stays until someone edits
it. A founder who thinks it missed rivals had no way to look again short of naming them by hand.
This runs the same discovery (each rival confirmed on its own site, in the company's market) in
the background and adds what is new to the list. Nothing already on the list is removed: the
founder's own names and edits stay.

State is kept in memory, which is enough: the API runs as one process, and a search lost to a
restart is simply asked for again.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.core.logger import get_logger

log = get_logger(__name__)

#: The most the list grows to from searches. A founder can still add more by hand.
LIST_LIMIT = 8

_state: dict[str, dict] = {}
_lock = threading.Lock()


def _host(url: str) -> str:
    return (urlsplit(url if "://" in url else f"https://{url}").hostname or "").lower().removeprefix("www.")


def status(company_id: str) -> dict:
    with _lock:
        return dict(_state.get(company_id) or {"status": "idle"})


def start(company_id: str) -> dict:
    """Begin a search unless one is already running for this company."""
    with _lock:
        if (_state.get(company_id) or {}).get("status") == "running":
            return dict(_state[company_id])
        _state[company_id] = {"status": "running", "started_at": datetime.now(timezone.utc).isoformat()}
    threading.Thread(target=_run, args=(company_id,), daemon=True, name=f"competitors-{company_id[:8]}").start()
    return status(company_id)


def _run(company_id: str) -> None:
    try:
        from app.repositories.company_repository import CompanyRepository
        from app.services.content.competitor_intake import CompetitorIntake
        from app.services.departments.marketing_setup import discover
        company = CompanyRepository().get_by_id(company_id) or {}
        found = discover(company) if company else []
        added = add_found(CompetitorIntake(), company_id, found)
        if found:
            try:
                import json
                from app.repositories.memory_repository import MemoryRepository
                MemoryRepository().save(company_id, "competitor_discovery", title="Sourced competitor candidates",
                                        content=json.dumps(found), source="competitor_refresh")
            except Exception as exc:
                log.warning(f"competitor refresh: evidence not saved: {type(exc).__name__}")
        result = {"status": "done", "found": len(found), "added": added}
        if not found:
            try:
                from app.services.departments.marketing_setup import search_down_note
                note = search_down_note(found)
            except Exception:
                note = ""
            result["note"] = note or "No new companies selling the same thing to the same buyer turned up."
    except Exception as exc:
        log.warning(f"competitor refresh failed for {company_id[:8]}: {type(exc).__name__}: {exc}")
        result = {"status": "failed", "note": "The search could not finish. Try again in a little while."}
    with _lock:
        _state[company_id] = {**result, "finished_at": datetime.now(timezone.utc).isoformat()}


def add_found(intake, company_id: str, found: list[dict], limit: int = LIST_LIMIT) -> list[str]:
    """Add the newly found competitors' domains to the list, keeping everything already on it."""
    have = intake._known_competitors(company_id)
    room = max(0, limit - len(have))
    known = {str(c).strip().lower() for c in have}
    domains: list[str] = []
    for c in found or []:
        host = _host(str((c or {}).get("url") or ""))
        if host and host not in known and host not in domains:
            domains.append(host)
    return intake._merge_into_config(company_id, domains[:room]) if room and domains else []
