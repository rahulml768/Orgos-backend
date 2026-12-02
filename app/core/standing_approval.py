"""The founder's one-time yes to a routine, carried through its run so what the run raises can go out."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

_SPEND_TYPE_PREFIXES = ("ads_", "google_ads")
_FOUNDER_ONLY_TYPES = ("routine_start",)      # a run never approves a new routine for itself
_SPEND_KEYS = ("budget", "amount", "total_budget", "spend")


@dataclass
class Standing:
    company_id: str
    run_id: str             # the routine run every approval it raises is stamped with
    title: str
    live: bool = True       # off once the run ends, so a stray copy in a reused thread stamps nothing


_current: ContextVar[Standing | None] = ContextVar("standing_approval", default=None)


@contextmanager
def held(standing: Standing):
    """The run's scope: set for its thread, switched off and unset when it ends, however it ends."""
    token = _current.set(standing)
    try:
        yield standing
    finally:
        standing.live = False
        _current.reset(token)


def adopt(standing: Standing | None) -> None:
    """An agent starting on another thread takes its caller's standing approval with it."""
    if standing is not None and standing.live:
        _current.set(standing)


def current(company_id) -> Standing | None:
    """The live standing approval for this company, or None; another company's never applies."""
    standing = _current.get()
    if standing and standing.live and str(standing.company_id) == str(company_id):
        return standing
    return None


def spends(type_: str, payload: dict | None) -> bool:
    """Money leaving the company always waits for the founder, routine or not."""
    if str(type_ or "").startswith(_SPEND_TYPE_PREFIXES):
        return True
    for key in _SPEND_KEYS:
        try:
            if float(str((payload or {}).get(key)).replace(",", "")) > 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def stamp(company_id, type_: str, payload: dict) -> tuple[dict, bool]:
    """(payload, goes_out): marks an approval with the run that raised it; spending stays the founder's."""
    standing = current(company_id)
    if not standing:
        return payload, False
    goes_out = not spends(type_, payload) and type_ not in _FOUNDER_ONLY_TYPES
    return {**payload, "routine_run": standing.run_id, "routine_auto": goes_out}, goes_out
