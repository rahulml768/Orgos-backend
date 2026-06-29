"""
Dynamic Team Formation — ephemeral agents and departments.

When a task needs a department that doesn't exist yet, this service:
  1. Generates a realistic system_prompt for the primary role (one LLM call).
  2. Inserts a temporary department + agent row (is_temporary=True).
  3. After the task, the caller either:
       promote_session()  → rows become permanent (is_temporary removed).
       discard_session()  → rows deleted.

All temporary rows share an ephemeral_session_id so they move together.
"""

from __future__ import annotations

import json
import re
import uuid

from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)

# Primary role created for each auto-generated department.
# key = normalized dept name fragment → (role_slug, display_name, short_brief)
_DEPT_ROLE_MAP: dict[str, tuple[str, str, str]] = {
    # Engineering / coding — resolves to the generic EmployeeAgent, which
    # auto-gets run_command/write_file/read_file because these role names match
    # the "shell" capability heuristic. Specialty lives in the persona, not code.
    "engineering": ("software_developer", "Software Developer",
                    "Writes, runs, and debugs code in any language. Executes commands to verify output."),
    "developer":   ("software_developer", "Software Developer",
                    "Writes, runs, and debugs code in any language. Executes commands to verify output."),
    "coding":      ("software_developer", "Software Developer",
                    "Writes, runs, and debugs code in any language. Executes commands to verify output."),
    "tech":        ("software_developer", "Software Developer",
                    "Writes, runs, and debugs code in any language. Executes commands to verify output."),
    "software":    ("software_developer", "Software Developer",
                    "Writes, runs, and debugs code in any language. Executes commands to verify output."),
    "python":      ("python_developer",   "Python Developer",
                    "Specialist in Python — writes scripts, data pipelines, automations, and APIs."),
    "data science":("data_engineer",      "Data Engineer",
                    "Writes code for data analysis, ETL pipelines, and ML preprocessing."),
    # Business / support
    "legal":     ("legal_counsel",      "Legal Counsel",
                  "Reviews contracts, flags legal risks, ensures regulatory compliance."),
    "pr":        ("pr_manager",         "PR Manager",
                  "Manages public relations, press releases, and media strategy."),
    "finance":   ("finance_analyst",    "Finance Analyst",
                  "Analyses financials, budgets, forecasts, and investment decisions."),
    "hr":        ("hr_manager",         "HR Manager",
                  "Handles hiring, onboarding, culture, and employee relations."),
    "product":   ("product_manager",    "Product Manager",
                  "Defines product roadmap, prioritises features, and coordinates launches."),
    "operations":("operations_manager", "Operations Manager",
                  "Optimises processes, supply chain, and day-to-day business operations."),
    "customer":  ("customer_success",   "Customer Success Manager",
                  "Manages customer relationships, onboarding, and retention."),
    "data":      ("data_analyst",       "Data Analyst",
                  "Analyses data, builds dashboards, and generates actionable insights."),
    "design":    ("ux_designer",        "UX Designer",
                  "Creates user-centred designs, wireframes, and prototypes."),
    "content":   ("content_strategist", "Content Strategist",
                  "Plans content strategy, editorial calendar, and brand voice."),
}


def _match_dept_role(dept_name: str) -> tuple[str, str, str] | None:
    key = dept_name.strip().lower()
    for fragment, info in _DEPT_ROLE_MAP.items():
        if fragment in key:
            return info
    return None


