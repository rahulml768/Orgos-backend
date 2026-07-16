"""
Workflow phases — group steps into user-visible execution stages.

Phases power:
  • Plan card (grouped steps before approval)
  • Live run progress (pending → running → done per phase)
  • Agent graph overlay (current phase)

Steps may set an explicit ``phase`` id; otherwise we infer from role/task.
"""

from __future__ import annotations

from app.workflows.types import (
    STEP_AGENT, STEP_APPROVAL, STEP_PARALLEL, STEP_DISCUSSION, STEP_REVIEW,
    STEP_DONE, STEP_RUNNING, STEP_WAITING,
)
from app.workflows.validator import normalize_role

# Canonical phase ids (stable across templates)
PHASE_PLAN = "plan"
PHASE_RESEARCH = "research"
PHASE_STRATEGY = "strategy"
PHASE_CREATE = "create"
PHASE_DISTRIBUTE = "distribute"
PHASE_ADVERTISE = "advertise"
PHASE_REVIEW = "review"
PHASE_WRAP_UP = "wrap_up"

PHASE_LABELS: dict[str, str] = {
    PHASE_PLAN: "Plan & brief",
    PHASE_RESEARCH: "Research",
    PHASE_STRATEGY: "Strategy & planning",
    PHASE_CREATE: "Create content & visuals",
    PHASE_DISTRIBUTE: "Publish & distribute",
    PHASE_ADVERTISE: "Paid advertising",
    PHASE_REVIEW: "Your review",
    PHASE_WRAP_UP: "Final delivery",
}

_CREATE_ROLES = frozenset({
    "content_writer", "creative_designer", "brand_voice_specialist", "seo_specialist",
})
_DISTRIBUTE_ROLES = frozenset({
    "social_media_manager", "social_manager", "email_marketing_manager", "email_ops",
})
_AD_ROLES = frozenset({
    "meta_ads_manager", "google_ads_manager", "linkedin_ads_manager",
})
_WRAP_KEYWORDS = ("report", "synthes", "summary", "readiness", "wrap", "deliver", "final")


def phase_label(phase_id: str) -> str:
    return PHASE_LABELS.get(phase_id, phase_id.replace("_", " ").title())


def infer_phase_for_role(role: str | None, task: str = "") -> str:
    """Map agent role (+ optional task text) → canonical phase id."""
    r = normalize_role(role) or ""
    task_l = (task or "").lower()

    if r == "research_analyst":
        return PHASE_RESEARCH
    if r == "campaign_manager":
        return PHASE_STRATEGY
    if r in _CREATE_ROLES:
        return PHASE_CREATE
    if r in _DISTRIBUTE_ROLES:
        return PHASE_DISTRIBUTE
    if r in _AD_ROLES:
        return PHASE_ADVERTISE
    if r == "marketing_director":
        if any(k in task_l for k in _WRAP_KEYWORDS):
            return PHASE_WRAP_UP
        return PHASE_PLAN
    if r == "account_manager":
        return PHASE_STRATEGY
    # Sales department
    if r in ("sales_development_rep", "sales_analyst"):
        return PHASE_RESEARCH
    if r == "sales_director":
        if any(k in task_l for k in _WRAP_KEYWORDS):
            return PHASE_WRAP_UP
        return PHASE_PLAN
    # outreach_specialist / account_executive produce deliverables → create (default)
    return PHASE_CREATE


def _all_step_ids(step: dict) -> list[str]:
    """Top-level step id plus parallel branch ids (branches get their own state keys)."""
    ids: list[str] = []
    sid = (step.get("id") or "").strip()
    if sid:
        ids.append(sid)
    if (step.get("kind") or STEP_AGENT) == STEP_PARALLEL:
        for br in step.get("branches") or []:
            bid = (br.get("id") or br.get("role") or "").strip()
            if bid and bid not in ids:
                ids.append(bid)
    return ids


def derive_phases(steps: list[dict]) -> list[dict]:
    """
    Build ordered phase definitions from workflow steps.
    Returns [{id, name, step_ids, order}, ...].
    """
    if not steps:
        return []

    phases: list[dict] = []
    current: dict | None = None

    for step in steps:
        kind = (step.get("kind") or STEP_AGENT).strip().lower()

        if kind == STEP_APPROVAL:
            if current:
                phases.append(_finalize_phase(current, len(phases)))
                current = None
            pid = (step.get("phase") or PHASE_REVIEW).strip()
            phases.append({
                "id": pid if pid != PHASE_REVIEW else f"{PHASE_REVIEW}_{step.get('id', len(phases))}",
                "name": phase_label(pid),
                "step_ids": _all_step_ids(step),
                "order": len(phases),
                "kind": "review",
            })
            continue

        explicit = (step.get("phase") or "").strip()
        if explicit:
            pid = explicit
        elif kind == STEP_PARALLEL:
            branches = step.get("branches") or []
            first = branches[0] if branches else {}
            pid = infer_phase_for_role(first.get("role"), first.get("task") or "")
        elif kind == STEP_DISCUSSION:
            # A roundtable belongs to the phase of whoever leads it (usually strategy/plan).
            pid = infer_phase_for_role(step.get("lead"), step.get("question") or "")
        else:
            # agent + review both carry a worker `role`.
            pid = infer_phase_for_role(step.get("role"), step.get("task") or "")

        ids = _all_step_ids(step)
        if current and current["id"] == pid:
            for i in ids:
                if i not in current["step_ids"]:
                    current["step_ids"].append(i)
        else:
            if current:
                phases.append(_finalize_phase(current, len(phases)))
            current = {"id": pid, "name": phase_label(pid), "step_ids": list(ids), "kind": "work"}

    if current:
        phases.append(_finalize_phase(current, len(phases)))
    return phases


