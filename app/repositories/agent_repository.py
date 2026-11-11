from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class AgentRepository(BaseRepository):
    """
    Loads AI employees as executable agent nodes and builds the delegation graph.
    Backed by `department_employees`; graph columns (parent_id, node_type, field,
    tools) are read with safe defaults so this works before migration 019 too.
    """

    def __init__(self):
        super().__init__("department_employees")

    def _select(self) -> str:
        # Select * so new graph columns are included once migration 019 has run;
        # callers use .get() with defaults for forward/backward compatibility.
        return "*"

    def get_node(self, agent_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select(self._select())
                .eq("id", agent_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"get_node failed: {e}")
            return None

    def get_all_by_company(self, company_id: str) -> list:
        """All active agent nodes for a company across every department.

        department_employees has NO company_id column, so we resolve via the
        company's departments (a prior version filtered company_id directly and
        always errored → empty list)."""
        try:
            depts = (
                self._db.table("departments")
                .select("id")
                .eq("company_id", company_id)
                .execute()
                .data or []
            )
            dept_ids = [d["id"] for d in depts if d.get("id")]
            if not dept_ids:
                return []
            return (
                self._db.table(self._table)
                .select(self._select())
                .in_("department_id", dept_ids)
                .eq("is_active", True)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"get_all_by_company failed: {e}")
            return []

    def get_by_department(self, department_id: str, active_only: bool = True) -> list:
        try:
            q = self._db.table(self._table).select(self._select()).eq("department_id", department_id)
            if active_only:
                q = q.eq("is_active", True)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"get_by_department failed: {e}")
            return []

    def find_in_department(self, department_id: str, role_or_name: str) -> dict | None:
        """Resolve a delegate target by role or name (case-insensitive)."""
        nodes = self.get_by_department(department_id)
        needle = (role_or_name or "").strip().lower()
        if not needle:
            return None
        # A role is exact. A name can belong to a person AND their skills (Jordan makes images
        # and, as Piper's pipeline, decks): the name means the person; their skills are reached
        # by role. See modules.ABSORBED. A name that matches nobody (a person who has left the
        # team) finds nobody: the caller says who is on the team, and the model picks again
        # from the people who are actually there.
        from app.services.departments.modules import ABSORBED
        for n in nodes:
            if (n.get("role") or "").lower() == needle:
                return n
        for n in nodes:
            if (n.get("name") or "").lower() == needle and (n.get("role") or "").lower() not in ABSORBED:
                return n
        for n in nodes:
            if (n.get("name") or "").lower() == needle:
                return n
        for n in nodes:
            if needle in (n.get("role") or "").lower() or needle in (n.get("name") or "").lower():
                return n
        return None

    def get_children(self, parent_id: str) -> list:
        """Direct reports of a node (graph edges). Empty if migration 019 not run."""
        try:
            return (
                self._db.table(self._table)
                .select(self._select())
                .eq("parent_id", parent_id)
                .eq("is_active", True)
                .execute()
                .data or []
            )
        except Exception:
            return []  # parent_id column may not exist yet

    def get_company(self, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table("companies")
                .select("id, name, industry, description, website, knowledge")  # knowledge: the fact sheet from their own site, read by every agent's context
                .eq("id", company_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception:
            return None

    def get_department(self, department_id: str) -> dict | None:
        try:
            res = (
                self._db.table("departments")
                .select("id, name, company_id")
                .eq("id", department_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception:
            return None

    def department_tools(self, company_id: str, department_id: str) -> list[str]:
        """Providers connected for this department (scopes what agents can act on)."""
        try:
            rows = (
                self._db.table("department_tools")
                .select("provider")
                .eq("company_id", company_id)
                .eq("department_id", department_id)
                .execute()
                .data or []
            )
            return [r["provider"] for r in rows]
        except Exception:
            return []

    # ── Graph configuration (used to wire the hierarchy dynamically) ──

    def set_graph_meta(
        self,
        agent_id: str,
        *,
        node_type: str | None = None,
        field: str | None = None,
        parent_id: str | None = None,
        tools: list[str] | None = None,
    ) -> dict | None:
        data: dict = {}
        if node_type is not None:
            data["node_type"] = node_type
        if field is not None:
            data["field"] = field
        if parent_id is not None:
            data["parent_id"] = parent_id
        if tools is not None:
            data["tools"] = tools
        if not data:
            return None
        try:
            res = self._db.table(self._table).update(data).eq("id", agent_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"set_graph_meta failed (run migration 019?): {e}")
            return None

    def create_agent(
        self,
        department_id: str,
        name: str,
        role: str,
        system_prompt: str,
        *,
        node_type: str = "specialist",
        field: str | None = None,
        parent_id: str | None = None,
        tools: list[str] | None = None,
    ) -> dict | None:
        record = {
            "department_id": department_id,
            "name": name,
            "role": role,
            "system_prompt": system_prompt,
            "is_active": True,
        }
        # Graph columns added optimistically; ignored gracefully pre-migration.
        record["node_type"] = node_type
        if field is not None:
            record["field"] = field
        if parent_id is not None:
            record["parent_id"] = parent_id
        if tools is not None:
            record["tools"] = tools
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"create_agent failed: {e}")
            return None
