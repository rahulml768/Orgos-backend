"""
Workflow Planner - AI picks the right playbook from DB templates (or designs a custom one).

No static keyword → slug maps. One LLM call understands the goal + conversation and
selects the best existing template OR requests a custom pipeline.
"""

from __future__ import annotations

import json
import re
import uuid

from app.agents.registry import _REGISTRY
from app.core.groq_client import get_groq
from app.data.integration_catalog import CONNECTOR_CATALOG
from app.repositories.agent_repository import AgentRepository
from app.repositories.integration_repository import IntegrationRepository
from app.services.workflow.workflow_service import WorkflowService
from app.utils.provider_utils import is_provider_connected, normalize_provider
from app.workflows.validator import normalize_role, validate_workflow_seed
from app.workflows.phases import build_phases_for_plan
from app.core.logger import get_logger

log = get_logger(__name__)

#: One name, one place - see the note in ceo_agent. A model string copied into a service is
#: a copy that keeps 404-ing long after the original was fixed.
from app.agents.ceo.agent import GROQ_MODEL as _GROQ_MODEL

_PLATFORM_PROVIDERS = {
    "linkedin": "linkedin",
    "instagram": "instagram",
    "facebook": "facebook",
    "tiktok": "tiktok",
    "twitter": "twitter",
}


def _catalog_name(provider: str) -> str:
    for c in CONNECTOR_CATALOG:
        if c.get("id") == provider:
            return c.get("name") or provider.replace("_", " ").title()
    return provider.replace("_", " ").title()


