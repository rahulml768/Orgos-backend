from app.db.client import supabase
from app.repositories.department_authority_repository import DepartmentAuthorityRepository


def _invalidate_alex_snapshot(company_id: str) -> None:
    """Bust the CEO agent's cached company snapshot so a UI-driven install/uninstall
    is reflected immediately. Imported lazily to avoid a circular import at load."""
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception:
        pass


class DepartmentService:
    def get_departments_overview(self, company_id: str) -> list[dict]:
        dept_result = (
            supabase.table("departments")
            .select("id,name,status,installed_at,department_employees(*)")
            .eq("company_id", company_id)
            .order("created_at")
            .execute()
        )
        departments = dept_result.data or []

        template_result = (
            supabase.table("department_templates")
            .select("id,name,department_template_integrations(provider,is_required)")
            .eq("is_active", True)
            .execute()
        )
        template_by_name = {t["name"].lower(): t for t in (template_result.data or [])}

        tools_result = (
            supabase.table("department_tools")
            .select("department_id,provider")
            .eq("company_id", company_id)
            .execute()
        )
        custom_tools_by_dept: dict[str, set[str]] = {}
        for row in (tools_result.data or []):
            custom_tools_by_dept.setdefault(row["department_id"], set()).add(row["provider"])

        integrations_result = (
            supabase.table("integrations")
            .select("provider,status")
            .eq("company_id", company_id)
            .eq("status", "connected")
            .execute()
        )
        connected = {i["provider"] for i in (integrations_result.data or [])}

        authorities = DepartmentAuthorityRepository().list_for_company(company_id)
        managers_by_dept: dict[str, list[dict]] = {}
        for auth_row in authorities:
            dept_id = auth_row.get("department_id")
            if not dept_id:
                continue
            first = (auth_row.get("first_name") or "").strip()
            last = (auth_row.get("last_name") or "").strip()
            name = f"{first} {last}".strip() or (auth_row.get("email") or "Manager")
            managers_by_dept.setdefault(str(dept_id), []).append({
                "user_id": auth_row.get("user_id"),
                "name": name,
                "email": auth_row.get("email"),
                "authority_type": auth_row.get("authority_type") or "head",
                "department_role": auth_row.get("department_role"),
            })

        from app.data.agent_avatars import avatar_slug

        overview: list[dict] = []
        for d in departments:
            # A skill (Piper's decks, Kai's Meta ads) is part of its host, not a person:
            # the team a founder sees is the people, not the machinery.
            from app.services.departments.modules import shown
            employees = shown(d.pop("department_employees", []) or [])
            # Name the portrait each agent wears, so the UI renders a face instead of
            # guessing from the role string on the client.
            for e in employees:
                e["avatar"] = avatar_slug(e.get("role"), e.get("name"))
            template = template_by_name.get((d.get("name") or "").lower())
            required_tools = []
            optional_tools = []
            for ti in (template or {}).get("department_template_integrations", []):
                item = {"provider": ti["provider"], "required": bool(ti.get("is_required"))}
                if item["required"]:
                    required_tools.append(item)
                else:
                    optional_tools.append(item)

            custom_tools = [
                {"provider": p, "required": False}
                for p in sorted(custom_tools_by_dept.get(d["id"], set()))
                if p not in {x["provider"] for x in required_tools + optional_tools}
            ]

            all_tools = required_tools + optional_tools + custom_tools
            for t in all_tools:
                t["connected"] = t["provider"] in connected

            overview.append({
                **d,
                "employees": employees,
                "tools": all_tools,
                "managers": managers_by_dept.get(str(d["id"]), []),
            })
        return overview

    def add_department_tool(self, company_id: str, department_id: str, provider: str) -> dict | None:
        result = (
            supabase.table("department_tools")
            .upsert(
                {
                    "company_id": company_id,
                    "department_id": department_id,
                    "provider": provider,
                },
                on_conflict="department_id,provider",
            )
            .execute()
        )
        return result.data[0] if result.data else None

    def uninstall_department(self, company_id: str, department_id: str) -> None:
        dept = (
            supabase.table("departments")
            .select("id,name")
            .eq("id", department_id)
            .eq("company_id", company_id)
            .maybe_single()
            .execute()
            .data
        )
        if not dept:
            raise ValueError("Department not found")
        name = dept.get("name") or "a department"
        supabase.table("departments").delete().eq("id", department_id).execute()
        from app.services.company import activity_log
        activity_log.record(
            company_id, "department_removed", actor_type="system", actor_name="Agentra",
            entity_type="department", entity_id=department_id, entity_title=name,
        )
        # Alex caches the company snapshot (which teams exist) with a 120s TTL and
        # only busts it on his OWN mutations. Installing/uninstalling from the UI
        # bypasses him, so bust it here or he keeps seeing the old team list.
        _invalidate_alex_snapshot(company_id)
        # The removal itself is a decision worth Alex remembering - without this, nothing
        # distinguishes "this team was deliberately removed" from "it was never installed",
        # so a later request naming it just gets the generic re-create-it proposal, with no
        # awareness the founder took it out on purpose. Uses the same decision-memory store
        # record_decision writes to. No department_id here - the row is already gone by
        # this point, and that column isn't nullable-on-insert, only nulled by the FK's
        # ON DELETE SET NULL when a row it points to is removed AFTER the fact.
        try:
            from app.repositories.decision_repository import DecisionRepository
            DecisionRepository().record(
                company_id,
                summary=f"Uninstalled the {name} department",
                decision=f"Removed {name} and its AI employees from the org",
                rationale="Uninstalled via the Departments page",
                decided_by="founder",
            )
        except Exception:
            pass

    def remove_department_tool(self, company_id: str, department_id: str, provider: str) -> None:
        (
            supabase.table("department_tools")
            .delete()
            .eq("company_id", company_id)
            .eq("department_id", department_id)
            .eq("provider", provider)
            .execute()
        )

    def create_agent(
        self,
        company_id: str,
        name: str,
        role: str,
        description: str,
        department_id: str | None = None,
        department_name: str | None = None,
    ) -> dict:
        """Create a permanent custom agent. Creates the department if needed."""
        # Resolve or create the department
        if not department_id and department_name:
            existing = (
                supabase.table("departments")
                .select("id")
                .eq("company_id", company_id)
                .ilike("name", department_name.strip())
                .limit(1)
                .execute()
                .data or []
            )
            if existing:
                department_id = existing[0]["id"]
            else:
                dept_row = (
                    supabase.table("departments")
                    .insert({"company_id": company_id, "name": department_name.strip().title()})
                    .execute()
                    .data[0]
                )
                department_id = dept_row["id"]

        if not department_id:
            raise ValueError("department_id or department_name is required")

        # Generate system_prompt + decide execution capability via one LLM call.
        system_prompt, needs_exec = self._generate_agent_prompt(company_id, name, role, description)
        capabilities = ["shell"] if needs_exec else []

        # Derive a clean role slug
        role_slug = role.strip().lower().replace(" ", "_").replace("-", "_")

        agent_row = (
            supabase.table("department_employees")
            .insert({
                # no company_id column - scoped to the company via department_id
                "department_id": department_id,
                "name": name.strip(),
                "role": role_slug,
                "field": role.strip(),
                "system_prompt": system_prompt,
                "is_active": True,
                "node_type": "employee",
            })
            .execute()
            .data[0]
        )
        agent_row["capabilities"] = capabilities
        if capabilities:
            try:
                supabase.table("department_employees").update(
                    {"capabilities": capabilities}
                ).eq("id", agent_row["id"]).execute()
            except Exception as e:
                import logging
                logging.getLogger(__name__).info(
                    f"capabilities not persisted ({e}); keyword fallback still applies"
                )
        return agent_row

    def _company_departments(self, company_id: str) -> dict[str, str]:
        """Return {department_id: name} for this company. department_employees has
        no company_id column, so all company-scoping goes through departments."""
        rows = (
            supabase.table("departments")
            .select("id,name")
            .eq("company_id", company_id)
            .execute()
            .data or []
        )
        return {d["id"]: d["name"] for d in rows}

    def search_agents(self, company_id: str, query: str) -> list[dict]:
        """Find agents matching name/role/field. Excludes ephemeral rows."""
        q = query.strip()
        if len(q) < 2:
            return []
        dept_map = self._company_departments(company_id)
        if not dept_map:
            return []
        pattern = f"%{q}%"
        try:
            rows = (
                supabase.table("department_employees")
                .select("id,name,role,field,is_active,is_temporary,department_id")
                .in_("department_id", list(dept_map.keys()))
                .or_(f"name.ilike.{pattern},role.ilike.{pattern},field.ilike.{pattern}")
                .order("is_active", desc=True)
                .limit(8)
                .execute()
                .data or []
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"search_agents failed: {e}")
            return []

        rows = [r for r in rows if not r.get("is_temporary")]
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "role": r.get("field") or r.get("role") or "",
                "is_active": bool(r["is_active"]),
                "department": {
                    "id": r["department_id"],
                    "name": dept_map.get(r["department_id"], "Unknown"),
                },
            }
            for r in rows
        ]

    def activate_agent(self, company_id: str, agent_id: str) -> dict:
        """Reactivate an inactive agent (scoped to the company via its department)."""
        dept_ids = list(self._company_departments(company_id).keys())
        if not dept_ids:
            return {}
        result = (
            supabase.table("department_employees")
            .update({"is_active": True})
            .eq("id", agent_id)
            .in_("department_id", dept_ids)
            .execute()
        )
        return result.data[0] if result.data else {}

    def _generate_agent_prompt(
        self,
        company_id: str,
        name: str,
        role: str,
        description: str,
    ) -> tuple[str, bool]:
        """Return (system_prompt, needs_execution). needs_execution decides whether
        this agent (of ANY domain) gets code/command execution tools - judged by
        the LLM from the role + description, not a fixed keyword list."""
        import json as _json
        import re as _re
        fallback = f"You are {name}, {role}. {description}"
        try:
            from app.agents.base import llm, GROQ_TEMPERATURE_CHAT
            company_name = (
                (supabase.table("companies").select("name").eq("id", company_id).limit(1).execute().data or [{}])[0].get("name")
                or "the company"
            )
            resp = llm(
                [
                    {
                        "role": "system",
                        "content": (
                            "You define AI agent personas. Return ONLY valid JSON, no markdown fences."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Define an AI agent named '{name}' working as {role} at {company_name}.\n"
                            f"What they do: {description}\n\n"
                            "system_prompt: state their name and role, list 3-4 key responsibilities "
                            "from the description, specify a direct/concrete/actionable output style, "
                            "and note they never say 'I am an AI'. Max 120 words.\n"
                            "needs_execution: true if their work involves writing/running code, "
                            "scripts, shell commands, compiling, data crunching, or CLI tools "
                            "(developers, data scientists, security, automation, video/3D, DevOps); "
                            "false for advisory/writing/planning roles.\n"
                            'Return JSON: {"system_prompt": "...", "needs_execution": true|false}'
                        ),
                    },
                ],
                None,
                GROQ_TEMPERATURE_CHAT,
                max_tokens=300,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=_re.MULTILINE).strip()
            data = _json.loads(raw)
            prompt = (data.get("system_prompt") or "").strip() or fallback
            return prompt, bool(data.get("needs_execution", False))
        except Exception:
            return fallback, False
