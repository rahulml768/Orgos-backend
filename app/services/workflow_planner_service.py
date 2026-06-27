"""
Workflow Planner — Now Assist-style plan generation.

Turns a natural-language goal into a reviewable workflow plan (agents, steps,
integrations). Does NOT start execution — user approves the plan card first.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from app.agents.registry import _REGISTRY
from app.core.groq_client import get_groq
from app.data.integration_catalog import CONNECTOR_CATALOG
from app.repositories.agent_repository import AgentRepository
from app.repositories.integration_repository import IntegrationRepository
from app.services.workflow_service import WorkflowService
from app.utils.provider_utils import is_provider_connected, normalize_provider
from app.workflows.seeds.marketing_workflows import _agent, _approval, _inp, _wf
from app.workflows.validator import normalize_role, validate_workflow_seed
from app.core.logger import get_logger

log = get_logger(__name__)

_GROQ_MODEL = "llama-3.3-70b-versatile"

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
        """Build a workflow_plan payload for UI review. Never starts a run."""
        goal = (goal or "").strip()
        if not goal:
            return {"status": "error", "message": "Goal is required"}

        dept = self._agents.get_department(department_id)
        if not dept or dept.get("company_id") != company_id:
            return {"status": "error", "message": "Department not found"}

        merged_inputs = self._infer_inputs(goal, inputs or {}, history or [])

        # 1) Try matching a seeded template
        slug = self._workflows.resolve_slug(company_id, department_id, goal)
        if not slug and self._looks_like_social_with_media(goal):
            slug = self._workflows.resolve_slug(
                company_id, department_id, "social_post_with_media",
            )

        if slug:
            prepared = self._workflows.prepare_start(
                company_id, department_id, slug, merged_inputs,
            )
            if prepared.get("status") == "ready":
                return self._plan_from_template(
                    company_id, department_id, prepared, source="template",
                )
            if prepared.get("status") == "intake_needed":
                return self._plan_from_template(
                    company_id, department_id, prepared, source="template",
                    allow_partial_inputs=True,
                )

        # 2) LLM-generated plan
        generated = self._plan_llm(company_id, department_id, goal, merged_inputs)
        if generated:
            return generated

        # 3) Deterministic fallback — social post pipeline
        if self._looks_like_social(goal):
            return self._plan_social_fallback(company_id, department_id, goal, merged_inputs)

        return {
            "status": "error",
            "message": "Could not build a workflow plan for this goal. Try being more specific.",
        }

    # ── Template-based plan ───────────────────────────────────────────────────

    def _plan_from_template(
        self,
        company_id: str,
        department_id: str,
        prepared: dict,
        *,
        source: str,
        allow_partial_inputs: bool = False,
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
        return self._build_plan_payload(
            company_id, department_id, seed, inputs,
            source=source,
            input_specs=prepared.get("input_specs") or [],
            missing_fields=prepared.get("missing_fields") or [] if allow_partial_inputs else [],
        )

    # ── LLM plan ──────────────────────────────────────────────────────────────

    def _plan_llm(
        self,
        company_id: str,
        department_id: str,
        goal: str,
        inputs: dict,
    ) -> dict | None:
        roles = ", ".join(sorted(_REGISTRY.keys()))
        system = (
            "You design marketing workflow pipelines for OrgOS. "
            "Return ONLY valid JSON with keys: slug, name, description, inputs, steps.\n\n"
            f"Allowed agent roles: {roles}\n"
            "Step kinds: 'agent' (role+task), 'approval' (title), 'parallel' (branches).\n"
            "Use depends_on for ordering. End social/publish flows with an approval step "
            "before publishing. Use {{input_key}} placeholders in tasks.\n\n"
            "inputs: list of {key, label, required, type}.\n"
            "Example step: {\"id\":\"copy\",\"kind\":\"agent\",\"role\":\"content_writer\","
            "\"task\":\"Write post about {{topic}}.\"}\n"
            "slug: short snake_case, max 40 chars."
        )
        user = f"Goal:\n{goal}\n\nKnown inputs: {json.dumps(inputs)}"

        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.2,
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
                log.warning(f"LLM workflow validation failed: {errors}")
                return None
            return self._build_plan_payload(
                company_id, department_id, cleaned, inputs, source="generated",
            )
        except Exception as e:
            log.warning(f"WorkflowPlanner LLM failed: {e}")
            return None

    # ── Fallback social pipeline ──────────────────────────────────────────────

    def _plan_social_fallback(
        self,
        company_id: str,
        department_id: str,
        goal: str,
        inputs: dict,
    ) -> dict:
        topic = inputs.get("topic") or goal[:400]
        platforms = inputs.get("platforms") or self._detect_platforms(goal)
        media_type = inputs.get("media_type") or (
            "video" if "video" in goal.lower() else "image"
        )
        seed = _wf(
            f"gen-{uuid.uuid4().hex[:10]}",
            "Social Post Pipeline",
            "AI-assembled pipeline for social content with media and approval.",
            [
                _inp("topic", "Post topic/message"),
                _inp("platforms", "Platforms", required=False),
                _inp("media_type", "Media type", required=False),
            ],
            [
                _agent("copy", "content_writer",
                       "Write social post copy for: {{topic}}. Platforms: {{platforms}}."),
                _agent("visuals", "creative_designer",
                       "Create {{media_type}} for: {{topic}}. Generate real image(s).",
                       depends=["copy"]),
                _agent("adapt", "social_media_manager",
                       "Adapt for platforms. Copy: {{copy.output}}.",
                       depends=["visuals"]),
                _approval("approve_post", "Approve social post before publishing",
                          depends=["adapt"]),
            ],
        )
        merged = {**inputs, "topic": topic, "platforms": platforms, "media_type": media_type}
        cleaned, errors = validate_workflow_seed(seed)
        if not cleaned:
            return {"status": "error", "message": "; ".join(errors)}
        return self._build_plan_payload(
            company_id, department_id, cleaned, merged, source="generated",
        )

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
        integrations = self._integrations_for_goal(inputs, seed)

        plan_id = str(uuid.uuid4())
        specs = input_specs or seed.get("inputs") or []

        return {
            "status": "ready",
            "type": "workflow_plan",
            "plan_id": plan_id,
            "department_id": department_id,
            "department": dept.get("name") or "Marketing",
            "name": seed.get("name"),
            "description": seed.get("description") or "",
            "source": source,
            "slug": seed.get("slug"),
            "inputs": inputs,
            "input_specs": specs,
            "missing_fields": missing_fields or [],
            "steps": steps_ui,
            "integrations": integrations,
            "definition": seed,
            "instruction": (
                "Tell the user you've drafted a workflow plan below. "
                "They must review the steps and click 'Approve & Run' before anything executes. "
                "Do NOT say the workflow is already running."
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
        if "social_media_manager" in text or "publish" in text:
            providers.update({"linkedin", "instagram", "facebook", "tiktok"} & {
                p for p in _PLATFORM_PROVIDERS.values() if p in text
            })
        out: list[dict] = []
        for p in sorted(providers):
            out.append({
                "provider": p,
                "name": _catalog_name(p),
                "required": True,
            })
        return out

    def enrich_integrations_connected(
        self, company_id: str, integrations: list[dict],
    ) -> list[dict]:
        repo = self._integrations
        return [
            {
                **item,
                "connected": is_provider_connected(repo, company_id, item["provider"]),
            }
            for item in integrations
        ]

    # ── Input inference ───────────────────────────────────────────────────────

    def _infer_inputs(
        self, goal: str, inputs: dict, history: list[dict],
    ) -> dict:
        merged = dict(inputs)
        goal_l = goal.lower()
        context = goal
        for h in reversed(history[-6:]):
            if h.get("role") == "user":
                context = (h.get("content") or "") + "\n" + context

        if not merged.get("topic"):
            merged["topic"] = context.strip()[:500]
        if not merged.get("platforms"):
            merged["platforms"] = ", ".join(self._detect_platforms(context)) or "LinkedIn"
        if not merged.get("media_type"):
            if "video" in goal_l or "reel" in goal_l:
                merged["media_type"] = "video"
            elif any(k in goal_l for k in ("image", "graphic", "visual", "photo")):
                merged["media_type"] = "image"
            elif any(k in goal_l for k in ("carousel",)):
                merged["media_type"] = "carousel"
        if not merged.get("goal"):
            merged["goal"] = merged.get("topic") or goal[:300]
        if not merged.get("audience") and "audience" in goal_l:
            merged["audience"] = merged.get("topic", "")[:200]
        return merged

    @staticmethod
    def _detect_platforms(text: str) -> list[str]:
        t = text.lower()
        found: list[str] = []
        for key, label in [
            ("linkedin", "LinkedIn"), ("linkdin", "LinkedIn"),
            ("instagram", "Instagram"), ("insta", "Instagram"),
            ("facebook", "Facebook"), ("tiktok", "TikTok"), ("twitter", "Twitter/X"),
        ]:
            if key in t and label not in found:
                found.append(label)
        return found

    @staticmethod
    def _looks_like_social(goal: str) -> bool:
        g = goal.lower()
        return any(k in g for k in (
            "post", "linkedin", "instagram", "social", "tiktok", "facebook", "twitter",
        ))

    @staticmethod
    def _looks_like_social_with_media(goal: str) -> bool:
        g = goal.lower()
        return WorkflowPlannerService._looks_like_social(goal) and any(
            k in g for k in ("image", "graphic", "visual", "video", "carousel", "photo"),
        )
