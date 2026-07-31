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

    # Work ran but produced no text to show. The caller's last resort is a greeting, and a
    # greeting after five specialists have just finished tells the founder their request was
    # never heard - the one thing that certainly did not happen. Say what ran instead: it is
    # true, and the files are on the message either way.
    return _ran_but_said_nothing(actions)


_WORK_TYPES = (
    "department_delegated", "cross_department_coordinated", "workflow_started",
    "site_audit", "seo_audit_deep_dive", "deliverable_created", "research_done",
)


def _ran_but_said_nothing(actions: list[dict]) -> str:
    work = [a for a in (actions or []) if a.get("type") in _WORK_TYPES]
    if not work:
        return ""
    who = sorted({(a.get("agent") or a.get("department") or "").strip()
                  for a in work if a.get("agent") or a.get("department")})
    files = sorted({f.get("name") for a in work for f in (a.get("files") or [])
                    if f.get("name")})
    lead = (f"{', '.join(who)} finished this" if who else "The team finished this")
    if files:
        return (f"{lead}, but the write-up came back empty - the files are attached below "
                f"and are unaffected: {', '.join(files[:6])}. Ask me to summarise them, or "
                f"re-run to get the written answer.")
    return (f"{lead}, but nothing came back to show for it. That is a failure on my side, "
            f"not an empty result - please re-run it.")
