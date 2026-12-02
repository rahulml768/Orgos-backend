"""Routine workers: any number per process and any number of processes; a lease keeps each run to one."""
from __future__ import annotations

import asyncio
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

from app.core.logger import get_logger
from app.services.routines import release as releasing
from app.services.routines import report, settings
from app.services.routines.cadence import Cadence
from app.services.routines.executor import RoutineExecutor, RunOutcome
from app.services.routines.repository import RoutineRepository
from app.services.routines.service import cadence_of

log = get_logger(__name__)


class RoutineWorker:
    """Claims one due routine at a time, runs it off the event loop, and keeps its lease alive meanwhile."""

    def __init__(self, name: str | None = None, *, repo: RoutineRepository | None = None,
                 executor: RoutineExecutor | None = None,
                 clock: Callable[[], datetime] | None = None,
                 lease_seconds: int | None = None, poll_seconds: float | None = None,
                 deliver: Callable | None = None, load_company: Callable | None = None):
        self.name = name or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self._repo = repo or RoutineRepository()
        self._executor = executor or RoutineExecutor()
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self._lease = lease_seconds or settings.LEASE_SECONDS
        self._poll = poll_seconds or settings.POLL_SECONDS
        self._deliver = deliver or report.deliver
        self._load_company = load_company or _company

    async def serve(self, stop: asyncio.Event) -> None:
        """Work until stopped; a busy queue drains back to back, an idle one is polled."""
        log.info(f"routine worker {self.name} started")
        told_missing = False
        while not stop.is_set():
            wait = self._poll
            try:
                worked = await self.tick()
                told_missing = False
            except Exception as e:
                worked = False
                if _not_set_up(e):                       # deployed before migration 154: wait quietly
                    if not told_missing:
                        log.info(f"routine worker {self.name}: routines are not set up yet "
                                 f"(migration 154); checking again every {_SETUP_WAIT // 60} min")
                    told_missing, wait = True, _SETUP_WAIT
                else:
                    log.warning(f"routine worker {self.name}: {type(e).__name__}: {e}")
            if not worked:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass

    async def tick(self) -> bool:
        """Claim and run one due routine; False when nothing was due."""
        routine = await asyncio.to_thread(self._repo.claim_due, self._lease)
        if not routine:
            return False
        await self.handle(routine)
        return True

    async def handle(self, routine: dict) -> None:
        token = str(routine.get("lease_token") or "")
        cad = cadence_of(routine)
        if cad is None:                                     # unreadable schedule: fail it, try tomorrow
            await asyncio.to_thread(self._repo.finish, routine["id"], token,
                                    self._now() + timedelta(days=1), False, "Schedule unreadable")
            return
        scheduled = str(routine.get("next_run_at"))
        next_run = cad.next_after(max(self._now(), _moment(scheduled)))   # a late run never piles up
        run = await asyncio.to_thread(self._repo.start_run, routine, scheduled, self.name)
        if run is None:                                     # this occurrence already ran elsewhere
            await asyncio.to_thread(self._repo.finish, routine["id"], token, next_run, True, "")
            return
        keeper = asyncio.create_task(self._keep_lease(routine["id"], token))
        error = ""
        try:
            outcome, company = await asyncio.to_thread(self._run, routine, str(run["id"]))
        except Exception as e:
            error = f"{type(e).__name__}: {e}"[:300]
            log.warning(f"routine {routine['id']}: run failed: {error}")
            outcome, company = self._failed(routine, str(run["id"]), error), None
        finally:
            keeper.cancel()
        await asyncio.to_thread(self._close, routine, str(run["id"]), outcome, company, cad, next_run)
        if not await asyncio.to_thread(self._repo.finish, routine["id"], token, next_run,
                                       not error, error):
            log.warning(f"routine {routine['id']}: lease lost before finishing; the next claim advances it")

    def _run(self, routine: dict, run_id: str) -> tuple[RunOutcome, dict]:
        """The blocking part, on a thread: the company, the last run for continuity, the work."""
        company = self._load_company(routine["company_id"])
        if not company:
            raise RuntimeError("Company not found")
        previous = next((r for r in self._repo.runs_for(routine["company_id"], routine["id"], 3)
                         if str(r.get("id")) != run_id and r.get("status") == "done"), None)
        outcome = self._executor.run(
            routine, company, run_id=run_id, previous=previous,
            still_on=lambda: self._repo.status_of(routine["id"]) == "active")
        return outcome, company

    def _failed(self, routine: dict, run_id: str, error: str) -> RunOutcome:
        """A crashed run sends nothing; what it raised waits in Approvals for the founder."""
        held = [{"id": r.get("id"), "title": r.get("title"), "type": r.get("type")}
                for r in releasing.raised_by(routine["company_id"], run_id)]
        return RunOutcome("failed", summary=f"This run stopped on an error ({error[:160]}). "
                          "It runs again at the next scheduled time.", held=held)

    def _close(self, routine: dict, run_id: str, outcome: RunOutcome, company: dict | None,
               cad: Cadence, next_run: datetime) -> None:
        """Record the run, then tell the founder; a failed report never fails the run."""
        self._repo.finish_run(run_id, status=outcome.status, summary=outcome.summary,
                              needs_founder=outcome.needs_founder, held=outcome.held,
                              went_out=outcome.went_out)
        company = company or self._load_company(routine["company_id"])
        if company:
            self._deliver(company, routine, outcome, schedule=cad.describe(),
                          next_run=cad.local(next_run))

    async def _keep_lease(self, routine_id: str, token: str) -> None:
        """Renew at a third of the lease, so two missed renewals still leave time to spare."""
        while True:
            await asyncio.sleep(max(30, self._lease // 3))
            try:
                if not await asyncio.to_thread(self._repo.extend_lease, routine_id, token, self._lease):
                    log.warning(f"routine {routine_id}: lease not renewed (paused, cancelled or taken over)")
                    return
            except Exception as e:
                log.warning(f"routine {routine_id}: lease renewal failed: {e}")


def start_workers(count: int | None = None) -> tuple[asyncio.Event, list[asyncio.Task]]:
    """Start this process's workers; set the event and await the tasks to stop them."""
    stop = asyncio.Event()
    total = settings.WORKERS if count is None else count
    tasks = [asyncio.create_task(RoutineWorker().serve(stop), name=f"routine-worker-{i}")
             for i in range(total)]
    return stop, tasks


_SETUP_WAIT = 600     # seconds between checks while the routines tables do not exist yet


def _not_set_up(error: Exception) -> bool:
    """The database has no routines functions or tables yet (PostgREST says so with these codes)."""
    text = str(error)
    return any(code in text for code in ("PGRST202", "PGRST205", "42883", "42P01"))


def _company(company_id: str) -> dict | None:
    from app.repositories.company_repository import CompanyRepository
    return CompanyRepository().find_one(id=company_id)


def _moment(value: str) -> datetime:
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
