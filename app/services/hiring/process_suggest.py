"""A first draft of the steps for THIS role, for the owner to edit.

The form has to open with something in it. An empty step list asks the owner to design a
hiring process from nothing while they are in the middle of opening one job, and what
comes back is either abandonment or whatever the first two boxes suggested.

Where that draft comes from, in order:

  1. **The process they already saved.** A company that has hired before has answered this;
     asking again is not thoroughness, it is amnesia. This is the common case after the
     first role, and it is why the form is a confirmation rather than an exercise.
  2. **A proposal for this specific role.** A model reads the title, the mission and the
     track, and proposes the fewest steps that would actually tell you whether someone can
     do THIS job - a support role and a staff engineer do not deserve the same rounds.
  3. **The spine, in plain words.** When there is no model available, the fallback names
     the canonical stages themselves rather than inventing a company's process. It is
     honest about being a skeleton, and it is the one thing here that cannot be wrong.

Nothing in this module decides anything. Whatever it returns is shown as an editable draft
the owner confirms, changes, or throws away.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger
from app.services.hiring.process import CONFIGURABLE_STAGES, INTERVIEW_MODES, normalize_steps

log = get_logger(__name__)


def suggest_steps(req: dict, *, terms: dict | None = None) -> tuple[list, str]:
    """Return (steps, source) where source is 'model' or 'spine'."""
    steps = _model_steps(req, terms or {})
    if steps:
        return steps, "model"
    return spine_starter_steps(req), "spine"


def spine_starter_steps(req: dict) -> list:
    """The canonical stages, written out as steps. A skeleton, not a company's process."""
    plain = {
        "screened": "Application review",
        "interviewed": "Interview",
        "offer": "Offer",
    }
    track = (req or {}).get("hire_type")
    stages = ["screened", "interviewed", "offer"]
    if track == "paid_external_agent":
        # There is no résumé to read and no offer to negotiate with a vendor's agent; what
        # there is, is a test against the live endpoint, which is an interview by any
        # honest reading of the word.
        stages = ["screened", "interviewed"]
        plain = {"screened": "Vendor and pricing review", "interviewed": "Live test"}
    return normalize_steps([
        {"name": plain[s], "stage": s, "owner": "human", "required": True}
        for s in stages
    ])["steps"]


def _model_steps(req: dict, terms: dict) -> list:
    """Ask for a process shaped by this role, and take it only if it is well-formed."""
    title = (req or {}).get("title") or "the role"
    spec = (req or {}).get("role_spec") or {}
    mission = (spec.get("mission") or "").strip()
    must = ", ".join((spec.get("must_haves") or [])[:8])
    track = (req or {}).get("hire_type") or "human"
    where = (terms.get("location") or (req or {}).get("location") or "").strip()
    seniority = (terms.get("seniority") or "").strip()

    system = (
        "You design hiring processes. Propose the steps THIS company should run for THIS "
        "role - not a generic template, and not the longest process you can justify.\n\n"
        "Principles:\n"
        "- The right number of steps is the fewest that would genuinely tell someone "
        "whether this person can do this job. A role with a visible craft can often be "
        "decided on one work sample; a role with authority over people or money usually "
        "cannot.\n"
        "- Every step must earn its place by answering a question no earlier step answered. "
        "If two steps would find out the same thing, propose one.\n"
        "- Weight the process to the actual risk of the role, not to its title.\n"
        "- Say what each interview round is FOR in `focus` - the thing it exists to find "
        "out - so a panel knows why they are in the room.\n"
        "- Invent nothing about the company: no named interviewers, no tools they have not "
        "mentioned, no salary, no location.\n\n"
        f"Each step must declare one stage from: {', '.join(CONFIGURABLE_STAGES)}. "
        "Steps run in the order given and must not go backwards through those stages. "
        "Several steps may share a stage - three interview rounds are three steps on "
        "'interviewed'.\n\n"
        "Return ONLY JSON: {\"steps\": [{\"name\": str, \"stage\": str, "
        "\"owner\": \"ai\"|\"human\"|\"hybrid\", \"required\": bool, "
        "\"interview\": {\"mode\": str, \"duration_minutes\": int, \"focus\": str}}]} "
        f"- `interview` only on steps whose stage is 'interviewed'; mode is one of "
        f"{', '.join(INTERVIEW_MODES)} or your own words if none fit."
    )
    user = "\n".join(p for p in [
        f"Role: {title}",
        f"Hire track: {track}",
        f"Mission: {mission}" if mission else "",
        f"Must-haves: {must}" if must else "",
        f"Seniority: {seniority}" if seniority else "",
        f"Location / arrangement: {where}" if where else "",
    ] if p)

    try:
        from app.agents.ceo.agent import _llm_call, _use_primary_provider

        resp = _llm_call(
            _use_primary_provider(), grok_fast=True,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            temperature=0.2, max_tokens=900,
        )
        raw = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        log.warning(f"hiring process suggestion failed: {e}")
        return []

    raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(match.group(0) if match else raw)
    except (json.JSONDecodeError, AttributeError, TypeError):
        log.warning("hiring process suggestion was not JSON")
        return []
    if not isinstance(data, dict):
        return []
    # normalize_steps is the same gate the owner's own submission goes through - a
    # proposal that cannot survive it is not shown, rather than shown and rejected on save.
    return normalize_steps(data.get("steps"))["steps"]
