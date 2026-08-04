"""Structured hire-terms form shown in chat (buttons + fields).

Soft free-text asks were ignored; the form is the owner speaking - values are
recorded via /chat/hire-terms-intake, then sourcing can proceed.
"""

from __future__ import annotations

# Shown as the hire-track choice chips on Alex's ask_hire_track turn.
HIRE_TRACK_OPTIONS = ["Human", "Native AI agent", "Paid external agent"]

# Fields for the post-track human-hire form. required=True → must fill before Go.
HIRE_TERM_FIELDS: list[dict] = [
    {
        "key": "location",
        "label": "Location / remote policy",
        "required": True,
        "type": "text",
        "placeholder": "e.g. Remote India, Bangalore, US East",
    },
    {
        "key": "comp_band",
        "label": "Compensation / budget",
        "required": True,
        "type": "text",
        "placeholder": "e.g. 8–12 LPA, $70–90k, or TBD — research market",
    },
    {
        "key": "work_arrangement",
        "label": "Work arrangement",
        "required": False,
        "type": "choice",
        "options": ["Remote", "Hybrid", "On-site"],
    },
    {
        "key": "employment_type",
        "label": "Employment type",
        "required": False,
        "type": "choice",
        "options": ["Full-time", "Part-time", "Contract"],
    },
    {
        "key": "seniority",
        "label": "Seniority",
        "required": False,
        "type": "choice",
        "options": ["Junior", "Mid", "Senior", "Lead"],
    },
    {
        "key": "headcount",
        "label": "Headcount",
        "required": False,
        "type": "number",
        "placeholder": "1",
    },
    {
        "key": "start_date",
        "label": "Start timeline",
        "required": False,
        "type": "text",
        "placeholder": "e.g. ASAP, in 30 days, Q3",
    },
    {
        "key": "timezone",
        "label": "Time zone overlap",
        "required": False,
        "type": "text",
        "placeholder": "e.g. IST, overlap with EST mornings",
    },
    {
        "key": "notes",
        "label": "Anything else",
        "required": False,
        "type": "text",
        "placeholder": "Must-haves, visa, benefits to mention…",
    },
]


def hire_terms_intake_action(requisition_id: str, title: str) -> dict:
    """SSE/action payload the chat UI renders as a form card."""
    return {
        "type": "hire_terms_intake",
        "requisition_id": requisition_id,
        "title": title,
        "name": f"Hiring details — {title}",
        "description": (
            "Fill these in so we can post the role without inventing salary or location. "
            "Required fields are marked *"
        ),
        "missing_fields": list(HIRE_TERM_FIELDS),
        "input_specs": list(HIRE_TERM_FIELDS),
        "inputs_partial": {},
    }


def hire_track_clarification(question: str | None = None) -> dict:
    return {
        "type": "needs_clarification",
        "question": question or (
            "Should this be a human, a native AI agent, or a paid external agent?"
        ),
        "options": list(HIRE_TRACK_OPTIONS),
    }
