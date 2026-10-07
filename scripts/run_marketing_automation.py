"""Run one company's Marketing review and due mission work.

Windows Task Scheduler invokes this every 30 minutes. Existing production services
keep ownership of publishing; this worker plans and prepares Marketing work only.
Run with --status to inspect the last pass without running employees.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def single_instance(path: Path):
    """An OS-held lock survives neither a crash nor a reboot; no stale PID cleanup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        acquired = False
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            pass
        try:
            yield acquired
        finally:
            if acquired:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def save_status(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
    temporary.replace(path)


def snapshot(company: dict) -> dict:
    from app.repositories.initiative_repository import InitiativeRepository
    from app.services.company.initiative_runner import owning_team
    from app.services.departments.marketing import MarketingLoop

    company_id = company["id"]
    rows = InitiativeRepository().all_active_steps(company_id)
    steps = [{k: row.get(k) for k in (
        "id", "initiative_id", "initiative_name", "title", "status", "due_date", "blocked_reason")}
        for row in rows if owning_team(str(row.get("owner") or ""),
                                        {"marketing": "Marketing"})]
    state = MarketingLoop.state(company_id, datetime.now(timezone.utc))
    dates = sorted(str(s["due_date"]) for s in steps
                   if s.get("status") == "pending" and s.get("due_date"))
    return {"mission_steps": steps, "next_pending_date": dates[0] if dates else None,
            "connected_channels": state["connected"], "drafts": state["drafts"],
            "published_ever": state["published_ever"], "waiting": state["waiting"]}


def run_tick(company_id: str, status_path: Path, *, limit: int = 1) -> dict:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 5:
        raise ValueError("Marketing work limit must be an integer from 1 to 5")

    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.services.company.guardrail_service import GuardrailService
    from app.services.company.initiative_runner import InitiativeRunner
    from app.services.departments.charters import charter_for
    from app.services.departments.loop import DepartmentLoop
    from app.services.departments.marketing import MarketingLoop

    company = CompanyRepository().get_by_id(company_id)
    if not company:
        raise ValueError("Workspace not found")
    report = {"company_id": company_id, "company_name": company.get("name"),
              "pid": os.getpid(), "started_at": utc_now(), "status": "running",
              "scope": "Marketing planning and preparation; production owns publishing",
              "requested_limit": limit,
              "errors": []}
    save_status(status_path, report)
    guardrails = GuardrailService().get_guardrails(company_id)
    department = next((d for d in DepartmentRepository().get_by_company(company_id)
                       if str(d.get("name") or "").lower() == "marketing"
                       and d.get("status", "active") == "active"
                       and not d.get("is_temporary")), None)
    if not guardrails.get("monitoring_enabled", True) or not department:
        report.update(status="skipped", reason="Monitoring disabled or Marketing inactive",
                      completed_at=utc_now())
        save_status(status_path, report)
        return report

    # Each phase can fail independently: an unavailable review must not lose due work.
    report["phase"] = "review"
    save_status(status_path, report)
    try:
        report["review"] = MarketingLoop(DepartmentLoop()).run(
            company, department, charter_for(department["name"]), guardrails,
            datetime.now(timezone.utc))
        if report["review"] in ("failed", "no_director"):
            report["errors"].append(f"Marketing review: {report['review']}")
    except Exception as exc:
        report["errors"].append(f"Marketing review: {type(exc).__name__}: {exc}")

    report["phase"] = "mission_work"
    save_status(status_path, report)
    try:
        report["work"] = InitiativeRunner().run_for_company(
            company_id, company=company, limit=limit, department="Marketing")
        if report["work"].get("failed"):
            report["errors"].append("Marketing mission execution needs recovery")
    except Exception as exc:
        report["errors"].append(f"Marketing work: {type(exc).__name__}: {exc}")

    try:
        report.update(snapshot(company))
    except Exception as exc:
        report["errors"].append(f"State read: {type(exc).__name__}: {exc}")
    report.update(status="failed" if report["errors"] else "ok",
                  phase="finished", completed_at=utc_now())
    save_status(status_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True, type=UUID)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=1,
                        help="Maximum due Marketing steps to run in this pass (default: 1)")
    args = parser.parse_args()
    os.chdir(ROOT)  # dotenv and employee artifact paths use the backend root.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    company_id = str(args.company_id)
    directory = ROOT / "storage" / "marketing-automation" / company_id
    status_path = directory / "status.json"
    if args.status:
        if not status_path.exists():
            print(json.dumps({"status": "never_run", "company_id": company_id}))
            return 1
        print(status_path.read_text(encoding="utf-8"))
        return 0
    with single_instance(directory / "worker.lock") as acquired:
        if not acquired:
            print("Marketing worker already running; duplicate pass skipped.")
            return 0
        try:
            report = run_tick(company_id, status_path, limit=args.limit)
        except Exception as exc:
            report = {"company_id": company_id, "status": "failed", "completed_at": utc_now(),
                      "requested_limit": args.limit,
                      "errors": [f"{type(exc).__name__}: {exc}"]}
            save_status(status_path, report)
        print(json.dumps(report, ensure_ascii=False, default=str))
        return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
