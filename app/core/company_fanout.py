"""Run one heartbeat job for every company - a few at a time, fairly, and never twice at once.

THE SHAPE THIS REPLACES. Each heavy heartbeat job was `run_for_all_companies`: one thread
walking every company in turn, inside one step with one time limit (15 minutes for jobs
that run agents). With one company that is invisible. With twenty, a job that spends two
minutes per company needs forty, so the step is cut off at fifteen every tick - and since
the walk always starts from the top of the same list, the companies at the bottom are
reached rarely or never. Their directors stop waking, their missions stop moving, and
nothing says so: those companies simply look quiet.

WHAT THIS DOES INSTEAD
  - each company is its own unit of work, run by a small shared pool, so one slow or
    stuck company costs one worker, not everyone after it;
  - the companies that have waited longest for this job go first, so whatever the step's
    time budget cuts off, it is never the same companies every tick;
  - a company whose previous run of this job is still going is skipped, not doubled - a
    timed-out thread cannot be killed, and running its side effects twice (two follow-ups,
    two posts) is worse than waiting a tick;
  - each run gets a fresh service object, because these services were written to run one
    company at a time and some keep that run's state on `self`.

The pool is small on purpose: every worker is an agent making model calls in a process
whose host has already killed it once for memory (see core/memory_probe). Raise
HEARTBEAT_COMPANY_WORKERS on a bigger instance.
"""
from __future__ import annotations

import itertools
import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Callable

from app.core.logger import get_logger

log = get_logger("orgos.heartbeat")

WORKERS = max(1, int(os.getenv("HEARTBEAT_COMPANY_WORKERS", "2") or 2))

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()
_in_flight: set[tuple[str, str]] = set()
#: When each company last finished each job, as a finish ORDER rather than a clock: on
#: Windows the monotonic clock moves in ~15ms steps, so quick jobs tie and a tie falls back
#: to list order - the very unfairness this exists to remove.
_last_done: dict[tuple[str, str], int] = {}
_finished = itertools.count(1)
_state_lock = threading.Lock()


def _executor() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="company-job")
        return _pool


def order_fairly(label: str, company_ids: list[str]) -> list[str]:
    """Never-run first, then whoever this job finished longest ago."""
    with _state_lock:
        return sorted(company_ids, key=lambda cid: _last_done.get((label, cid), 0))


def run_per_company(label: str, companies: list[dict], call: Callable[[dict], dict], *,
                    budget_seconds: float, pool: ThreadPoolExecutor | None = None) -> dict:
    """Run `call(company)` for each company; return the summed integer results.

    Returns within `budget_seconds`. Companies still running then keep running in the pool
    and are counted under "still_running"; the next tick will not start them again until
    they finish. A company whose call raises is counted under "failed" and costs no one else.
    """
    by_id = {str(c.get("id")): c for c in companies if c.get("id")}
    totals: dict[str, int] = {}
    skipped = 0
    futures = {}
    executor = pool or _executor()

    def one(cid: str) -> dict:
        # A pool thread does not inherit the caller's context, so whose work this is gets
        # set here - it is what per-workspace limits (the search allowance) are counted on.
        from app.core.token_context import clear_agent_ctx, set_agent_ctx
        set_agent_ctx(cid)
        try:
            return call(by_id[cid]) or {}
        finally:
            clear_agent_ctx()
            with _state_lock:
                _in_flight.discard((label, cid))
                _last_done[(label, cid)] = next(_finished)

    for cid in order_fairly(label, list(by_id)):
        with _state_lock:
            if (label, cid) in _in_flight:
                skipped += 1
                continue
            _in_flight.add((label, cid))
        try:
            futures[executor.submit(one, cid)] = cid
        except RuntimeError:                       # pool shut down - process is stopping
            with _state_lock:
                _in_flight.discard((label, cid))
            break

    deadline = time.monotonic() + budget_seconds
    pending = set(futures)
    while pending:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        done, pending = wait(pending, timeout=left, return_when=FIRST_COMPLETED)
        for future in done:
            cid = futures[future]
            try:
                result = future.result()
            except Exception as e:
                totals["failed"] = totals.get("failed", 0) + 1
                log.warning(f"{label} failed for {cid}: {e}")
                continue
            for key, value in (result.items() if isinstance(result, dict) else ()):
                if isinstance(value, bool) or not isinstance(value, int):
                    continue
                totals[key] = totals.get(key, 0) + value

    if pending:
        totals["still_running"] = len(pending)
        log.warning(f"Heartbeat: {label} - {len(pending)} compan{'y' if len(pending) == 1 else 'ies'} "
                    f"still running after {budget_seconds:.0f}s; they finish in the background "
                    f"and are not started again until they do")
    if skipped:
        totals["skipped_still_running"] = skipped
    return totals


def run_one_now(label: str, company_id: str, call: Callable[[], dict]) -> dict | None:
    """Run one company's job outside the tick, on the caller's thread, under the same
    never-twice-at-once rule the tick keeps.

    For work that should not wait up to half an hour for the clock to come round - a
    founder has just finished onboarding and is watching. Returns None, having run nothing,
    when that job is already going for that company: the tick (or another caller) has it,
    and two weekly reviews at once is two missions for the same people.
    """
    key = (label, str(company_id))
    with _state_lock:
        if key in _in_flight:
            return None
        _in_flight.add(key)
    from app.core.token_context import clear_agent_ctx, get_agent_ctx, set_agent_ctx
    # Whose work this is, for per-workspace limits - and the caller's own put back after,
    # because unlike a pool worker this thread may have been doing something for someone.
    before = get_agent_ctx()
    set_agent_ctx(str(company_id))
    try:
        return call() or {}
    finally:
        if before is not None:
            set_agent_ctx(before.company_id, before.agent_id, before.department_id)
        else:
            clear_agent_ctx()
        with _state_lock:
            _in_flight.discard(key)
            _last_done[key] = next(_finished)


def fresh(service) -> Callable[[], object]:
    """A factory for a new instance of `service`'s class, falling back to the instance."""
    cls = type(service)

    def make():
        try:
            return cls()
        except Exception:
            return service
    return make
