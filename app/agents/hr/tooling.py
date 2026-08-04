"""Compact tool-schema helpers for HR specialists.

Keeps registration declarative; capability text stays short - stage rules live in
Python handlers and tool-result instructions.
"""

from __future__ import annotations

from app.agents.base import tool


def prop(typ: str, desc: str = "", **extra) -> dict:
    out: dict = {"type": typ, **extra}
    if desc:
        out["description"] = desc
    return out


def hr_tool(name: str, desc: str, props: dict | None = None,
            required: list[str] | None = None) -> dict:
    return tool(name, desc, props or {}, required)


def tools(*specs: dict) -> list:
    return list(specs)


SHARED_READ = tools(
    hr_tool(
        "list_requisitions",
        "List company requisitions; optional status filter.",
        {"status": prop("string", "e.g. open, screening, offer")},
    ),
    hr_tool(
        "view_pipeline",
        "Candidates for a requisition grouped by stage.",
        {"requisition_id": prop("string")},
        ["requisition_id"],
    ),
)
