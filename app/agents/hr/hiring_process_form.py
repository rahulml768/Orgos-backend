"""The step where the owner says how their company actually hires.

It sits between the hiring-details form and the job post, and that position is the whole
point. Before it, the role is a set of terms; after it, the role is advertised, applications
arrive, and every one of them enters a pipeline. Asking about the process afterwards means
asking someone to redesign a pipeline that already has people standing in it.

Like the terms form, this is a CARD rather than a free-text question. A process is a list
of steps in an order, and every attempt to collect one in prose ends the same way: the
model writes a plausible process, the owner says "yeah fine", and nobody can tell later
which parts they actually chose.
"""

from __future__ import annotations

from app.services.hiring.automation import action_catalog
from app.services.hiring.process import (
    CONFIGURABLE_STAGES, INTERVIEW_MODES, STEP_OWNER_TYPES,
)

#: What each spine stage means in the owner's terms. The form shows these next to the
#: stage picker, because "which canonical stage does your take-home belong to" is a
#: question about our data model, and this is the same question asked about their hiring.
STAGE_LABELS: list[dict] = [
    {"stage": "sourced", "label": "Sourcing / applications",
     "hint": "finding or receiving people"},
    {"stage": "screened", "label": "Screening",
     "hint": "deciding who is worth assessing"},
    {"stage": "interviewed", "label": "Assessment",
     "hint": "interviews, take-homes, live tests - anything that judges the person"},
    {"stage": "offer", "label": "Decision / offer",
     "hint": "the decision and what it takes to make it"},
    {"stage": "onboarded", "label": "Onboarding",
     "hint": "after they say yes"},
]


def hiring_process_intake_action(
    requisition_id: str,
    title: str,
    *,
    steps: list,
    source: str = "spine",
    process_name: str = "",
    saved_process_id: str | None = None,
) -> dict:
    """SSE/action payload the chat UI renders as the step editor."""
    if source == "saved":
        description = ("This is the process you saved last time. Change it for this role, "
                       "or confirm it as is.")
    elif source == "model":
        description = ("A draft process for this role - add, remove or rename steps so it "
                       "matches how you actually hire. The job goes live after this.")
    else:
        description = ("Set the steps you run candidates through. Add your own rounds - "
                       "take-home, panel, founder call - and say what each one is for.")

    return {
        "type": "hiring_process_intake",
        "requisition_id": requisition_id,
        "title": title,
        "name": f"How you hire — {title}",
        "description": description,
        "source": source,
        "process_name": process_name or "Our hiring process",
        "saved_process_id": saved_process_id,
        "steps": list(steps or []),
        "stages": list(STAGE_LABELS),
        "stage_options": list(CONFIGURABLE_STAGES),
        "interview_modes": list(INTERVIEW_MODES),
        "owner_options": list(STEP_OWNER_TYPES),
        # What a step can be made to DO. Offered from the same allowlist the validator
        # enforces, so the form cannot present an action that would be refused on save.
        "actions": action_catalog(),
        "save_as_default_label": "Use this as our default process for future roles",
    }
