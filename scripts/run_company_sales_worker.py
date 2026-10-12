"""Keep one company's authorized Sales standing work running locally.

This independent process survives an API running with lifespan off while this
machine remains awake. Normal ticks wait 30 minutes after the previous pass.
Existing Sales policy, daily windows, cadence, recipient checks and delivery claims
remain authoritative. By default only saved business lead replies and Sales run.
The explicit include-marketing flag adds exact Marketing review and preparation in
working hours. No global queue RPC, inbound enrollment sweep or owner fixtures run.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def utc_now() -> str:
    return current_time().isoformat()


def current_time() -> datetime:
    return datetime.now(timezone.utc)


def safe(value):
    if isinstance(value, dict):
        return {str(key): "[REDACTED]" if re.search(
            r"token|secret|password|authorization|api[_-]?key|credential", str(key), re.I
        ) else safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)\bBearer\s+[^\s\"']+", "Bearer [REDACTED]", value)
        for name, secret in os.environ.items():
            if len(secret) >= 12 and re.search(r"TOKEN|SECRET|PASSWORD|API_KEY|SERVICE_ROLE_KEY", name, re.I):
                value = value.replace(secret, "[REDACTED]")
    return value


@contextmanager
def single_instance(path: Path):
    """An OS-held file lock lasts for the process, and is released after a crash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if not handle.tell():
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


