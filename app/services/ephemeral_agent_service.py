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

# NOTE: there is deliberately NO keyword/department map here.
# The agent's role, persona, and whether it needs code execution are ALL decided
# by the LLM from the ACTUAL TASK (see _generate_role) — for any domain. A
# keyword map can't cover infinite domains (videographer, VR engineer, smart-
# contract auditor, …) and naive matching mis-fires (e.g. "pr" inside "product").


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

    def preview_department(self, company_id: str, dept_name: str, task_context: str) -> dict:
        """Predict the agent for a missing department WITHOUT creating anything —
        for the 'do you want me to create this?' card. Fully task-aware (LLM),
        so it's correct for ANY domain and matches the TASK, not just the team
        name the user/Alex happened to use."""
        spec = self._generate_role(company_id, dept_name, task_context)
        return {
            "role_slug": spec["role_slug"],
            "display_name": spec["display_name"],
            "summary": spec["summary"],
            "needs_execution": spec["needs_execution"],
        }

    def promote_session(self, company_id: str, session_id: str) -> int:
        """Make all ephemeral rows in this session permanent. Returns count promoted."""
        count = 0
        # department_employees has NO company_id column — it scopes to a company
        # via its department. The ephemeral_session_id is a globally-unique uuid,
        # so filtering on it alone is correct and safe.
        try:
            supabase.table("department_employees").update(
                {"is_temporary": False, "ephemeral_session_id": None}
            ).eq("ephemeral_session_id", session_id).execute()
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
        # department_employees scopes via department, not company_id; the unique
        # ephemeral_session_id is sufficient.
        try:
            supabase.table("department_employees").delete().eq(
                "ephemeral_session_id", session_id
            ).execute()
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

        # Role, persona and execution capability are ALL decided by the LLM from
        # the actual task — for any domain, matching the task rather than the
        # (possibly wrong) team name. No keyword map.
        spec = self._generate_role(company_id, dept_name, task_context)
        role_slug = spec["role_slug"]
        agent_name = spec["name"]            # human first name, e.g. "Sage"
        role_title = spec["display_name"]    # job title, e.g. "Presentation Designer"
        system_prompt = spec["system_prompt"]
        capabilities = ["shell"] if spec["needs_execution"] else []

        # Insert the primary agent row. name = human name; field = job title
        # (mirrors the seeded agents: name "Emery", field "legal counsel").
        try:
            agent_row = (
                supabase.table("department_employees")
                .insert({
                    # NOTE: no company_id column on this table — scoped via department_id.
                    "department_id": dept_id,
                    "role": role_slug,
                    "name": agent_name,
                    "field": role_title,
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

        # Make capabilities available immediately for this task's delegation,
        # then best-effort persist (no-op/logged if the column isn't migrated yet).
        agent_row["capabilities"] = capabilities
        if capabilities:
            self._persist_capabilities(agent_row["id"], capabilities)

        log.info(
            f"Ephemeral dept '{dept_name}' created: dept_id={dept_id[:8]} "
            f"agent={agent_name} ({role_title}) role={role_slug} caps={capabilities}"
        )
        return dept_row, agent_row

    def _persist_capabilities(self, agent_id: str, capabilities: list) -> None:
        """Best-effort write of the capabilities column (migration 042)."""
        try:
            supabase.table("department_employees").update(
                {"capabilities": capabilities}
            ).eq("id", agent_id).execute()
        except Exception as e:
            log.info(
                f"capabilities not persisted ({e}); in-memory value + "
                "keyword fallback still apply"
            )

    def _generate_role(
        self,
        company_id: str,
        dept_name: str,
        task_context: str,
    ) -> dict:
        """Decide the agent spec for a department of ANY domain, from the ACTUAL
        TASK. Returns {role_slug, display_name, system_prompt, summary,
        needs_execution}.

        The role is chosen to fit the TASK, not just the team name the user/Alex
        used — so "Product Development" + a coding task yields a developer, a
        videographer request yields a video editor, a VR team yields a VR
        engineer, etc. No keyword map, no fixed domain list.
        """
        import random as _random
        from app.agents.base import llm
        company_name = self._get_company_name(company_id)
        slug = dept_name.lower().replace(" ", "_").replace("-", "_") + "_specialist"
        fallback_name = _random.choice(
            ["Sage", "Rowan", "Avery", "Nova", "Ari", "Remy", "Sasha", "Dani", "Wren", "Eli"]
        )
        title = f"{dept_name.strip().title()} Specialist"
        fallback = {
            "name": fallback_name,
            "role_slug": slug,
            "display_name": title,
            "system_prompt": (
                f"You are {fallback_name}, a {title} at {company_name}. Do the task "
                "directly and deliver concrete, usable work. Never say 'I am an AI.'"
            ),
            "summary": f"handle {dept_name.lower()} work for this task",
            "needs_execution": False,
        }
        try:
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
                            f"A user at {company_name} needs help with this task:\n"
                            f"\"{task_context[:400]}\"\n"
                            f"They referred to the team as '{dept_name}'.\n\n"
                            "Define the SINGLE best specialist to actually DO this task. "
                            "Choose the role that genuinely fits the TASK, not just the team "
                            "name — a coding task gets a software developer, a video task gets "
                            "a video editor, a VR task gets a VR engineer, a contract review "
                            "gets a lawyer. If the team name and the task conflict, follow the TASK.\n"
                            "Give them a real, human first name (short, professional, gender-neutral, "
                            "NOT 'Alex'), like a real teammate — e.g. Sage, Rowan, Quinn, Avery.\n"
                            "needs_execution = true if the work involves writing/running code, "
                            "scripts, shell commands, compiling, rendering, data crunching, or CLI "
                            "tools (developers, data scientists, security, video/3D, DevOps, "
                            "automation); false for advisory/writing/planning (legal, PR, HR, "
                            "content, strategy).\n"
                            'Return JSON: {"name":"FirstName",'
                            '"role_slug":"snake_case_role",'
                            '"display_name":"Job Title",'
                            '"summary":"<8-12 words: what they do>",'
                            '"system_prompt":"You are <name>, ... (max 100 words)",'
                            '"needs_execution":true|false}'
                        ),
                    },
                ],
                None,
                0.2,
                max_tokens=320,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            return {
                "name": (data.get("name") or fallback["name"]).strip(),
                "role_slug": data.get("role_slug") or fallback["role_slug"],
                "display_name": data.get("display_name") or fallback["display_name"],
                "system_prompt": data.get("system_prompt") or fallback["system_prompt"],
                "summary": data.get("summary") or fallback["summary"],
                "needs_execution": bool(data.get("needs_execution", False)),
            }
        except Exception as e:
            log.warning(f"_generate_role failed: {e}")
            return fallback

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
