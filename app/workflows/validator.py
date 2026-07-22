"""Validate LLM- or template-generated workflow definitions before save/run."""

from __future__ import annotations

from app.workflows.types import (
    STEP_AGENT, STEP_APPROVAL, STEP_PARALLEL, STEP_DISCUSSION, STEP_REVIEW, STEP_HUMAN_TASK,
    STEP_SPLIT_TASK,
)

# Roles with specialised agent classes (registry.py). Unknown roles fall back to EmployeeAgent.
KNOWN_ROLES = frozenset({
    "marketing_director",
    "research_analyst",
    "campaign_manager",
    "meta_ads_manager",
    "google_ads_manager",
    "seo_specialist",
    "content_writer",
    "brand_voice_specialist",
    "email_marketing_manager",
    "account_manager",
    "social_media_manager",
    "social_manager",  # alias used by intent router
    "creative_designer",
    "presentation_specialist",
    # Sales department
    "sales_director",
    "sales_development_rep",
    "outreach_specialist",
    "account_executive",
    "sales_analyst",
})

ROLE_ALIASES = {
    "social_manager": "social_media_manager",
    "writer": "content_writer",
    "designer": "creative_designer",
    "director": "marketing_director",
    "sdr": "sales_development_rep",
    "ae": "account_executive",
}

STEP_KINDS = frozenset({
    STEP_AGENT, STEP_PARALLEL, STEP_APPROVAL, STEP_DISCUSSION, STEP_REVIEW, STEP_HUMAN_TASK,
    STEP_SPLIT_TASK,
})


def normalize_role(role: str | None) -> str | None:
    if not role:
        return None
    r = role.strip().lower().replace("-", "_").replace(" ", "_")
    return ROLE_ALIASES.get(r, r)


