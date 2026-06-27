from app.db.client import supabase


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

        overview: list[dict] = []
        for d in departments:
            employees = d.pop("department_employees", []) or []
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

    def remove_department_tool(self, company_id: str, department_id: str, provider: str) -> None:
        (
            supabase.table("department_tools")
            .delete()
            .eq("company_id", company_id)
            .eq("department_id", department_id)
            .eq("provider", provider)
            .execute()
        )
