"""Shared base for every HR pipeline specialist."""

from __future__ import annotations

from app.agents.base import EmployeeAgent, llm, GROQ_TEMPERATURE_CHAT
from app.agents.hr.prompts import GROUNDED_RECORDS, SYNTH_DEFAULT, compose
from app.agents.hr.tooling import SHARED_READ
from app.core.logger import get_logger
from app.services.hiring.hiring_service import HiringService

log = get_logger(__name__)


class HRSpecialist(EmployeeAgent):
    """Shared read tools + injectable HiringService for every HR pipeline specialist."""

    def __init__(
        self,
        company_id: str,
        node: dict,
        *,
        depth: int = 0,
        hiring: HiringService | None = None,
    ):
        super().__init__(company_id, node, depth=depth)
        self._hiring_svc = hiring

    @property
    def _hiring(self) -> HiringService:
        """Lazy default; tests inject via `_hiring_svc` or the `hiring=` constructor arg."""
        svc = getattr(self, "_hiring_svc", None)
        if svc is None:
            svc = HiringService()
            self._hiring_svc = svc
        return svc

    def _hr_dept_id(self) -> str | None:
        return self.node.get("department_id")

    def _role_brief(self) -> str:
        return compose(GROUNDED_RECORDS)

    def _stage_refused(self, row, tool: str):
        """A refused stage move, shaped as an error the agent will actually report.

        The service hands the refusal back as {"error": ...} rather than raising, so without
        this check it would be passed on as `{"candidate": {...}}` and read as a candidate -
        the move would look like it worked, which is the one outcome a guard must not produce.
        """
        if isinstance(row, dict) and row.get("error"):
            return ({"error": row["error"], "stage": row.get("stage"),
                     "instruction": "Say which step has not happened yet and do that one "
                                    "instead. Do not retry this move or reword it."},
                    {"type": "error", "tool": tool})
        return None

    def _err(self, tool_name: str, msg: str) -> tuple[dict, dict]:
        return ({"error": msg}, {"type": "error", "tool": tool_name})

    def _synth(self, instruction: str, system: str = SYNTH_DEFAULT) -> str:
        try:
            resp = llm(
                [{"role": "system", "content": system},
                 {"role": "user", "content": instruction}],
                None, GROQ_TEMPERATURE_CHAT)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"HR synth failed: {e}")
            return ""

    def _extra_tools(self) -> list:
        return list(SHARED_READ)

    def _execute_extra(self, name: str, args: dict):
        if name == "list_requisitions":
            rows = self._hiring.list_requisitions(self.company_id, args.get("status") or None)
            slim = [{"id": r["id"], "title": r.get("title"), "status": r.get("status"),
                     "hire_type": r.get("hire_type"), "headcount": r.get("headcount")}
                    for r in rows]
            return ({"requisitions": slim, "count": len(slim)},
                    {"type": "requisitions_listed", "count": len(slim),
                     "agent": getattr(self, "ROLE", "hr")})
        if name == "view_pipeline":
            rid = (args.get("requisition_id") or "").strip()
            if not rid:
                return ({"error": "requisition_id required"},
                        {"type": "error", "tool": "view_pipeline"})
            return (self._hiring.pipeline(rid),
                    {"type": "pipeline_viewed", "requisition": rid,
                     "agent": getattr(self, "ROLE", "hr")})
        return None
