"""Delivery evidence shared by the department's reports and next decisions."""


def outreach_sent(approval: dict) -> bool:
    result = (approval.get("payload") or {}).get("execution_result")
    if isinstance(result, dict):
        return result.get("status") == "sent"
    # Older rows can carry a terminal delivery status, but approval alone is not delivery.
    return approval.get("status") in ("executed", "sent")


def follow_up_state(approval: dict) -> str:
    if outreach_sent(approval):
        return "sent"
    status = approval.get("status")
    if status == "approved":
        result = (approval.get("payload") or {}).get("execution_result")
        return "send failed" if isinstance(result, dict) else "approved"
    return {"rejected": "rejected", "pending": "waiting for approval",
            "expired": "expired", "send failed": "send failed"}.get(status, "never queued")
