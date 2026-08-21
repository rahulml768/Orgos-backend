"""
Pre-flight integration gate for workflow runs - the same check a delegated
task gets before Alex hands work to a team.

Before a run starts we ask the LLM which external platforms the workflow's
steps will ACTUALLY publish/send/advertise on (drafting alone needs nothing),
then verify each one is connected. Missing platforms block the start with a
clear "connect X first" message instead of the run failing halfway through.
LLM-first (understands intent, typos, other languages); the keyword fallback
only runs if the LLM call itself fails.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger
from app.services.integrations.integration_gate import (
    PUBLISH_PLATFORMS,
    ROLE_DEFAULT_PLATFORMS,
    detect_platforms_keyword,
    platform_label,
)
from app.utils.provider_utils import is_provider_connected

log = get_logger(__name__)


class WorkflowIntegrationsMissing(ValueError):
    """A workflow needs platforms that aren't connected yet - don't start it."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        labels = ", ".join(platform_label(p) for p in missing)
        one = len(missing) == 1
        super().__init__(
            f"{labels} {'is' if one else 'are'} not connected yet. "
            f"Connect {'it' if one else 'them'} in Integrations, then start this "
            f"workflow again - the team can't publish without "
            f"{'it' if one else 'them'}."
        )


def _workflow_text(template: dict, inputs: dict | None) -> str:
    """Flatten the workflow into one text blob the LLM can reason about."""
    definition = template.get("definition") or {}
    parts = [
        str(template.get("name") or ""),
        str(definition.get("description") or template.get("description") or ""),
    ]
    for step in definition.get("steps") or []:
        units = [step, *(step.get("branches") or [])]
        for unit in units:
            role = str(unit.get("role") or "")
            task = str(unit.get("task") or unit.get("question") or "")
            if role or task:
                parts.append(f"{role}: {task}".strip(": "))
    for v in (inputs or {}).values():
        if isinstance(v, str) and v.strip():
            parts.append(v)
    return "\n".join(p for p in parts if p)[:4000]


def _llm_publish_platforms(text: str) -> list[str] | None:
    """Which platforms the workflow's OUTCOME depends on. None = LLM failed.

    Deliberately judged on the workflow's PURPOSE, not on whether some step
    literally posts. Templates often end at a human approval gate with the launch
    implied after it ('Google Ads Setup' → brief → creatives → 'Approve Google
    ads') - no step publishes, yet the user approving fully expects ads to go
    live. Running 3 minutes of agent work and presenting an 'Approve Google ads'
    button when Google Ads isn't even connected is exactly the dead-end this
    gate exists to prevent."""
    catalog = "\n".join(f"- {slug}: {desc}" for slug, desc in PUBLISH_PLATFORMS.items())
    system = (
        "You review a workflow an AI team is about to run. Identify the external "
        "platforms the workflow's OUTCOME is built for - where its deliverables are "
        "meant to go live or be executed (ads launched, posts published, emails "
        "sent, data synced), whether a step does it directly OR the user's approval "
        "at the end is what triggers it. A workflow named after a platform, or whose "
        "deliverables are ad campaigns/posts/sends for a specific platform, needs "
        "that platform. Understand intent even with typos or other languages.\n\n"
        f"Platforms (use these EXACT slugs):\n{catalog}\n\n"
        "Workflows that only research, audit, write internal documents or general "
        "strategy - with no specific platform their output must land on - need NONE.\n"
        'Return ONLY JSON: {"publish": ["slug", ...]}'
    )
    try:
        from app.agents.base import llm

        resp = llm(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            None,
            0,
            max_tokens=150,
        )
        raw = (resp.choices[0].message.content or "").strip()
        raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not a dict")
        return [s for s in (data.get("publish") or []) if s in PUBLISH_PLATFORMS]
    except Exception as e:
        log.warning(f"workflow preflight LLM failed, using keyword fallback: {e}")
        return None


def _keyword_publish_platforms(template: dict, text: str) -> list[str]:
    """Fallback only: platform keywords in the text + role defaults for ad/send roles."""
    needed = set(detect_platforms_keyword(text))
    definition = template.get("definition") or {}
    for step in definition.get("steps") or []:
        for unit in [step, *(step.get("branches") or [])]:
            role = str(unit.get("role") or "").lower()
            needed.update(ROLE_DEFAULT_PLATFORMS.get(role, []))
    return sorted(p for p in needed if p in PUBLISH_PLATFORMS)


def missing_integrations_for_workflow(
    repo,
    company_id: str,
    template: dict,
    inputs: dict | None = None,
) -> list[str]:
    """Platforms this workflow needs connected but that aren't. Empty = safe to start."""
    text = _workflow_text(template, inputs)
    if not text.strip():
        return []
    needed = _llm_publish_platforms(text)
    if needed is None:
        needed = _keyword_publish_platforms(template, text)
    return [p for p in needed if not is_provider_connected(repo, company_id, p)]