class EphemeralAgentService:

    def ensure_department(
        self,
        company_id: str,
        dept_name: str,
        task_context: str,
        session_id: str,
    ) -> dict:
        """Return info about a department, creating it ephemerally if it doesn't exist.

        Returns:
            {
              "dept": {...},           # departments row
              "is_new": bool,          # True = we just created it
              "primary_agent": {...},  # department_employees row (director/primary)
            }
        """
        # Check if department already exists.
        try:
            rows = (
                supabase.table("departments")
                .select("*")
                .eq("company_id", company_id)
                .ilike("name", dept_name)
                .limit(1)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"EphemeralAgentService: dept lookup failed: {e}")
            rows = []

        if rows:
            dept = rows[0]
            # Find primary agent (director-type or first active employee)
            agents = self._get_dept_agents(dept["id"])
            primary = (
                next((a for a in agents if "director" in (a.get("role") or "").lower()), None)
                or (agents[0] if agents else None)
            )
            return {"dept": dept, "is_new": False, "primary_agent": primary}

        # Department doesn't exist → create ephemeral.
        dept, primary_agent = self._create_ephemeral_department(
            company_id, dept_name, task_context, session_id,
        )
        return {"dept": dept, "is_new": True, "primary_agent": primary_agent}

    def promote_session(self, company_id: str, session_id: str) -> int:
        """Make all ephemeral rows in this session permanent. Returns count promoted."""
        count = 0
        try:
            supabase.table("department_employees").update(
                {"is_temporary": False, "ephemeral_session_id": None}
            ).eq("company_id", company_id).eq("ephemeral_session_id", session_id).execute()
            count += 1
        except Exception as e:
            log.warning(f"promote employees failed: {e}")
        try:
            supabase.table("departments").update(
                {"is_temporary": False, "ephemeral_session_id": None}
            ).eq("company_id", company_id).eq("ephemeral_session_id", session_id).execute()
            count += 1
        except Exception as e:
            log.warning(f"promote departments failed: {e}")
        return count

    def discard_session(self, company_id: str, session_id: str) -> int:
        """Delete all ephemeral rows from this session. Returns count deleted."""
        count = 0
        try:
            supabase.table("department_employees").delete().eq(
                "company_id", company_id
            ).eq("ephemeral_session_id", session_id).execute()
            count += 1
        except Exception as e:
            log.warning(f"discard employees failed: {e}")
        try:
            supabase.table("departments").delete().eq(
                "company_id", company_id
            ).eq("ephemeral_session_id", session_id).execute()
            count += 1
        except Exception as e:
            log.warning(f"discard departments failed: {e}")
        return count

    # ── Internal ──────────────────────────────────────────────────────────────

    def _get_dept_agents(self, dept_id: str) -> list:
        try:
            return (
                supabase.table("department_employees")
                .select("*")
                .eq("department_id", dept_id)
                .eq("is_active", True)
                .execute()
                .data or []
            )
        except Exception:
            return []

    def _create_ephemeral_department(
        self,
        company_id: str,
        dept_name: str,
        task_context: str,
        session_id: str,
    ) -> tuple[dict, dict]:
        """Create a temporary department + primary agent. Returns (dept, agent)."""
        log.info(f"Creating ephemeral department '{dept_name}' for session {session_id[:8]}")

        # Insert the department row.
        try:
            dept_row = (
                supabase.table("departments")
                .insert({
                    "company_id": company_id,
                    "name": dept_name.title(),
                    "is_temporary": True,
                    "ephemeral_session_id": session_id,
                })
                .execute()
                .data[0]
            )
        except Exception as e:
            log.error(f"ephemeral dept insert failed: {e}")
            raise

        dept_id = dept_row["id"]

        # Pick role info from map, or fall back to an LLM-generated persona.
        matched = _match_dept_role(dept_name)
        if matched:
            role_slug, display_name, brief = matched
            system_prompt = self._prompt_from_brief(
                company_id, dept_name, display_name, brief, task_context,
            )
        else:
            role_slug, display_name, system_prompt = self._generate_role(
                company_id, dept_name, task_context,
            )

        # Insert the primary agent row.
        try:
            agent_row = (
                supabase.table("department_employees")
                .insert({
                    "company_id": company_id,
                    "department_id": dept_id,
                    "role": role_slug,
                    "name": display_name,
                    "system_prompt": system_prompt,
                    "is_active": True,
                    "node_type": "employee",
                    "is_temporary": True,
                    "ephemeral_session_id": session_id,
                })
                .execute()
                .data[0]
            )
        except Exception as e:
            log.error(f"ephemeral agent insert failed: {e}")
            raise

        log.info(
            f"Ephemeral dept '{dept_name}' created: "
            f"dept_id={dept_id[:8]} agent={display_name} role={role_slug}"
        )
        return dept_row, agent_row

    def _prompt_from_brief(
        self,
        company_id: str,
        dept_name: str,
        display_name: str,
        brief: str,
        task_context: str,
    ) -> str:
        """Expand a short brief into a full system_prompt via one LLM call."""
        from app.agents.base import llm, GROQ_TEMPERATURE_CHAT
        try:
            company_name = self._get_company_name(company_id)
            resp = llm(
                [
                    {
                        "role": "system",
                        "content": (
                            "You write concise, professional AI agent personas (system prompts). "
                            "Return ONLY the system prompt text — no intro, no markdown."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Write a system prompt for an AI agent called '{display_name}' "
                            f"at {company_name}.\n"
                            f"Department: {dept_name}\n"
                            f"Core brief: {brief}\n"
                            f"Current task context: {task_context[:300]}\n\n"
                            "The prompt should: state their role, list their 3-4 key "
                            "responsibilities, specify their output style (concise + actionable), "
                            "and mention they collaborate with other departments. "
                            "Max 120 words."
                        ),
                    },
                ],
                None,
                GROQ_TEMPERATURE_CHAT,
                max_tokens=200,
            )
            text = (resp.choices[0].message.content or "").strip()
            return text or f"You are {display_name} at {company_name}. {brief}"
        except Exception as e:
            log.warning(f"_prompt_from_brief LLM failed: {e}")
            return f"You are {display_name}. {brief}"

    def _generate_role(
        self,
        company_id: str,
        dept_name: str,
        task_context: str,
    ) -> tuple[str, str, str]:
        """Fully generate role_slug, display_name, system_prompt for an unknown dept."""
        from app.agents.base import llm, GROQ_TEMPERATURE_CHAT
        try:
            company_name = self._get_company_name(company_id)
            resp = llm(
                [
                    {
                        "role": "system",
                        "content": (
                            "You define AI agent roles. Return ONLY valid JSON, no markdown fences."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Define the PRIMARY agent for a '{dept_name}' department at "
                            f"{company_name}.\nTask context: {task_context[:300]}\n\n"
                            "Return JSON:\n"
                            '{"role_slug": "snake_case_role", '
                            '"display_name": "Job Title", '
                            '"system_prompt": "You are ... (max 100 words)"}'
                        ),
                    },
                ],
                None,
                0.2,
                max_tokens=250,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            return (
                data.get("role_slug") or dept_name.lower().replace(" ", "_") + "_manager",
                data.get("display_name") or f"{dept_name.title()} Manager",
                data.get("system_prompt") or f"You are a {dept_name} specialist at {company_name}.",
            )
        except Exception as e:
            log.warning(f"_generate_role failed: {e}")
            slug = dept_name.lower().replace(" ", "_") + "_manager"
            name = f"{dept_name.title()} Manager"
            return slug, name, f"You are {name}. Handle all {dept_name}-related tasks professionally."

    def _get_company_name(self, company_id: str) -> str:
        try:
            row = (
                supabase.table("companies")
                .select("name")
                .eq("id", company_id)
                .limit(1)
                .execute()
                .data
            )
            return (row[0].get("name") or "the company") if row else "the company"
        except Exception:
            return "the company"
