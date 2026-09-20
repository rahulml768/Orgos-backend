"""
ExternalAgentAdapter - runs a hired, PAID third-party agent inside our fabric.

An external agent is a normal department_employees row whose capabilities
include "external". The registry routes it here instead of to a native class.
The adapter enforces the containment rules that make renting a stranger's agent
safe:

  1. SCOPED MEMORY ONLY. It sees its own department's memory and its own past
     work - NEVER the company-wide tier. (Native agents get three tiers in
     base._recall; here the company `search` tier is deliberately absent.)
  2. ENTITLEMENT GATE. If the subscription behind it is paused or cancelled,
     the agent refuses to run. No active entitlement record → no execution.
  3. NO SIDE-EFFECT TOOLS. It gets no shell, no integrations, no delegation -
     it receives a task + scoped context, returns work. Anything risky it wants
     done goes through a human approval like everyone else.
  4. REMOVAL = FORGETTING. HiringService.remove_external_agent purges every
     memory row it wrote; re-hiring later starts blank.

The vendor call itself is a plain HTTPS POST to the endpoint configured on the
entitlement ({url, auth_header?, timeout_s?}). We send the task and the scoped
context; we expect JSON back with an `output` field (falls back to raw text).
"""

import json

from app.agents.base import EmployeeAgent
from app.repositories.entitlement_repository import EntitlementRepository
from app.repositories.memory_repository import MemoryRepository
from app.core.http_client import get_client
from app.core.webhook_signing import signed_headers
from app.core.logger import get_logger

log = get_logger(__name__)

_MEM_LINES = 4          # scoped memory lines per tier (dept / own)
_SNIPPET = 200          # chars per memory line shared with the vendor
_DEFAULT_TIMEOUT_S = 90


class ExternalAgentAdapter(EmployeeAgent):

    ROLE = "external_agent"

    # ── Scoped memory (department + own; company-wide tier removed) ──────────

    def _scoped_memory(self) -> str:
        mem = MemoryRepository()
        dept = mem.get_department_memory(self.company_id, self._dept_id, _MEM_LINES)
        mine = mem.get_agent_memory(self.company_id, self._agent_id, _MEM_LINES)
        lines = []
        for label, rows in (("team", dept), ("yours", mine)):
            for r in rows:
                c = (r.get("content") or "").strip()
                if c:
                    lines.append(f"[{label}] {c[:_SNIPPET]}")
        return "\n".join(lines)

    def _recall(self, args: dict):
        """Override: external agents never search company-wide memory."""
        query = (args.get("query") or "").strip()
        mem = MemoryRepository()
        dept = mem.get_department_memory(self.company_id, self._dept_id, 3)
        mine = mem.get_agent_memory(self.company_id, self._agent_id, 3)
        def snip(rows):
            return [(r.get("content") or "")[:160] for r in rows if r.get("content")]
        hits = {"team": snip(dept), "mine": snip(mine)}
        return ({"query": query, "found": sum(len(v) for v in hits.values()),
                 "memory": hits, "scope": "department-only (external agent)"},
                {"type": "memory_recalled", "query": query, "agent": self.ROLE})

    # ── No native tool surface ────────────────────────────────────────────────

    def _has_capability(self, cap: str) -> bool:
        return False  # no shell, no integrations, no image gen - containment

    # ── Run = entitlement gate → vendor call → record ─────────────────────────

    def run(self, task: str, context: str = "") -> dict:
        self._task = task
        name = self.node.get("name") or "External agent"

        ent = EntitlementRepository().get_for_employee(self._agent_id) if self._agent_id else None
        if not ent:
            return self._refuse(f"{name} has no entitlement record - it can't run until the "
                                "subscription is set up (deploy creates it).")
        if ent.get("status") != "active":
            return self._refuse(f"{name}'s subscription is {ent.get('status')} - resume it in "
                                "Team settings to use this agent again.")

        endpoint = ent.get("endpoint") or {}
        url = (endpoint.get("url") or "").strip()
        if not url:
            return self._refuse(f"{name} has no adapter endpoint configured. Add the vendor URL "
                                "on its entitlement to activate it.")

        scoped = self._scoped_memory()
        # A FILTERED view of the job file, never the file itself (see job_file.
        # render_for_external). A rented agent gets the rules its work has to obey and its
        # own brief - not the founder's raw message, which can carry anything, and not what
        # other teams found. Containment is the whole reason this adapter exists; handing a
        # vendor the shared file because it is convenient would undo rule 1 above.
        job = getattr(self, "_job", None)
        job_rules = ""
        if job is not None:
            try:
                job_rules = job.render_for_external(viewer=self.node.get("name") or "")
            except Exception as e:
                log.info(f"external job file render skipped: {e}")
        joined = "\n\n".join(p for p in ((context or ""), job_rules) if p.strip())
        payload = {
            "task": task,
            "context": joined[:2000],
            "memory": scoped,                       # dept + own ONLY - by design
            "agent": {"name": name, "role": self.node.get("role"),
                      "field": self.node.get("field")},
        }
        headers = {"Content-Type": "application/json"}
        auth = (endpoint.get("auth_header") or "").strip()
        if auth:
            headers["Authorization"] = auth
        timeout = float(endpoint.get("timeout_s") or _DEFAULT_TIMEOUT_S)

        # Sign the exact bytes we send so the vendor can verify the call is really Zavorik AI.
        body = json.dumps(payload)
        headers.update(signed_headers(endpoint.get("signing_secret"), body))

        try:
            resp = get_client().post(url, content=body, headers=headers, timeout=timeout)
            resp.raise_for_status()
            # A JSON object → honour ONLY the contract fields (an empty output field
            # means empty; don't fall back to the raw JSON string and pass '{"output":""}'
            # through as if it were real work). Raw body is used only for a non-JSON reply.
            output, is_json_obj = "", False
            try:
                data = resp.json()
                if isinstance(data, dict):
                    is_json_obj = True
                    output = (data.get("output") or data.get("result") or data.get("text") or "").strip()
            except Exception:
                is_json_obj = False
            if not is_json_obj:
                output = (resp.text or "").strip()
        except Exception as e:
            log.warning(f"external agent call failed ({name}): {e}")
            return self._refuse(f"{name} (vendor: {ent.get('vendor') or 'unknown'}) couldn't be "
                                f"reached: {str(e)[:160]}. The task was not performed.")

        if not output:
            return self._refuse(f"{name} returned an empty response. The task was not performed.")

        # Persist what it produced - scoped to ITS department + itself, never company-wide.
        try:
            MemoryRepository().save(
                company_id=self.company_id, memory_type="agent_learning",
                title=f"{self.node.get('role')} output",
                content=output[:320], source=f"external:{ent.get('vendor') or 'vendor'}",
                department_id=self._dept_id, agent_id=self._agent_id,
            )
        except Exception as e:
            log.info(f"external memory save failed: {e}")

        return {
            "agent": name,
            "role": self.node.get("role"),
            "output": output,
            "actions": [{"type": "external_agent_ran", "vendor": ent.get("vendor"),
                         "agent": self.ROLE}],
            "delegations": [],
            "external": True,
        }

    def _refuse(self, reason: str) -> dict:
        return {"agent": self.node.get("name"), "role": self.node.get("role"),
                "output": reason, "actions": [{"type": "external_agent_blocked"}],
                "delegations": [], "external": True, "blocked": True}
