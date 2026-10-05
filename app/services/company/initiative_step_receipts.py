"""Durable returned work, separate from its step status and founder delivery.

A receipt is written before a worker completes its claimed step. The next tick can
commit and deliver that work after a database or notification outage, without asking
the team to produce it again. The existing department signal store holds these rows;
``beside`` keeps receipts out of department wake and initiative creation caps.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from uuid import NAMESPACE_URL, uuid5

from app.repositories.department_signal_repository import DepartmentSignalRepository


KIND = "INITIATIVE_STEP_RESULT"
_STATES = frozenset({"prepared", "committed", "reported", "superseded"})
_NEXT = {
    "prepared": frozenset({"committed", "superseded"}),
    "committed": frozenset({"reported", "superseded"}),
    "reported": frozenset(),
    "superseded": frozenset(),
}


class ReceiptWriteFailed(RuntimeError):
    """Returned work or its delivery state was not durably acknowledged."""


def _snapshot(value):
    # Freeze nested output so callers cannot change the work after its receipt is saved.
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _row(receipt_id: str, company_id: str) -> dict | None:
    rows = (DepartmentSignalRepository()._db.table("department_signals").select("*")
            .eq("id", receipt_id).eq("company_id", company_id).eq("kind", KIND)
            .limit(1).execute()).data or []
    return rows[0] if rows else None


def save(company: dict, step: dict, result: dict, approvals: list[dict],
         all_steps: list[dict]) -> dict:
    """Persist one immutable result per tenant, step, and claim; return its receipt.

    A repeated save returns the original row without resetting its lifecycle or
    overwriting its work. Unclaimed direct invocations use the step's timestamp if
    available; scheduled workers always supply ``claim_updated_at``.
    """
    company_id, step_id = str(company["id"]), str(step["id"])
    claim = str(step.get("claim_updated_at") or step.get("updated_at") or "unclaimed")
    receipt_id = str(uuid5(NAMESPACE_URL, json.dumps(
        [KIND, company_id, step_id, claim], separators=(",", ":"))))
    row = {
        "id": receipt_id, "company_id": company_id,
        "department": str(step.get("team") or step.get("owner") or "Company"),
        "kind": KIND, "subject_ids": [step_id], "acted_on": [step_id],
        "decision": "existing", "initiative_id": step.get("initiative_id"),
        "reason": "The team returned work for an initiative step.",
        "outcome": "prepared",
        "payload": _snapshot({
            "beside": True, "live_test": bool(step.get("live_test") or str(
                step.get("initiative_name") or "").startswith("Mission live test ")),
            "report_status": "pending", "claim_updated_at": claim,
            "step": step, "result": result, "approvals": approvals or [],
            "all_steps": all_steps or [],
        }),
    }
    rows = (DepartmentSignalRepository()._db.table("department_signals")
            .upsert(row, on_conflict="id", ignore_duplicates=True).execute()).data or []
    saved = rows[0] if rows else _row(receipt_id, company_id)
    if not saved or saved.get("company_id") != company_id or saved.get("kind") != KIND:
        raise ReceiptWriteFailed(f"Returned work receipt was not saved for step {step_id}")
    return saved


def pending(company_id: str) -> list[dict]:
    """Read unfinished receipts for one company, oldest first; outages must raise."""
    rows = (DepartmentSignalRepository()._db.table("department_signals").select("*")
            .eq("company_id", str(company_id)).eq("kind", KIND)
            .eq("payload->>live_test", "false")
            .in_("outcome", ["prepared", "committed"])
            .order("created_at", desc=False).execute()).data or []
    # New results go first; an unavailable report cycles behind other work after each
    # recovery attempt rather than monopolising the company's single recovery slot.
    return sorted(rows, key=lambda row: ((row.get("payload") or {}).get(
        "recovery_attempted_at") or "", str(row.get("created_at") or "")))


def note_attempt(receipt: dict, company_id: str) -> dict:
    current = _row(str(receipt["id"]), str(company_id))
    if not current or current.get("outcome") not in ("prepared", "committed"):
        return current or receipt
    payload = {**(current.get("payload") or {}),
               "recovery_attempted_at": datetime.now(timezone.utc).isoformat()}
    rows = (DepartmentSignalRepository()._db.table("department_signals").update({"payload": payload})
            .eq("id", current["id"]).eq("company_id", str(company_id)).eq("kind", KIND)
            .eq("outcome", current["outcome"]).execute()).data or []
    if not rows:
        observed = _row(current["id"], str(company_id))
        if observed and observed.get("outcome") in ("reported", "superseded"):
            return observed
        raise ReceiptWriteFailed("Recovery attempt was not saved")
    return rows[0]


def amend(receipt: dict, company_id: str, *, status: str,
          delivery: dict | None = None, note: str = "") -> dict:
    """Advance the receipt lifecycle; failed writes and concurrent changes raise.

    The current row is read afresh and its lifecycle is compared in the update, so
    an old in-memory receipt cannot regress a reported row to pending. Terminal
    states never move. Already-applied transitions return the existing row.
    """
    if status not in _STATES:
        raise ValueError(f"Unknown initiative receipt state: {status}")
    company_id = str(company_id)
    if str(receipt.get("company_id")) != company_id or receipt.get("kind") != KIND:
        raise ReceiptWriteFailed("Receipt belongs to a different company or kind")
    current = _row(str(receipt["id"]), company_id)
    if not current:
        raise ReceiptWriteFailed("Initiative receipt disappeared before its state was saved")
    before = current.get("outcome")
    if before == status:
        return current
    if status not in _NEXT.get(before, frozenset()):
        raise ReceiptWriteFailed(f"Cannot move initiative receipt from {before} to {status}")
    payload = _snapshot(current.get("payload") or {})
    payload.update(report_status=status if status in ("reported", "superseded") else "pending",
                   **{f"{status}_at": datetime.now(timezone.utc).isoformat()})
    if delivery is not None:
        payload["delivery"] = _snapshot(delivery)
    patch = {"outcome": status, "payload": payload}
    if note:
        patch["outcome_note"] = note[:1000]
    rows = (DepartmentSignalRepository()._db.table("department_signals").update(patch)
            .eq("id", str(receipt["id"])).eq("company_id", company_id).eq("kind", KIND)
            .eq("outcome", before).execute()).data or []
    if not rows:
        # An already-applied transition is harmless. Any other race needs another read
        # by the caller before it makes a decision using this receipt.
        observed = _row(str(receipt["id"]), company_id)
        if observed and observed.get("outcome") == status:
            return observed
        raise ReceiptWriteFailed(f"Initiative receipt {status} state was not saved")
    return rows[0]


def mark_committed(receipt: dict, company_id: str) -> dict:
    return amend(receipt, company_id, status="committed")


def mark_reported(receipt: dict, company_id: str, delivery: dict | None = None) -> dict:
    return amend(receipt, company_id, status="reported", delivery=delivery)


def mark_superseded(receipt: dict, company_id: str, note: str = "") -> dict:
    return amend(receipt, company_id, status="superseded", note=note)