def save_status(path: Path, report: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(safe(report), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    temporary.replace(path)


def lead_addresses(company_id: str) -> dict[str, str]:
    from app.db.client import supabase
    rows = (supabase.table("leads").select("id,email,source_detail")
            .eq("company_id", company_id).not_.is_("email", "null")
            .limit(5000).execute().data or [])
    return {str(row["email"]).strip().lower(): str(row["id"]) for row in rows
            if "@" in str(row.get("email") or "")
            and "self-test:" not in str(row.get("source_detail") or "").casefold()}


def poll_business_replies(company: dict, addresses: dict[str, str]) -> tuple[dict, dict[str, str]]:
    from app.db.client import supabase
    from app.repositories.integration_repository import IntegrationRepository
    from app.repositories.user_repository import UserRepository
    from app.services.inbox.gmail_inbox_sync import GmailInboxSync, first_address

    company_id = str(company["id"])
    policy = (company.get("guardrails") or {}).get("sales_delivery") or {}
    sender = first_address(policy.get("sender_email") or "")
    integrations = IntegrationRepository()
    account = integrations.find_by_address(company_id, "gmail", sender) if sender else None
    if not account or account.get("status") != "connected":
        return {"skipped": 1, "reason": "Configured Sales Gmail is not connected"}, addresses
    recipients = {first_address(value) for value in ((account.get("config") or {}).get("addresses") or [])}
    recipients.discard("")
    recipients.add(sender)
    owner = UserRepository().get_by_user_id(company.get("owner_id") or "") or {}
    excluded = recipients | {first_address(owner.get("email") or "")}
    business_addresses = {address: lead_id for address, lead_id in addresses.items() if address not in excluded}
    account_ref = account.get("account_ref") or ""
    if not account_ref:
        primary = integrations.get_by_company_and_provider(company_id, "gmail")
        if not primary or primary.get("id") != account.get("id"):
            return {"skipped": 1, "reason": "Legacy Sales Gmail is no longer the selected primary"}, business_addresses
    states = (supabase.table("gmail_sync_state").select("*").eq("company_id", company_id)
              .eq("enabled", True).eq("account_ref", account_ref).execute().data or [])
    if len(states) != 1:
        return {"skipped": 1, "reason": "One enabled saved sync state for the Sales Gmail account is required"}, business_addresses
    # Recheck the returned tenant/account even if a store returns an unexpected row.
    state = states[0]
    if str(state.get("company_id")) != company_id or (state.get("account_ref") or "") != account_ref:
        raise ValueError("Saved sync state belongs to a different company or mailbox")
    result = GmailInboxSync().run_for_lead_senders(state, senders=set(business_addresses), recipients=recipients)
    return result, business_addresses


def run_tick(company_id: str, *, expected_company_name: str = "Zavorik",
             include_marketing: bool = False) -> dict:
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.services.company.guardrail_service import GuardrailService
    from app.services.company.initiative_runner import InitiativeRunner
    from app.services.departments.lead_replies import LeadReplies
    from app.services.departments.loop import DepartmentLoop

    company = CompanyRepository().get_by_id(company_id)
    if not company or str(company.get("id")) != company_id:
        raise ValueError("Exact saved workspace was not found")
    if str(company.get("name") or "").strip().casefold() != expected_company_name.strip().casefold():
        raise ValueError("Saved workspace name does not match the expected authorized company")
    guards = GuardrailService().get_guardrails(company_id)
    policy = (company.get("guardrails") or {}).get("sales_delivery") or {}
    report = {"company_id": company_id, "company_name": company.get("name"),
        "started_at": utc_now(), "outcomes": {}, "errors": [],
        "monitoring_enabled": guards.get("monitoring_enabled", True),
        "sales_direct_enabled": policy.get("enabled") is True,
        "selected_departments": ["Sales", "Marketing"] if include_marketing else ["Sales"],
        "timezone": company.get("timezone"),
        "direct_daily_email_cap": policy.get("max_daily_emails", 10),
        "reply_input": "Only saved business lead senders, using the enabled saved Sales Gmail sync state and normal inbound converter."}
    if not report["monitoring_enabled"] or (not report["sales_direct_enabled"] and not include_marketing):
        report.update(status="paused", reason="Monitoring or Sales direct delivery is disabled", completed_at=utc_now())
        return report
    departments = DepartmentRepository().get_by_company(company_id) or []
    sales = [dept for dept in departments
             if str(dept.get("name") or "").strip().casefold() == "sales"
             and dept.get("status", "active") == "active" and not dept.get("is_temporary")]
    if len(sales) != 1 and not include_marketing:
        report.update(status="paused", reason="One active permanent Sales department is required", completed_at=utc_now())
        return report
    now = current_time()
    from app.services.departments.weekly import _zone
    local = now.astimezone(_zone(company.get("timezone")))
    in_working_hours = 8 <= local.hour < 20
    run_sales = report["sales_direct_enabled"] and len(sales) == 1
    # Poll the selected consenting mailbox for business lead replies, then handle
    # the saved rows before choosing any outgoing cold standing work.
    # Neither phase is a global sweep, and each retains its normal delivery checks.
    if run_sales:
        try:
            addresses = lead_addresses(company_id)
            report["outcomes"]["reply_mailbox"], addresses = poll_business_replies(company, addresses)
            report["reply_lead_count"] = len(addresses)
            report["outcomes"]["lead_replies"] = LeadReplies().run_for_company(company_id, addresses, now=now) if addresses else {}
        except Exception as exc:
            report["errors"].append(safe(f"Stored Sales replies: {type(exc).__name__}: {exc}"))
        try:
            result = (DepartmentLoop().run_for_company(company_id, company=company, now=now, department="Sales")
                      if in_working_hours else {"outside_working_hours": 1})
            report["outcomes"]["sales_department"] = result
            if any(result.get(key) for key in ("failed", "no_memory", "no_director")):
                report["errors"].append("Sales department pass needs attention: " + json.dumps(result))
        except Exception as exc:
            report["errors"].append(safe(f"Sales standing work: {type(exc).__name__}: {exc}"))
        if in_working_hours:
            try:
                # Weekly missions prepare work. The runner holds all sends and bounds
                # this pass to one due step plus its scoped receipt recovery quota.
                missions = InitiativeRunner().run_for_company(company_id, company=company, department="Sales", limit=1)
                report["outcomes"]["sales_missions"] = missions
                if missions.get("failed"):
                    report["errors"].append("Sales mission work or reporting needs recovery")
            except Exception as exc:
                report["errors"].append(safe(f"Sales mission work: {type(exc).__name__}: {exc}"))
        else:
            report["outcomes"]["sales_missions"] = {"outside_working_hours": 1}
    else:
        report["outcomes"]["sales_department"] = {"paused": 1}
        report["outcomes"]["sales_missions"] = {"paused": 1}
    if include_marketing:
        marketing = [dept for dept in departments if str(dept.get("name") or "").strip().casefold() == "marketing"
                     and dept.get("status", "active") == "active" and not dept.get("is_temporary")]
        if not in_working_hours or len(marketing) != 1:
            skipped = {"outside_working_hours": 1} if not in_working_hours else {"paused": 1}
            report["outcomes"]["marketing_department"] = skipped
            report["outcomes"]["marketing_missions"] = dict(skipped)
        else:
            try:
                result = DepartmentLoop().run_for_company(company_id, company=company, now=now, department="Marketing")
                report["outcomes"]["marketing_department"] = result
                if any(result.get(key) for key in ("failed", "no_memory", "no_director")):
                    report["errors"].append("Marketing department pass needs attention: " + json.dumps(result))
            except Exception as exc:
                report["errors"].append(safe(f"Marketing standing work: {type(exc).__name__}: {exc}"))
            try:
                missions = InitiativeRunner().run_for_company(company_id, company=company, department="Marketing", limit=1)
                report["outcomes"]["marketing_missions"] = missions
                if missions.get("failed"):
                    report["errors"].append("Marketing mission work or reporting needs recovery")
            except Exception as exc:
                report["errors"].append(safe(f"Marketing mission work: {type(exc).__name__}: {exc}"))
    report.update(status="failed" if report["errors"] else "ok", completed_at=utc_now())
    return report


def run_worker(company_id: str, status_path: Path, *, expected_company_name: str = "Zavorik",
               interval_seconds: int = 1800, max_ticks: int | None = None,
               max_runtime_seconds: int | None = None, stop_event=None,
               include_marketing: bool = False) -> dict:
    stop_event = stop_event or threading.Event()
    report = {"company_id": company_id, "expected_company_name": expected_company_name,
        "pid": os.getpid(), "started_at": utc_now(), "status": "starting", "tick_count": 0,
        "interval_seconds": interval_seconds, "max_ticks": max_ticks,
        "max_runtime_seconds": max_runtime_seconds, "next_tick_at": None, "recent_ticks": [],
        "selected_departments": ["Sales", "Marketing"] if include_marketing else ["Sales"],
        "llm_provider": os.environ.get("LLM_PROVIDER", "configured default"),
        "scope": "One local company, explicit department standing work/missions and saved business lead replies",
        "persistence": "Independent process while this machine stays awake; no reboot or deployment persistence claimed."}
    save_status(status_path, report)
    start = time.monotonic()
    while not stop_event.is_set():
        if max_runtime_seconds is not None and time.monotonic() - start >= max_runtime_seconds:
            report["stop_reason"] = "bounded runtime reached between ticks"
            break
        report.update(status="running", tick_started_at=utc_now(), next_tick_at=None)
        save_status(status_path, report)
        try:
            tick = run_tick(company_id, expected_company_name=expected_company_name, include_marketing=include_marketing)
        except Exception as exc:
            tick = {"company_id": company_id, "status": "failed", "completed_at": utc_now(),
                    "errors": [safe(f"{type(exc).__name__}: {exc}")]}
        report["tick_count"] += 1
        report["last_tick"] = tick
        report["recent_ticks"] = (report["recent_ticks"] + [tick])[-20:]
        report["last_tick_at"] = tick.get("completed_at") or utc_now()
        print(json.dumps(safe({"company_id": company_id, "tick_count": report["tick_count"],
            "selected_departments": report["selected_departments"],
            "last_tick_at": report["last_tick_at"], "status": tick.get("status"),
            "outcomes": tick.get("outcomes"), "errors": tick.get("errors")}), ensure_ascii=False), flush=True)
        if max_ticks is not None and report["tick_count"] >= max_ticks:
            report["stop_reason"] = "bounded tick count reached"
            break
        delay = interval_seconds
        if max_runtime_seconds is not None:
            delay = min(delay, max(0, max_runtime_seconds - (time.monotonic() - start)))
        report.update(status="waiting", next_tick_at=(datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat())
        save_status(status_path, report)
        # Event.wait is interrupted by SIGTERM/CTRL+C; it does not change wall-clock
        # dates or the Sales services' daily working windows and cooldowns.
        stop_event.wait(delay)
    report.update(status="stopped", next_tick_at=None, stopped_at=utc_now())
    report.setdefault("stop_reason", "stop signal received")
    save_status(status_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", type=UUID, required=True)
    parser.add_argument("--expected-company-name", default="Zavorik")
    parser.add_argument("--include-marketing", action="store_true",
                        help="Also run exact Marketing review and one due mission step within local08:00-20:00")
    parser.add_argument("--status", action="store_true", help="Read local worker state without running application work")
    parser.add_argument("--once", action="store_true", help="Run at most one authorized Sales pass")
    parser.add_argument("--max-ticks", type=int, help="Bound a rehearsal to this many passes")
    parser.add_argument("--max-runtime-seconds", type=int,
                        help="Stop between ticks after this duration; an active delivery attempt finishes normally")
    parser.add_argument("--interval-seconds", type=int, default=1800,
                        help="Wait after each pass; default 1800. Short intervals require a bounded rehearsal")
    args = parser.parse_args()
    if not args.expected_company_name.strip():
        parser.error("expected-company-name must be nonempty")
    if args.interval_seconds < 5:
        parser.error("interval-seconds must be at least 5")
    if args.max_ticks is not None and args.max_ticks < 1:
        parser.error("max-ticks must be at least 1")
    if args.max_runtime_seconds is not None and args.max_runtime_seconds < 1:
        parser.error("max-runtime-seconds must be positive")
    if args.once and args.max_ticks not in (None, 1):
        parser.error("once cannot be combined with max-ticks greater than 1")
    if args.interval_seconds < 1800 and not (args.once or args.max_ticks or args.max_runtime_seconds):
        parser.error("Short intervals require once, max-ticks or max-runtime-seconds")
    os.chdir(ROOT)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    company_id = str(args.company_id)
    directory = ROOT / "storage" / "sales-automation" / company_id
    status_path = directory / "status.json"
    if args.status:
        if not status_path.exists():
            print(json.dumps({"company_id": company_id, "status": "never_run"}))
            return 1
        print(status_path.read_text(encoding="utf-8"))
        return 0
    stop_event = threading.Event()
    def stop(_signum, _frame):
        stop_event.set()
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    with single_instance(directory / "worker.lock") as acquired:
        if not acquired:
            print(json.dumps({"company_id": company_id, "status": "already_running", "duplicate_skipped": True}))
            return 0
        report = run_worker(company_id, status_path, expected_company_name=args.expected_company_name,
            interval_seconds=args.interval_seconds, max_ticks=1 if args.once else args.max_ticks,
            max_runtime_seconds=args.max_runtime_seconds, stop_event=stop_event,
            include_marketing=args.include_marketing)
    return 1 if (report.get("last_tick") or {}).get("status") == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
