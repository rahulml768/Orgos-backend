"""Dynamic workflow executor — reads step definitions from DB at runtime."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from app.workflows.renderer import render_template
from app.workflows.types import (
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_RUNNING,
    RUN_WAITING_APPROVAL,
    STEP_AGENT,
    STEP_APPROVAL,
    STEP_DONE,
    STEP_FAILED,
    STEP_PARALLEL,
    STEP_RUNNING,
    STEP_WAITING,
)
from app.repositories.workflow_repository import WorkflowRepository
from app.repositories.agent_repository import AgentRepository
from app.services.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)

_OUTPUT_CAP = 3500
_MAX_STEPS_PER_TICK = 12


class WorkflowEngine:
    """Executes workflow templates dynamically — no hardcoded graphs."""

    def __init__(self):
        self._repo = WorkflowRepository()
        self._agents = AgentRepository()

    def start_and_run(
        self,
        company_id: str,
        department_id: str,
        template: dict,
        inputs: dict,
        *,
        started_by: str | None = None,
    ) -> dict:
        run = self._repo.create_run(
            company_id=company_id,
            department_id=department_id,
            template=template,
            inputs=inputs,
            started_by=started_by,
        )
        if not run:
            raise RuntimeError("Could not create workflow run")
        return self._execute_until_pause(run, company_id, template)

    def advance(self, run_id: str, company_id: str, template: dict) -> dict:
        run = self._repo.get_run(run_id, company_id)
        if not run:
            raise ValueError("Workflow run not found")
        if run["status"] in (RUN_COMPLETED, RUN_CANCELLED, RUN_FAILED):
            return self._enrich_run(run, template)
        return self._execute_until_pause(run, company_id, template)

    def resume_after_approval(
        self,
        run_id: str,
        company_id: str,
        *,
        approved: bool,
        feedback: str | None = None,
    ) -> dict | None:
        run = self._repo.get_run(run_id, company_id)
        if not run or run["status"] != RUN_WAITING_APPROVAL:
            return run

        template = self._load_template_for_run(run)
        if not template:
            return run

        state = run.get("state") or {}
        step_id = state.get("pending_step_id")
        steps_state = state.setdefault("steps", {})

        if not approved:
            if step_id:
                steps_state[step_id] = {
                    **steps_state.get(step_id, {}),
                    "status": STEP_FAILED,
                    "output": feedback or "Rejected by reviewer",
                }
            return self._repo.update_run(run_id, company_id, {
                "status": RUN_CANCELLED,
                "error": feedback or "Approval rejected",
                "state": state,
            })

        if step_id:
            steps_state[step_id] = {
                **steps_state.get(step_id, {}),
                "status": STEP_DONE,
                "output": "Approved",
            }
        state.pop("pending_approval_id", None)
        state.pop("pending_step_id", None)

        idx = int(run.get("current_step_index") or 0) + 1
        run = self._repo.update_run(run_id, company_id, {
            "status": RUN_RUNNING,
            "current_step_index": idx,
            "state": state,
        })
        return self._execute_until_pause(run, company_id, template)

    def _load_template_for_run(self, run: dict) -> dict | None:
        if run.get("template_id"):
            try:
                res = (
                    self._repo._db.table("workflow_templates")
                    .select("*")
                    .eq("id", run["template_id"])
                    .limit(1)
                    .execute()
                )
                if res.data:
                    return res.data[0]
            except Exception:
                pass
        dept = self._agents.get_department(run.get("department_id"))
        if not dept:
            return None
        tpl_id = self._repo.department_template_id_for_name(dept.get("name") or "")
        if not tpl_id:
            return None
        return self._repo.get_template_by_slug(tpl_id, run.get("template_slug") or "")

    def _execute_until_pause(self, run: dict, company_id: str, template: dict) -> dict:
        definition = template.get("definition") or {}
        steps = definition.get("steps") or []
        run_id = run["id"]
        department_id = run["department_id"]
        inputs = run.get("inputs") or {}
        state = dict(run.get("state") or {"steps": {}, "context": {}})
        state.setdefault("steps", {})
        idx = int(run.get("current_step_index") or 0)

        run = self._repo.update_run(run_id, company_id, {"status": RUN_RUNNING}) or run
        steps_run = 0

        while idx < len(steps) and steps_run < _MAX_STEPS_PER_TICK:
            step = steps[idx]
            step_id = step.get("id") or f"step_{idx}"

            if not self._deps_met(step, state):
                log.warning(f"Workflow {run_id}: deps not met for {step_id}")
                break

            steps_state = state["steps"]
            steps_state[step_id] = {**steps_state.get(step_id, {}), "status": STEP_RUNNING, "kind": step.get("kind")}

            try:
                outcome = self._run_step(company_id, department_id, run_id, step, inputs, state, template)
            except Exception as e:
                log.error(f"Workflow step failed [{step_id}]: {e}")
                steps_state[step_id] = {"status": STEP_FAILED, "output": str(e)[:500]}
                return self._repo.update_run(run_id, company_id, {
                    "status": RUN_FAILED,
                    "error": str(e),
                    "current_step_index": idx,
                    "state": state,
                })

            if outcome.get("wait"):
                steps_state[step_id]["status"] = STEP_WAITING
                state["pending_step_id"] = step_id
                state["pending_approval_id"] = outcome.get("approval_id")
                return self._repo.update_run(run_id, company_id, {
                    "status": RUN_WAITING_APPROVAL,
                    "current_step_index": idx,
                    "state": state,
                })

            steps_state[step_id] = {
                "status": STEP_DONE,
                "role": outcome.get("role"),
                "agent": outcome.get("agent_name"),
                "output": outcome.get("output", "")[:_OUTPUT_CAP],
                "summary": outcome.get("summary", "")[:800],
            }
            idx += 1
            steps_run += 1
            self._repo.update_run(run_id, company_id, {"current_step_index": idx, "state": state})

        final_status = RUN_COMPLETED if idx >= len(steps) else RUN_RUNNING
        updated = self._repo.update_run(run_id, company_id, {"status": final_status, "current_step_index": idx})
        # If the persist failed (e.g. transient network drop), don't return a null
        # status to the caller — fall back to the intended state. A re-`advance`
        # reconciles the DB from current_step_index.
        run = updated or {**run, "status": final_status, "current_step_index": idx, "state": state}
        return self._enrich_run(run, template)

    _CONTEXT_STEP_CAP = 700
    _CONTEXT_MAX_STEPS = 8

    def _prior_outputs_context(self, state: dict) -> str:
        """Compact digest of already-completed step outputs, handed to each agent
        as context. A synthesis step (e.g. the director's final report) then builds
        on prior work directly instead of re-delegating / re-researching / fetching
        files to retrieve outputs that already exist in the run."""
        steps_state = state.get("steps") or {}
        parts: list[str] = []
        for sid, info in steps_state.items():
            if info.get("status") != STEP_DONE:
                continue
            text = (info.get("summary") or info.get("output") or "").strip()
            if not text:
                continue
            label = info.get("role") or info.get("kind") or sid
            parts.append(f"[{sid} — {label}]\n{text[:self._CONTEXT_STEP_CAP]}")
        if not parts:
            return ""
        parts = parts[-self._CONTEXT_MAX_STEPS:]
        return (
            "WORK ALREADY COMPLETED IN THIS WORKFLOW (use it directly — do NOT "
            "re-research, re-delegate, or fetch files to retrieve it):\n\n"
            + "\n\n".join(parts)
        )

    def _deps_met(self, step: dict, state: dict) -> bool:
        deps = step.get("depends_on") or []
        if not deps:
            return True
        steps_state = state.get("steps") or {}
        return all((steps_state.get(d) or {}).get("status") == STEP_DONE for d in deps)

    def _run_step(
        self,
        company_id: str,
        department_id: str,
        run_id: str,
        step: dict,
        inputs: dict,
        state: dict,
        template: dict,
    ) -> dict:
        kind = step.get("kind")
        if kind == STEP_AGENT:
            return self._run_agent_step(company_id, department_id, step, inputs, state)
        if kind == STEP_PARALLEL:
            return self._run_parallel_step(company_id, department_id, step, inputs, state)
        if kind == STEP_APPROVAL:
            return self._run_approval_step(company_id, department_id, run_id, step, inputs, state, template)
        raise ValueError(f"Unknown step kind: {kind}")

    def _run_agent_step(
        self, company_id: str, department_id: str, step: dict, inputs: dict, state: dict,
    ) -> dict:
        from app.agents.registry import agent_for

        role = (step.get("role") or "").strip().lower()
        task = render_template(step.get("task") or "", inputs, state)
        node = self._agents.find_in_department(department_id, role)
        if not node:
            raise RuntimeError(f"No active agent for role '{role}' in department")

        context = self._prior_outputs_context(state)
        log.info(f"Workflow agent step: {role} — {task[:80]}")
        agent = agent_for(company_id, node, depth=0)
        result = agent.run(task, context)
        output = (result.get("output") or "").strip()
        return {
            "role": role,
            "agent_name": node.get("name"),
            "output": output,
            "summary": output[:800],
        }

    def _run_parallel_step(
        self, company_id: str, department_id: str, step: dict, inputs: dict, state: dict,
    ) -> dict:
        branches = step.get("branches") or []
        outputs: dict[str, str] = {}

        def run_branch(branch: dict) -> tuple[str, str]:
            sub = {**step, "kind": STEP_AGENT, "role": branch["role"], "task": branch["task"],
                   "id": branch.get("id") or branch["role"]}
            out = self._run_agent_step(company_id, department_id, sub, inputs, state)
            bid = branch.get("id") or branch["role"]
            state.setdefault("steps", {})[bid] = {
                "status": STEP_DONE,
                "role": branch["role"],
                "output": out["output"][:_OUTPUT_CAP],
            }
            return bid, out["output"]

        with ThreadPoolExecutor(max_workers=min(4, len(branches) or 1)) as pool:
            futures = [pool.submit(run_branch, b) for b in branches]
            for fut in as_completed(futures):
                bid, text = fut.result()
                outputs[bid] = text

        combined = "\n\n---\n\n".join(f"[{k}]\n{v[:1200]}" for k, v in outputs.items())
        return {"role": "parallel", "output": combined, "summary": f"{len(outputs)} branches completed"}

    def _run_approval_step(
        self,
        company_id: str,
        department_id: str,
        run_id: str,
        step: dict,
        inputs: dict,
        state: dict,
        template: dict,
    ) -> dict:
        title = render_template(step.get("title") or "Workflow approval required", inputs, state)
        approval = ApprovalService().request_approval(
            company_id=company_id,
            title=title,
            type=step.get("approval_type") or "workflow_gate",
            payload={
                "workflow_run_id": run_id,
                "workflow_step_id": step.get("id"),
                "workflow_slug": template.get("slug"),
                "inputs": inputs,
            },
            department_id=department_id,
            risk_level=step.get("risk_level") or "high",
            created_by="workflow_engine",
        )
        if not approval:
            raise RuntimeError("Could not create approval for workflow gate")
        return {"wait": True, "approval_id": approval["id"]}

    def _enrich_run(self, run: dict | None, template: dict) -> dict:
        if not run:
            return {}
        definition = template.get("definition") or {}
        steps = definition.get("steps") or []
        idx = int(run.get("current_step_index") or 0)
        progress = {
            "total_steps": len(steps),
            "completed_steps": sum(
                1 for s in steps
                if (run.get("state") or {}).get("steps", {}).get(s.get("id"), {}).get("status") == STEP_DONE
            ),
            "current_step_index": idx,
            "current_step_id": steps[idx].get("id") if idx < len(steps) else None,
        }
        return {**run, "template_name": template.get("name"), "progress": progress}