def validate_workflow_seed(seed: dict) -> tuple[dict | None, list[str]]:
    """Return (cleaned_seed, errors). cleaned_seed is None when invalid."""
    errors: list[str] = []
    if not isinstance(seed, dict):
        return None, ["definition must be an object"]

    slug = (seed.get("slug") or "").strip()
    name = (seed.get("name") or "").strip()
    if not slug:
        errors.append("missing slug")
    if not name:
        errors.append("missing name")

    inputs = seed.get("inputs") or []
    if not isinstance(inputs, list):
        errors.append("inputs must be a list")
        inputs = []

    steps = seed.get("steps") or []
    if not isinstance(steps, list) or not steps:
        errors.append("at least one step required")
        steps = []

    seen_ids: set[str] = set()
    cleaned_steps: list[dict] = []
    # step id -> department NAME override (cross-department workflows: a step can
    # run in another installed department, e.g. marketing output hands off to Sales).
    dept_overrides: dict[str, str] = {}

    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"step {i} must be an object")
            continue
        kind = (step.get("kind") or STEP_AGENT).strip().lower()
        if kind not in STEP_KINDS:
            errors.append(f"step {i}: unknown kind '{kind}'")
            continue
        sid = (step.get("id") or f"step_{i}").strip()
        if sid in seen_ids:
            errors.append(f"duplicate step id '{sid}'")
        seen_ids.add(sid)
        if (step.get("department") or "").strip():
            dept_overrides[sid] = str(step["department"]).strip()

        if kind == STEP_AGENT:
            role = normalize_role(step.get("role"))
            if not role:
                errors.append(f"step '{sid}': missing role")
            elif role not in KNOWN_ROLES:
                errors.append(f"step '{sid}': unknown role '{role}'")
            task = (step.get("task") or "").strip()
            if not task:
                errors.append(f"step '{sid}': missing task")
            cleaned = {
                "id": sid,
                "kind": STEP_AGENT,
                "role": role,
                "task": task,
            }
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

        elif kind == STEP_APPROVAL:
            title = (step.get("title") or "Approval required").strip()
            cleaned = {
                "id": sid,
                "kind": STEP_APPROVAL,
                "title": title,
                "approval_type": step.get("approval_type") or "workflow_gate",
                "risk_level": step.get("risk_level") or "high",
            }
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

        elif kind == STEP_HUMAN_TASK:
            task = (step.get("task") or step.get("title") or "").strip()
            if not task:
                errors.append(f"step '{sid}': human_task needs a task/title")
            cleaned = {
                "id": sid,
                "kind": STEP_HUMAN_TASK,
                "task": task,
            }
            # assigned_to is intentionally omitted here - chosen at run time by
            # whoever is running/approving the workflow, from real department members.
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

        elif kind == STEP_SPLIT_TASK:
            task = (step.get("task") or step.get("title") or "").strip()
            if not task:
                errors.append(f"step '{sid}': split_task needs a task/title")
            cleaned = {
                "id": sid,
                "kind": STEP_SPLIT_TASK,
                "task": task,
            }
            # Who does which share (AI persona vs a real teammate, and how much
            # each) is decided at run time from a preceding step's own output
            # (e.g. "Split: Blake: 5, Jordan: 5") - not authored in the template.
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

        elif kind == STEP_DISCUSSION:
            question = (step.get("question") or step.get("task") or "").strip()
            if not question:
                errors.append(f"step '{sid}': discussion needs a question")
            raw_parts = step.get("participants") or step.get("roles") or []
            participants = [normalize_role(r) for r in raw_parts if normalize_role(r)]
            participants = [r for r in participants if r in KNOWN_ROLES]
            if len(participants) < 2:
                errors.append(f"step '{sid}': discussion needs >=2 valid participants")
            lead = normalize_role(step.get("lead")) or (participants[0] if participants else None)
            if lead and lead not in KNOWN_ROLES:
                errors.append(f"step '{sid}': unknown lead role '{lead}'")
            cleaned = {
                "id": sid,
                "kind": STEP_DISCUSSION,
                "question": question,
                "participants": participants,
                "lead": lead,
            }
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

        elif kind == STEP_REVIEW:
            role = normalize_role(step.get("role"))
            reviewer = normalize_role(step.get("reviewer"))
            task = (step.get("task") or "").strip()
            if not role or role not in KNOWN_ROLES:
                errors.append(f"step '{sid}': review missing/unknown worker role")
            if not reviewer or reviewer not in KNOWN_ROLES:
                errors.append(f"step '{sid}': review missing/unknown reviewer role")
            if not task:
                errors.append(f"step '{sid}': review missing task")
            try:
                rounds = int(step.get("rounds") or 1)
            except (TypeError, ValueError):
                rounds = 1
            rounds = max(1, min(2, rounds))
            cleaned = {
                "id": sid,
                "kind": STEP_REVIEW,
                "role": role,
                "reviewer": reviewer,
                "task": task,
                "rounds": rounds,
            }
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

        elif kind == STEP_PARALLEL:
            branches = step.get("branches") or []
            if not isinstance(branches, list) or not branches:
                errors.append(f"step '{sid}': parallel needs branches")
                continue
            clean_branches: list[dict] = []
            for j, br in enumerate(branches):
                if not isinstance(br, dict):
                    continue
                bid = (br.get("id") or f"{sid}_b{j}").strip()
                role = normalize_role(br.get("role"))
                task = (br.get("task") or "").strip()
                if not role or role not in KNOWN_ROLES:
                    errors.append(f"parallel '{sid}' branch {j}: invalid role")
                    continue
                if not task:
                    errors.append(f"parallel '{sid}' branch {j}: missing task")
                    continue
                clean_branches.append({"id": bid, "role": role, "task": task})
            if not clean_branches:
                errors.append(f"step '{sid}': no valid parallel branches")
                continue
            cleaned = {"id": sid, "kind": STEP_PARALLEL, "branches": clean_branches}
            if step.get("depends_on"):
                cleaned["depends_on"] = list(step["depends_on"])
            if step.get("phase"):
                cleaned["phase"] = str(step["phase"]).strip()
            cleaned_steps.append(cleaned)

    # Dependency sanity - warn-only for unknown refs, strip invalid
    for step in cleaned_steps:
        deps = step.get("depends_on") or []
        step["depends_on"] = [d for d in deps if d in seen_ids]
        dept = dept_overrides.get(step["id"])
        if dept:
            step["department"] = dept

    if not any(s["kind"] == STEP_APPROVAL for s in cleaned_steps):
        errors.append("workflow needs at least one approval step (human sign-off)")

    if errors:
        return None, errors

    cleaned = {
        "slug": slug,
        "name": name,
        "description": (seed.get("description") or "").strip(),
        "version": int(seed.get("version") or 1),
        "inputs": inputs,
        "steps": cleaned_steps,
    }
    return cleaned, []