def _finalize_phase(raw: dict, order: int) -> dict:
    return {
        "id": raw["id"],
        "name": raw["name"],
        "step_ids": raw["step_ids"],
        "order": order,
        "kind": raw.get("kind") or "work",
    }


def _step_status(step_id: str, steps_state: dict, *, top_level_running_id: str | None) -> str:
    info = steps_state.get(step_id) or {}
    st = info.get("status")
    if st == STEP_DONE:
        return "done"
    if st == STEP_RUNNING:
        return "running"
    if st in (STEP_WAITING, "waiting_approval"):
        return "waiting"
    if st == "failed":
        return "failed"
    if top_level_running_id and step_id == top_level_running_id:
        return "running"
    return "pending"


def _phase_status(
    phase: dict,
    steps_state: dict,
    *,
    current_step_id: str | None,
    run_status: str,
    pending_step_id: str | None,
) -> str:
    ids = phase.get("step_ids") or []
    if not ids:
        return "pending"

    statuses = [
        _step_status(sid, steps_state, top_level_running_id=current_step_id)
        for sid in ids
    ]

    if phase.get("kind") == "review":
        if pending_step_id and pending_step_id in ids:
            return "waiting"
        if all(s == "done" for s in statuses):
            return "done"
        if any(s == "running" for s in statuses):
            return "running"
        if run_status == "waiting_approval" and any(sid == pending_step_id for sid in ids):
            return "waiting"

    if all(s == "done" for s in statuses):
        return "done"
    if any(s in ("running", "waiting") for s in statuses):
        return "running" if any(s == "running" for s in statuses) else "waiting"
    if current_step_id and current_step_id in ids:
        return "running"

    # Phase partially done when some branch ids done but parent parallel step still running
    done_count = sum(1 for s in statuses if s == "done")
    if done_count > 0:
        return "running"

    # Mark phases before current index as done heuristically handled via step state
    return "pending"


def build_phases_for_plan(
    steps: list[dict],
    steps_ui: list[dict],
    role_names: dict[str, str],
) -> list[dict]:
    """Phases for the pre-approval plan card (all pending)."""
    phase_defs = derive_phases(steps)

    out: list[dict] = []
    for ph in phase_defs:
        phase_ids = set(ph["step_ids"])
        nested: list[dict] = []
        seen: set[str] = set()
        for s in steps_ui:
            sid = s.get("id") or ""
            pg = s.get("parallel_group")
            if sid in phase_ids or (pg and pg in phase_ids):
                if sid in seen:
                    continue
                seen.add(sid)
                nested.append({**s, "status": "pending"})
        out.append({
            "id": ph["id"],
            "name": ph["name"],
            "kind": ph.get("kind") or "work",
            "order": ph["order"],
            "status": "pending",
            "steps": nested,
            "step_ids": ph["step_ids"],
        })
    return out


