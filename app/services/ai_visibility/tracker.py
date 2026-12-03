"""The weekly AI visibility pass: claim due companies, scan them, report. Safe across workers and processes."""
from __future__ import annotations

import os
import socket
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from app.core.logger import get_logger
from app.services.ai_visibility import scoring, settings
from app.services.ai_visibility.repository import VisibilityRepository

log = get_logger(__name__)


def week_start(moment: datetime) -> date:
    """The Monday (UTC) a moment's week begins on; one scan stands for one such week."""
    day = moment.astimezone(timezone.utc).date()
    return day - timedelta(days=day.weekday())


class VisibilityTracker:
    """Heartbeat entry: run_due. Start button entry: scan_now. Both claim before they spend."""

    def __init__(self, repo: VisibilityRepository | None = None, scanner: Callable | None = None,
                 clock: Callable[[], datetime] | None = None, deliver: Callable | None = None,
                 load_company: Callable | None = None, engines: Callable | None = None,
                 advise: Callable | None = None, name: str | None = None):
        self._repo = repo or VisibilityRepository()
        self._scanner = scanner or _scan
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self._deliver = deliver or _deliver
        self._load_company = load_company or _company
        self._engines = engines or _connected_engines
        self._advise = advise or _advise
        self.name = name or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"

    def run_due(self) -> dict:
        """Scan up to PER_TICK companies whose week has no finished scan; the rest wait a tick."""
        if not self._engines():
            return {"skipped": "no AI engine connected"}
        now = self._now()
        week = week_start(now)
        trackings = [t for t in self._repo.enabled_trackings() if t.get("questions")]
        existing = self._repo.scans_for_week([str(t["company_id"]) for t in trackings], week)
        jobs = []
        for tracking in trackings:
            if len(jobs) >= settings.PER_TICK:
                break
            scan = self._take(tracking, existing.get(str(tracking["company_id"])), week, now)
            if scan:
                jobs.append((tracking, scan))
        if not jobs:
            return {"claimed": 0}
        with ThreadPoolExecutor(max_workers=min(settings.PARALLEL, len(jobs))) as pool:
            outcomes = list(pool.map(lambda job: self.scan(*job), jobs))
        return {"claimed": len(jobs), "done": outcomes.count("done"), "failed": outcomes.count("failed")}

    def scan_now(self, company_id: str) -> str:
        """The baseline when tracking starts: this week's scan, unless one already ran or is running."""
        tracking, scan = self.claim_now(company_id)
        if not tracking:
            return "skipped"
        return self.scan(tracking, scan) if scan else "already"

    def claim_now(self, company_id: str) -> tuple[dict | None, dict | None]:
        """(tracking, claimed scan) - claimed before anyone is told, so the page sees it running at once."""
        tracking = self._repo.tracking(company_id)
        if not tracking or not tracking.get("questions") or not self._engines():
            return None, None
        now = self._now()
        week = week_start(now)
        return tracking, self._take(tracking, self._repo.scans_for_week([company_id], week).get(company_id), week, now)

    def _take(self, tracking: dict, row: dict | None, week: date, now: datetime) -> dict | None:
        """A fresh claim, or a takeover of a stuck or failed one; None when the week is someone else's."""
        if row is None:
            return self._repo.claim(str(tracking["company_id"]), week, self.name, tracking["questions"])
        return self._repo.retake(row, self.name,
                                 stale_before=now - timedelta(minutes=settings.STALE_MINUTES),
                                 retry_before=now - timedelta(minutes=settings.RETRY_AFTER_MINUTES),
                                 max_attempts=settings.MAX_ATTEMPTS)

    def scan(self, tracking: dict, scan_row: dict) -> str:
        """Ask the engines, store the summary, tell the founder; a failure is recorded, never raised."""
        company_id = str(tracking["company_id"])
        questions = list(tracking.get("questions") or [])
        try:
            company = self._load_company(company_id) or {}
            name = str(company.get("name") or "").strip()
            if not name:
                raise RuntimeError("no company name to look for in the answers")
            domain = str(company.get("website") or "").strip()
            result = self._scanner(questions, name, domain, list(tracking.get("competitors") or []))
            summary = scoring.summarize(result, domain)
            if summary["score"] is None:
                raise RuntimeError("no engine answered")
            summary["engines_not_connected"] = result.get("engines_not_connected") or []
            summary["insights"] = self._advise(company, summary, result.get("answers") or [])
            self._repo.finish(scan_row["id"], {k: summary[k] for k in scoring.STORED}
                              | {"questions": questions, "insights": summary["insights"]})
        except Exception as e:
            log.warning(f"ai visibility {company_id[:8]}: scan failed: {type(e).__name__}: {e}")
            self._repo.fail(scan_row["id"], f"{type(e).__name__}: {e}")
            return "failed"
        current = {**summary, "questions": questions, "week_start": scan_row.get("week_start")}
        try:
            previous = next((h for h in self._repo.history(company_id, 2, with_answers=True)
                             if str(h.get("id")) != str(scan_row["id"])), None)
        except Exception as e:                           # no comparison is better than no report
            log.warning(f"ai visibility {company_id[:8]}: last week unreadable: {e}")
            previous = None
        try:
            self._deliver(company, current, previous)
        except Exception as e:
            log.warning(f"ai visibility {company_id[:8]}: report not delivered: {e}")
        return "done"


def _scan(questions, name, domain, competitors) -> dict:
    from app.services.seo.ai_visibility_service import scan
    return scan(questions, name, domain, competitors)


def _advise(company: dict, summary: dict, raw_answers: list | None = None) -> dict:
    """Competitors, site access and actions; a scan is never lost because its advice could not be written."""
    try:
        from app.services.ai_visibility.advice import advise
        return advise(company, summary, raw_answers=raw_answers)
    except Exception as e:
        log.warning(f"ai visibility: advice not written: {e}")
        return {}


def _connected_engines() -> list[str]:
    from app.services.seo.ai_visibility_service import connected_engines
    return connected_engines()[0]


def _deliver(company: dict, current: dict, previous: dict | None) -> None:
    from app.services.ai_visibility.report import deliver
    deliver(company, current, previous)


def _company(company_id: str) -> dict | None:
    from app.repositories.company_repository import CompanyRepository
    return CompanyRepository().find_one(id=company_id)