class WorkflowPlannerService:

    def __init__(self) -> None:
        self._workflows = WorkflowService()
        self._agents = AgentRepository()
        self._integrations = IntegrationRepository()

    def plan(
        self,
        company_id: str,
        department_id: str,
        goal: str,
        *,
        inputs: dict | None = None,
        history: list[dict] | None = None,
    ) -> dict:
        """Build a reviewable plan. Never starts a run."""
        goal = (goal or "").strip()
        if not goal:
            return {"status": "error", "message": "Goal is required"}

        dept = self._agents.get_department(department_id)
        if not dept or dept.get("company_id") != company_id:
            return {"status": "error", "message": "Department not found"}

        pick = self._pick_workflow_llm(
            company_id, department_id, goal, history or [], inputs or {},
        )
        if not pick:
            return {
                "status": "error",
                "message": "Could not plan this right now - try again in a moment.",
            }

        merged_inputs = {**(inputs or {}), **(pick.get("inputs") or {})}
        if pick.get("use_template") and pick.get("slug"):
            prepared = self._workflows.prepare_start(
                company_id, department_id, pick["slug"], merged_inputs,
            )
            if prepared.get("status") in ("ready", "intake_needed"):
                return self._plan_from_template(
                    company_id,
                    department_id,
                    prepared,
                    source="template",
                    allow_partial_inputs=prepared.get("status") == "intake_needed",
                    pick_reason=pick.get("reason"),
                )
            log.warning(f"LLM picked slug {pick['slug']} but prepare failed: {prepared}")

        custom = self._plan_llm(company_id, department_id, goal, merged_inputs, pick)
        if custom:
            return custom

        return {
            "status": "error",
            "message": "Could not build a plan for this goal. Try adding a bit more detail.",
        }

    # ── LLM template picker ───────────────────────────────────────────────────

    def _pick_workflow_llm(
        self,
        company_id: str,
        department_id: str,
        goal: str,
        history: list[dict],
        inputs: dict,
    ) -> dict | None:
        """One LLM call: pick best DB template OR custom pipeline + infer inputs."""
        templates = self._workflows.list_templates(company_id, department_id)
        if not templates:
            return {"use_template": False, "slug": None, "inputs": inputs, "reason": "no templates"}

        catalog = []
        for t in templates:
            in_specs = t.get("inputs") or []
            catalog.append({
                "slug": t["slug"],
                "name": t.get("name"),
                "description": t.get("description") or "",
                "inputs": [
                    {"key": i.get("key"), "label": i.get("label"), "required": i.get("required", True)}
                    for i in in_specs
                ],
            })

        convo = self._format_history(history)
        learnings = self._learnings_block(company_id, department_id)
        system = (
            "You are the workflow brain for Zavorik AI Marketing. Given the user's goal and "
            "conversation, pick the BEST matching playbook from the catalog OR design custom.\n\n"
            "Rules:\n"
            "- Prefer an existing catalog slug when it clearly fits (e.g. Meta-only ads → "
            "meta_ads_setup, social post with image → social_post_with_media, full paid launch → "
            "campaign_launch_full).\n"
            "- use_template=true + slug when a catalog entry fits.\n"
            "- use_template=false when nothing fits well - we'll generate a custom pipeline.\n"
            "- Infer inputs (goal, audience, budget, topic, platforms, media_type) from the "
            "message and chat history. Use company context from the goal.\n"
            "- If the user said 'you decide', 'do whatever', 'up to you', 'figure it out' → "
            "user_granted_autonomy=true and fill sensible defaults (don't leave required fields empty).\n"
            "- If user_granted_autonomy=false and budget/objective truly unknown for a paid "
            "campaign, still pick the best slug but leave budget null.\n\n"
            f"Catalog:\n{json.dumps(catalog, indent=2)}\n\n"
            + (f"{learnings}\n\n" if learnings else "")
            + "Return ONLY JSON:\n"
            '{"use_template": true|false, "slug": "..."|null, "inputs": {...}, '
            '"user_granted_autonomy": true|false, "reason": "one sentence"}'
        )
        user = (
            (f"Conversation:\n{convo}\n\n" if convo else "")
            + f"Goal / latest request:\n{goal}\n\n"
            + f"Already known inputs: {json.dumps(inputs)}"
        )

        try:
            try:
                resp = get_groq().chat.completions.create(
                    model=_GROQ_MODEL,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=0.15,
                    max_tokens=500,
                    response_format={"type": "json_object"},
                )
                raw = (resp.choices[0].message.content or "").strip()
            except Exception as groq_err:
                # Groq's free tier has a daily token cap that testing alone can exhaust.
                # This call used to be Groq-ONLY, so the whole "go" → plan → approve flow
                # died with "Could not plan this right now" whenever Groq was out.
                # Planning is the heart of the product - fall back to the fast primary.
                log.warning(f"planner Groq call failed, falling back to primary: {groq_err}")
                from app.agents.ceo.agent import _llm_call, _use_primary_provider
                resp = _llm_call(
                    _use_primary_provider(), grok_fast=True,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=0.15,
                    max_tokens=500,
                )
                raw = (resp.choices[0].message.content or "").strip()
                raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
                m = re.search(r"\{.*\}", raw, re.S)
                raw = m.group(0) if m else raw
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None

            slug = (data.get("slug") or "").strip() or None
            use_template = bool(data.get("use_template")) and slug
            if use_template and not any(c["slug"] == slug for c in catalog):
                log.warning(f"LLM picked unknown slug {slug} - treating as custom")
                use_template = False
                slug = None

            inferred = data.get("inputs") if isinstance(data.get("inputs"), dict) else {}
            merged = {**inputs, **inferred}
            if not merged.get("goal"):
                merged["goal"] = goal[:400]
            if not merged.get("topic"):
                merged["topic"] = goal[:400]

            return {
                "use_template": use_template,
                "slug": slug if use_template else None,
                "inputs": merged,
                "user_granted_autonomy": bool(data.get("user_granted_autonomy")),
                "reason": (data.get("reason") or "")[:200],
            }
        except Exception as e:
            log.warning(f"_pick_workflow_llm failed: {e}")
            return None

    # ── Template-based plan ───────────────────────────────────────────────────

    def _plan_from_template(
        self,
        company_id: str,
        department_id: str,
        prepared: dict,
        *,
        source: str,
        allow_partial_inputs: bool = False,
        pick_reason: str | None = None,
    ) -> dict:
        template_row = prepared.get("template_row")
        if not template_row:
            template_row = self._workflows.get_template_row(
                company_id, department_id, prepared["slug"],
            )
        if not template_row:
            return {"status": "error", "message": "Template not found"}

        defn = template_row.get("definition") or {}
        seed = {
            "slug": prepared["slug"],
            "name": template_row.get("name") or prepared.get("name"),
            "description": template_row.get("description") or prepared.get("description"),
            "version": template_row.get("version") or 1,
            "inputs": defn.get("inputs") or [],
            "steps": defn.get("steps") or [],
        }
        inputs = prepared.get("inputs_partial") or prepared.get("inputs") or {}
        payload = self._build_plan_payload(
            company_id, department_id, seed, inputs,
            source=source,
            input_specs=prepared.get("input_specs") or [],
            missing_fields=prepared.get("missing_fields") or [] if allow_partial_inputs else [],
        )
        if pick_reason:
            payload["pick_reason"] = pick_reason
        return payload

    # ── Custom LLM pipeline ───────────────────────────────────────────────────

    def _plan_llm(
        self,
        company_id: str,
        department_id: str,
        goal: str,
        inputs: dict,
        pick: dict | None = None,
    ) -> dict | None:
        roles = ", ".join(sorted(_REGISTRY.keys()))
        reason = (pick or {}).get("reason") or ""
        learnings = self._learnings_block(company_id, department_id)
        system = (
            "Design a custom marketing pipeline for Zavorik AI when no catalog template fits. "
            "Return ONLY JSON: slug, name, description, inputs, steps.\n\n"
            f"Allowed roles: {roles}\n"
            "Step kinds:\n"
            "- agent: {role, task}\n"
            "- parallel: {branches:[{id,role,task}]}\n"
            "- discussion: {question, participants:[role,role,...] (>=2), lead:role} - use for "
            "open strategy/approach decisions where the team should debate before committing.\n"
            "- review: {role (worker), reviewer (role), task, rounds:1-2} - use to raise quality "
            "on important deliverables (e.g. ad copy reviewed by brand_voice_specialist).\n"
            "- approval: {title} - human sign-off.\n"
            "Each step MUST include phase: plan|research|strategy|create|distribute|advertise|review|wrap_up\n"
            "Add a discussion at the strategy phase and a review on key creative when the goal is "
            "complex/high-stakes; keep simple goals lean (plain agent steps).\n"
            "Use depends_on. End publish/spend flows with approval (phase=review). slug must start with gen-\n"
            + (f"Context: {reason}\n" if reason else "")
            + (f"{learnings}\n" if learnings else "")
        )
        user = f"Goal:\n{goal}\n\nInputs: {json.dumps(inputs)}"

        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.25,
                max_tokens=1200,
                response_format={"type": "json_object"},
            )
            raw = (resp.choices[0].message.content or "").strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None
            slug = (data.get("slug") or f"gen-{uuid.uuid4().hex[:10]}").strip()
            if not slug.startswith("gen-"):
                slug = f"gen-{slug}"[:48]
            data["slug"] = slug
            cleaned, errors = validate_workflow_seed(data)
            if not cleaned:
                log.warning(f"Custom workflow validation failed: {errors}")
                return None
            return self._build_plan_payload(
                company_id, department_id, cleaned, inputs, source="generated",
            )
        except Exception as e:
            log.warning(f"_plan_llm failed: {e}")
            return None

    # ── Plan payload builder ──────────────────────────────────────────────────

    def _build_plan_payload(
        self,
        company_id: str,
        department_id: str,
        seed: dict,
        inputs: dict,
        *,
        source: str,
        input_specs: list | None = None,
        missing_fields: list | None = None,
    ) -> dict:
        dept = self._agents.get_department(department_id) or {}
        role_names = self._role_display_names(department_id)
        steps_ui = self._steps_for_ui(seed.get("steps") or [], role_names)
        phases_ui = build_phases_for_plan(seed.get("steps") or [], steps_ui, role_names)
        integrations = self._integrations_for_goal(inputs, seed)

        return {
            "status": "ready",
            "type": "workflow_plan",
            "plan_id": str(uuid.uuid4()),
            "department_id": department_id,
            "department": dept.get("name") or "Marketing",
            "name": seed.get("name"),
            "description": seed.get("description") or "",
            "source": source,
            "slug": seed.get("slug"),
            "inputs": inputs,
            "input_specs": input_specs or seed.get("inputs") or [],
            "missing_fields": missing_fields or [],
            "steps": steps_ui,
            "phases": phases_ui,
            "integrations": integrations,
            "definition": seed,
            "instruction": (
                "Explain in plain language what the team will do. Point to the plan card - "
                "user confirms before anything starts. Never say 'workflow'."
            ),
        }

    def _steps_for_ui(self, steps: list[dict], role_names: dict[str, str]) -> list[dict]:
        out: list[dict] = []
        for s in steps:
            kind = s.get("kind") or "agent"
            if kind == "parallel":
                for br in s.get("branches") or []:
                    role = normalize_role(br.get("role")) or ""
                    out.append({
                        "id": br.get("id"),
                        "kind": "agent",
                        "role": role,
                        "agent_name": role_names.get(role, role.replace("_", " ").title()),
                        "task_preview": (br.get("task") or "")[:160],
                        "parallel_group": s.get("id"),
                    })
            elif kind == "approval":
                out.append({
                    "id": s.get("id"),
                    "kind": "approval",
                    "title": s.get("title") or "Approval",
                    "task_preview": (s.get("title") or "")[:160],
                })
            elif kind == "discussion":
                parts = [normalize_role(r) or r for r in (s.get("participants") or [])]
                lead = normalize_role(s.get("lead")) or (parts[0] if parts else "")
                out.append({
                    "id": s.get("id"),
                    "kind": "discussion",
                    "title": "Team discussion",
                    "participants": [role_names.get(r, r.replace("_", " ").title()) for r in parts],
                    "lead": role_names.get(lead, lead.replace("_", " ").title()),
                    "task_preview": (s.get("question") or "")[:160],
                    "depends_on": s.get("depends_on") or [],
                })
            elif kind == "review":
                role = normalize_role(s.get("role")) or ""
                reviewer = normalize_role(s.get("reviewer")) or ""
                out.append({
                    "id": s.get("id"),
                    "kind": "review",
                    "role": role,
                    "agent_name": role_names.get(role, role.replace("_", " ").title()),
                    "reviewer": role_names.get(reviewer, reviewer.replace("_", " ").title()),
                    "task_preview": (s.get("task") or "")[:160],
                    "depends_on": s.get("depends_on") or [],
                })
            else:
                role = normalize_role(s.get("role")) or ""
                out.append({
                    "id": s.get("id"),
                    "kind": "agent",
                    "role": role,
                    "agent_name": role_names.get(role, role.replace("_", " ").title()),
                    "task_preview": (s.get("task") or "")[:160],
                    "depends_on": s.get("depends_on") or [],
                })
        return out

    def ui_steps_to_seed(self, plan: dict, steps_ui: list[dict]) -> dict:
        """Convert flat UI step rows (editor) back into an engine-ready workflow seed."""
        from app.workflows.phases import infer_phase_for_role

        base = plan.get("definition") if isinstance(plan.get("definition"), dict) else {}
        base_slug = (base.get("slug") or plan.get("slug") or "").strip()
        if base_slug.startswith("gen-"):
            slug = base_slug
        else:
            slug = f"gen-{uuid.uuid4().hex[:10]}"

        # discussion/review steps aren't editable in the flat UI - preserve them from
        # the original definition (matched by id) so saving an edit never loses them.
        base_by_id = {
            (st.get("id") or "").strip(): st
            for st in (base.get("steps") or [])
            if isinstance(st, dict)
        }

        engine_steps: list[dict] = []
        prev_id: str | None = None
        for i, s in enumerate(steps_ui or []):
            if not isinstance(s, dict):
                continue
            sid = (s.get("id") or f"step_{i}").strip()
            kind = s.get("kind") or "agent"
            depends = [prev_id] if prev_id else []

            if kind in ("discussion", "review"):
                original = base_by_id.get(sid)
                if original:
                    engine_steps.append({**original, "depends_on": depends})
                    prev_id = sid
                continue

            if kind == "approval":
                engine_steps.append({
                    "id": sid,
                    "kind": "approval",
                    "title": (s.get("title") or "Your approval").strip(),
                    "phase": "review",
                    "depends_on": depends,
                    "approval_type": "workflow_gate",
                    "risk_level": "high",
                })
            else:
                role = normalize_role(s.get("role")) or "content_writer"
                task = (s.get("task_preview") or s.get("task") or "Complete assigned task").strip()
                step: dict = {
                    "id": sid,
                    "kind": "agent",
                    "role": role,
                    "task": task,
                    "phase": infer_phase_for_role(role, task),
                    "depends_on": depends,
                }
                engine_steps.append(step)
            prev_id = sid

        return {
            "slug": slug,
            "name": (plan.get("name") or base.get("name") or "Custom workflow").strip(),
            "description": (plan.get("description") or base.get("description") or "").strip(),
            "version": base.get("version") or 1,
            "inputs": base.get("inputs") or plan.get("input_specs") or [],
            "steps": engine_steps,
        }

    def _role_display_names(self, department_id: str) -> dict[str, str]:
        names: dict[str, str] = {}
        for emp in self._agents.get_by_department(department_id):
            role = normalize_role(emp.get("role"))
            if role:
                names[role] = emp.get("name") or role.replace("_", " ").title()
        return names

    def _integrations_for_goal(self, inputs: dict, seed: dict) -> list[dict]:
        text = json.dumps({**inputs, "steps": seed.get("steps") or []}).lower()
        providers: set[str] = set()
        for key, prov in _PLATFORM_PROVIDERS.items():
            if key in text:
                providers.add(prov)
        out = [
            {"provider": p, "name": _catalog_name(p), "required": True}
            for p in sorted(providers)
        ]
        return out

    def enrich_integrations_connected(
        self, company_id: str, integrations: list[dict],
    ) -> list[dict]:
        repo = self._integrations
        return [
            {**item, "connected": is_provider_connected(repo, company_id, item["provider"])}
            for item in integrations
        ]

    @staticmethod
    def _format_history(history: list[dict], turns: int = 6) -> str:
        lines: list[str] = []
        for h in history[-turns:]:
            role = h.get("role")
            content = (h.get("content") or "").strip().replace("\n", " ")
            if not content or role not in ("user", "assistant"):
                continue
            who = "User" if role == "user" else "Alex"
            lines.append(f"{who}: {content[:300]}")
        return "\n".join(lines)

    @staticmethod
    def _learnings_block(company_id: str, department_id: str) -> str:
        try:
            from app.services.memory.learning_service import LearningService
            return LearningService().get_planner_context(company_id, department_id)
        except Exception:
            return ""