def build_phases_for_run(
    steps: list[dict],
    *,
    steps_state: dict,
    current_step_index: int,
    current_step_id: str | None,
    run_status: str,
    pending_step_id: str | None,
    role_names: dict[str, str],
    discussions: dict | None = None,
    reviews: dict | None = None,
    inputs: dict | None = None,
) -> list[dict]:
    """Phases with live status for an active/completed workflow run.

    `discussions` / `reviews` (from run state) attach the full collaboration
    transcript to each discussion/review step so the UI can show who proposed
    what, who reviewed what, and which approach was followed."""
    discussions = discussions or {}
    reviews = reviews or {}
    from app.workflows.renderer import render_template
    _render_state = {"steps": steps_state, "context": {}}

    def _fill(text: str) -> str:
        return render_template(text or "", inputs or {}, _render_state)

    phase_defs = derive_phases(steps)
    step_by_id: dict[str, dict] = {}
    for s in steps:
        sid = s.get("id")
        if sid:
            step_by_id[sid] = s
        if (s.get("kind") or STEP_AGENT) == STEP_PARALLEL:
            for br in s.get("branches") or []:
                bid = br.get("id")
                if bid:
                    step_by_id[bid] = {**br, "kind": STEP_AGENT}

    out: list[dict] = []

    for ph in phase_defs:
        nested: list[dict] = []
        for sid in ph["step_ids"]:
            info = steps_state.get(sid) or {}
            defn = step_by_id.get(sid) or {}
            kind = defn.get("kind") or info.get("kind") or STEP_AGENT
            role = info.get("role") or defn.get("role") or ""
            timing = {
                "started_at": info.get("started_at"),
                "duration_ms": info.get("duration_ms"),
            }
            if kind == STEP_APPROVAL:
                nested.append({
                    "id": sid,
                    "kind": "approval",
                    "title": _fill(defn.get("title") or info.get("title") or "Your approval"),
                    "status": _step_status(sid, steps_state, top_level_running_id=current_step_id),
                    **timing,
                })
            elif kind == STEP_DISCUSSION:
                parts = defn.get("participants") or []
                lead = defn.get("lead")
                d = discussions.get(sid) or {}
                proposals = [
                    {"agent": name, "proposal": text}
                    for name, text in (d.get("proposals") or {}).items()
                ]
                nested.append({
                    "id": sid,
                    "kind": "discussion",
                    "title": "Team discussion",
                    "participants": [role_names.get(r, r.replace("_", " ").title()) for r in parts],
                    "lead": role_names.get(lead, (lead or "").replace("_", " ").title()),
                    "task_preview": _fill(defn.get("question") or "")[:160] or None,
                    "status": _step_status(sid, steps_state, top_level_running_id=current_step_id),
                    "summary": (info.get("summary") or info.get("output") or "")[:200] or None,
                    # full transcript for the UI (empty until the step runs)
                    "collaboration": {
                        "question": d.get("question"),
                        "proposals": proposals,
                        "decided_by": d.get("lead"),
                        "decision": d.get("decision"),
                    } if d else None,
                    **timing,
                })
            elif kind == STEP_REVIEW:
                reviewer = defn.get("reviewer")
                rv = reviews.get(sid) or {}
                critiques = [
                    {"round": i + 1, "feedback": c}
                    for i, c in enumerate(rv.get("critiques") or [])
                ]
                nested.append({
                    "id": sid,
                    "kind": "review",
                    "role": role,
                    "agent_name": info.get("agent") or role_names.get(role, role.replace("_", " ").title()),
                    "reviewer": role_names.get(reviewer, (reviewer or "").replace("_", " ").title()),
                    "task_preview": _fill(defn.get("task") or "")[:160] or None,
                    "status": _step_status(sid, steps_state, top_level_running_id=current_step_id),
                    "summary": (info.get("summary") or info.get("output") or "")[:200] or None,
                    # who reviewed, every round of feedback, and the final accepted work
                    "collaboration": {
                        "worker": rv.get("worker"),
                        "reviewer": rv.get("reviewer"),
                        "rounds": rv.get("rounds"),
                        "critiques": critiques,
                        "final_output": (info.get("output") or "") or None,
                    } if rv else None,
                    **timing,
                })
            else:
                nested.append({
                    "id": sid,
                    "kind": "agent",
                    "role": role,
                    "agent_name": info.get("agent") or role_names.get(role, role.replace("_", " ").title()),
                    "task_preview": _fill(defn.get("task") or "")[:160] or None,
                    "status": _step_status(sid, steps_state, top_level_running_id=current_step_id),
                    "summary": (info.get("summary") or info.get("output") or "")[:200] or None,
                    **timing,
                })

        status = _phase_status(
            ph, steps_state,
            current_step_id=current_step_id,
            run_status=run_status,
            pending_step_id=pending_step_id,
        )
        # If run completed, force all phases done
        if run_status == "completed":
            status = "done"
        elif run_status in ("failed", "cancelled") and status == "pending":
            pass

        out.append({
            "id": ph["id"],
            "name": ph["name"],
            "kind": ph.get("kind") or "work",
            "order": ph["order"],
            "status": status,
            "steps": nested,
            "step_ids": ph["step_ids"],
        })

    # Mark earlier phases done when a later phase is running (sequential workflows)
    found_active = False
    for ph in reversed(out):
        if ph["status"] in ("running", "waiting"):
            found_active = True
        elif found_active and ph["status"] == "pending":
            ph["status"] = "done"
            for s in ph.get("steps") or []:
                if s.get("status") == "pending":
                    s["status"] = "done"

    return out


def current_phase_id(phases: list[dict]) -> str | None:
    for ph in phases:
        if ph.get("status") in ("running", "waiting"):
            return ph.get("id")
    for ph in phases:
        if ph.get("status") == "pending":
            return ph.get("id")
    return phases[-1]["id"] if phases else None
