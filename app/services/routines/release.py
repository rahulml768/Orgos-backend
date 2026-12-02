"""After a run: its own approvals go out under the founder's one-time yes; spending still waits."""
from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)


def raised_by(company_id: str, run_id: str) -> list[dict]:
    """What this run left in Approvals, read by the stamp request_approval put on each item."""
    from app.repositories.approval_repository import ApprovalRepository
    try:
        return ApprovalRepository().for_routine_run(company_id, run_id)
    except Exception as e:
        log.warning(f"routine run {run_id}: approvals unreadable: {e}")
        return []


def release(company_id: str, run_id: str, title: str) -> tuple[list[dict], list[dict]]:
    """(went_out, held): approve and execute each item the run raised, except money, which waits."""
    from app.repositories.approval_repository import ApprovalRepository
    from app.services.workflow.approval_service import ApprovalService
    repo, approvals = ApprovalRepository(), ApprovalService()
    went_out: list[dict] = []
    held: list[dict] = []
    for row in raised_by(company_id, run_id):
        item = {"id": row.get("id"), "title": row.get("title"), "type": row.get("type")}
        if not (row.get("payload") or {}).get("routine_auto"):
            held.append(item)
            continue
        try:
            if (row.get("approval_stage") or "ceo") != "ceo":
                repo.update_routing(row["id"], company_id, {"approval_stage": "ceo"})  # the founder's yes outranks a department's
            done = approvals.review_approval(
                row["id"], company_id, "approved", f"Approved in advance by the routine '{title}'.",
                decided_by=f"Routine: {title}") or {}
            result = done.get("execution_result") or {}
            went_out.append({**item, "outcome": str(result.get("status") or "done"),
                             "message": str(result.get("message") or "")[:300]})
        except Exception as e:
            log.warning(f"routine run {run_id}: could not release {row.get('id')}: {e}")
            went_out.append({**item, "outcome": "error", "message": str(e)[:300]})
    return went_out, held


def failed_item(item: dict) -> bool:
    """An item that was released but did not actually go out."""
    return str(item.get("outcome") or "").lower() in ("error", "failed", "not_scheduled", "no_executor")
