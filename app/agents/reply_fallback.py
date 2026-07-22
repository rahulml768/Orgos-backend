"""Action-based assistant reply when the LLM returns no usable text."""


def fallback_reply_from_actions(actions: list[dict]) -> str:
    """User-visible reply when the Phase-2 LLM streams nothing useful."""
    for a in actions:
        if a.get("type") == "cross_department_coordinated":
            synthesis = (a.get("deliverable") or "").strip()
            if len(synthesis) > 60:
                return synthesis[:12000]
        if a.get("type") == "department_delegated":
            deliverable = (a.get("deliverable") or "").strip()
            if len(deliverable) > 60:
                return deliverable[:12000]
            if a.get("outcome") == "awaiting_connection":
                provs = ", ".join(
                    (p or "").replace("_", " ")
                    for p in (a.get("connect_providers") or [])
                ) or "Google Slides"
                agent = (a.get("agent") or "the specialist").replace("_", " ")
                return (
                    f"I handed this to {agent}. Connect {provs} below first - "
                    "then I'll build the slides and drop the link here."
                )
            if deliverable:
                return deliverable
        if a.get("type") == "connect_tool_suggestion":
            prov = (a.get("provider") or "tool").replace("_", " ")
            reason = (a.get("reason") or "").strip()
            base = f"Connect {prov} below to continue."
            return f"{base} {reason}".strip() if reason else base
        if a.get("type") == "integration_checked" and a.get("connected") is False:
            prov = (a.get("provider") or "tool").replace("_", " ")
            return (
                f"{prov.title()} isn't connected yet - use the Connect button below, "
                "then I'll build your slides."
            )
    return ""
