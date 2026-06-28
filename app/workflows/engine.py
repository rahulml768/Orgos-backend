"""Dynamic workflow executor — reads step definitions from DB at runtime."""

from __future__ import annotations

import time
from datetime import datetime, timezone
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
    STEP_DISCUSSION,
    STEP_DONE,
    STEP_FAILED,
    STEP_PARALLEL,
    STEP_REVIEW,
    STEP_RUNNING,
    STEP_WAITING,
)
from app.workflows.phases import build_phases_for_run, current_phase_id
from app.repositories.agent_repository import AgentRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.services.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)

_OUTPUT_CAP = 3500
_MAX_STEPS_PER_TICK = 24
_PARALLEL_WORKERS = 8

# Reused pool — parallel branches + background run kicks avoid per-step pool spin-up.
_WORKFLOW_POOL = ThreadPoolExecutor(max_workers=_PARALLEL_WORKERS, thread_name_prefix="orgos-wf-")


def _audit(
    company_id: str,
    action_type: str,
    summary: str,
    *,
    run_id: str | None = None,
    department_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    payload: dict | None = None,
    actor_type: str = "workflow",
    actor_name: str | None = None,
) -> None:
    try:
        from app.services.audit_service import AuditService
        AuditService().log(
            company_id,
            action_type,
            summary,
            actor_type=actor_type,
            actor_name=actor_name or "WorkflowEngine",
            entity_type=entity_type,
            entity_id=entity_id,
            payload=payload,
            workflow_run_id=run_id,
            department_id=department_id,
        )
    except Exception as e:
        log.warning(f"workflow audit log failed: {e}")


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
        _audit(
            company_id, "workflow_run_started",
            f"Started workflow '{template.get('name') or template.get('slug')}'",
            run_id=run["id"], department_id=department_id,
            entity_type="workflow_run", entity_id=run["id"],
            payload={"slug": template.get("slug"), "inputs": inputs},
        )
        return self._execute_until_pause(run, company_id, template)

    def start_and_run_async(
        self,
        company_id: str,
        department_id: str,
        template: dict,
        inputs: dict,
        *,
        started_by: str | None = None,
    ) -> dict:
        """Create run and execute in a background thread — returns immediately."""
        run = self._repo.create_run(
            company_id=company_id,
            department_id=department_id,
            template=template,
            inputs=inputs,
            started_by=started_by,
        )
        if not run:
            raise RuntimeError("Could not create workflow run")
        _audit(
            company_id, "workflow_run_started",
            f"Started workflow '{template.get('name') or template.get('slug')}'",
            run_id=run["id"], department_id=department_id,
            entity_type="workflow_run", entity_id=run["id"],
            payload={"slug": template.get("slug"), "inputs": inputs, "background": True},
        )
        _WORKFLOW_POOL.submit(self._run_safe, run, company_id, template)
        return self._enrich_run({**run, "status": RUN_RUNNING}, template)

    def advance_async(self, run_id: str, company_id: str, template: dict) -> dict:
        """Queue continuation after approval without blocking the HTTP response."""
        run = self._repo.get_run(run_id, company_id)
        if not run:
            raise ValueError("Workflow run not found")
        if run["status"] in (RUN_COMPLETED, RUN_CANCELLED, RUN_FAILED):
            return self._enrich_run(run, template)
        _WORKFLOW_POOL.submit(self._advance_safe, run_id, company_id, template)
        return self._enrich_run({**run, "status": RUN_RUNNING}, template)

    def _run_safe(self, run: dict, company_id: str, template: dict) -> None:
        try:
            self._execute_until_pause(run, company_id, template)
        except Exception as e:
            log.error(f"Background workflow run failed [{run.get('id')}]: {e}")

    def _advance_safe(self, run_id: str, company_id: str, template: dict) -> None:
        try:
            self.advance(run_id, company_id, template)
        except Exception as e:
            log.error(f"Background workflow advance failed [{run_id}]: {e}")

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
        approval_id: str | None = None,
    ) -> dict | None:
        run = self._repo.get_run(run_id, company_id)
        if not run:
            log.warning(f"resume_after_approval: run {run_id} not found")
            return None

        state = run.get("state") or {}
        pending_aid = state.get("pending_approval_id")
        status = run.get("status") or ""

        # Allow resume whenever the run is paused on this approval (no time limit).
        at_gate = status == RUN_WAITING_APPROVAL
        if approval_id and pending_aid and pending_aid != approval_id:
            log.warning(
                f"resume_after_approval: approval {approval_id} != pending {pending_aid} "
                f"on run {run_id}"
            )
            if not at_gate:
                return run
        elif not at_gate and not (pending_aid and approval_id):
            log.warning(
                f"resume_after_approval: run {run_id} not at approval gate "
                f"(status={status})"
            )
            return run

        template = self._load_template_for_run(run)
        if not template:
            log.warning(f"resume_after_approval: no template for run {run_id}")
            return run

        step_id = state.get("pending_step_id")
        steps_state = state.setdefault("steps", {})

        if not approved:
            if step_id:
                steps_state[step_id] = {
                    **steps_state.get(step_id, {}),
                    "status": STEP_FAILED,
                    "output": feedback or "Rejected by reviewer",
                }
            state["rejection"] = {
                "feedback": feedback or "",
                "approval_id": approval_id,
                "at_step_id": step_id,
            }
            _audit(
                company_id,
                "workflow_approval_rejected",
                "Approval rejected — workflow stopped",
                run_id=run_id,
                department_id=run.get("department_id"),
                entity_type="workflow_run",
                entity_id=run_id,
                payload={"approval_id": approval_id, "feedback": feedback},
                actor_type="user",
            )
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
        # Accumulate the time parked at this gate so it never counts toward runtime.
        _wait_started = state.pop("approval_wait_started_at", None)
        if _wait_started:
            try:
                _ws = datetime.fromisoformat(str(_wait_started).replace("Z", "+00:00"))
                state["approval_wait_seconds"] = float(state.get("approval_wait_seconds") or 0) + max(
                    0.0, (datetime.now(timezone.utc) - _ws).total_seconds()
                )
            except Exception:
                pass

        idx = int(run.get("current_step_index") or 0) + 1
        run = self._repo.update_run(run_id, company_id, {
            "status": RUN_RUNNING,
            "current_step_index": idx,
            "state": state,
        })
        if not run:
            run = self._repo.get_run(run_id, company_id)
        if not run:
            return None
        _audit(
            company_id,
            "workflow_approval_resumed" if approved else "workflow_approval_rejected",
            "Approval accepted — continuing workflow" if approved else "Approval rejected — workflow stopped",
            run_id=run_id,
            department_id=run.get("department_id"),
            entity_type="workflow_run",
            entity_id=run_id,
            payload={"approval_id": approval_id, "feedback": feedback},
            actor_type="user",
        )
        _WORKFLOW_POOL.submit(self._run_safe, run, company_id, template)
        return self._enrich_run({**run, "status": RUN_RUNNING}, template)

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

        guard = self._guardrail_check(company_id, run)
        if not guard.get("allowed"):
            return self._repo.update_run(run_id, company_id, {
                "status": RUN_CANCELLED,
                "error": guard.get("reason"),
                "state": state,
            })

        while idx < len(steps) and steps_run < _MAX_STEPS_PER_TICK:
            guard = self._guardrail_check(company_id, {**run, "state": state})
            if not guard.get("allowed"):
                return self._repo.update_run(run_id, company_id, {
                    "status": RUN_CANCELLED,
                    "error": guard.get("reason"),
                    "current_step_index": idx,
                    "state": state,
                })

            step = steps[idx]
            step_id = step.get("id") or f"step_{idx}"

            if not self._deps_met(step, state):
                log.warning(f"Workflow {run_id}: deps not met for {step_id}")
                break

            steps_state = state["steps"]
            steps_state[step_id] = {**steps_state.get(step_id, {}), "status": STEP_RUNNING, "kind": step.get("kind")}
            state["last_checkpoint_at"] = datetime.now(timezone.utc).isoformat()
            state["last_checkpoint_step"] = step_id
            self._repo.update_run(run_id, company_id, {"state": state})

            kind = step.get("kind") or STEP_AGENT
            _audit(
                company_id, "workflow_step_started",
                f"Step started: {step_id} ({kind})",
                run_id=run_id, department_id=department_id,
                entity_type="workflow_step", entity_id=step_id,
                payload={"step_index": idx, "kind": kind, "role": step.get("role")},
            )

            try:
                outcome = self._run_step(company_id, department_id, run_id, step, inputs, state, template)
            except Exception as e:
                log.error(f"Workflow step failed [{step_id}]: {e}")
                steps_state[step_id] = {"status": STEP_FAILED, "output": str(e)[:500]}
                state["failure_count"] = int(state.get("failure_count") or 0) + 1
                _audit(
                    company_id, "workflow_step_failed",
                    f"Step failed: {step_id} — {str(e)[:120]}",
                    run_id=run_id, department_id=department_id,
                    entity_type="workflow_step", entity_id=step_id,
                    payload={"error": str(e)[:300]},
                )
                guard_after_fail = self._guardrail_check(company_id, {**run, "state": state})
                if not guard_after_fail.get("allowed"):
                    return self._repo.update_run(run_id, company_id, {
                        "status": RUN_CANCELLED,
                        "error": guard_after_fail.get("reason"),
                        "current_step_index": idx,
                        "state": state,
                    })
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
                # Clock the approval wait so guardrail runtime excludes it.
                state["approval_wait_started_at"] = datetime.now(timezone.utc).isoformat()
                _audit(
                    company_id, "workflow_paused_approval",
                    f"Paused for approval at step: {step_id}",
                    run_id=run_id, department_id=department_id,
                    entity_type="approval", entity_id=outcome.get("approval_id"),
                    payload={"step_id": step_id, "approval_id": outcome.get("approval_id")},
                )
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
            state["last_checkpoint_at"] = datetime.now(timezone.utc).isoformat()
            state["last_checkpoint_step"] = step_id
            _audit(
                company_id, "workflow_step_completed",
                f"Step completed: {step_id}"
                + (f" ({outcome.get('agent_name') or outcome.get('role')})" if outcome.get("role") else ""),
                run_id=run_id, department_id=department_id,
                entity_type="workflow_step", entity_id=step_id,
                payload={
                    "step_index": idx - 1,
                    "role": outcome.get("role"),
                    "summary": (outcome.get("summary") or "")[:200],
                },
            )
            self._repo.update_run(run_id, company_id, {"current_step_index": idx, "state": state})

        final_status = RUN_COMPLETED if idx >= len(steps) else RUN_RUNNING
        if final_status == RUN_COMPLETED:
            _audit(
                company_id, "workflow_completed",
                f"Workflow '{template.get('name') or template.get('slug')}' completed",
                run_id=run_id, department_id=department_id,
                entity_type="workflow_run", entity_id=run_id,
            )
            try:
                from app.services.learning_service import LearningService
                LearningService().capture_workflow_completion(
                    company_id,
                    {**run, "state": state},
                    template,
                    state,
                )
            except Exception as e:
                log.warning(f"workflow learning capture failed: {e}")
        elif steps_run == 0 and idx < len(steps):
            _audit(
                company_id, "workflow_checkpoint",
                f"Checkpoint saved at step index {idx} (interrupted or waiting)",
                run_id=run_id, department_id=department_id,
                entity_type="workflow_run", entity_id=run_id,
                payload={"current_step_index": idx, "status": final_status},
            )
        updated = self._repo.update_run(run_id, company_id, {"status": final_status, "current_step_index": idx})
        # If the persist failed (e.g. transient network drop), don't return a null
        # status to the caller — fall back to the intended state. A re-`advance`
        # reconciles the DB from current_step_index.
        run = updated or {**run, "status": final_status, "current_step_index": idx, "state": state}
        return self._enrich_run(run, template)

    _CONTEXT_STEP_CAP = 700
    _CONTEXT_MAX_STEPS = 8

    def _guardrail_check(self, company_id: str, run: dict) -> dict:
        try:
            from app.services.guardrail_service import GuardrailService
            return GuardrailService().check_workflow_continue(company_id, run)
        except Exception as e:
            log.warning(f"guardrail check failed: {e}")
            return {"allowed": True, "reason": ""}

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
        if kind == STEP_DISCUSSION:
            return self._run_discussion_step(company_id, department_id, step, inputs, state)
        if kind == STEP_REVIEW:
            return self._run_review_step(company_id, department_id, step, inputs, state)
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
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                result = agent.run(task, context)
                last_err = None
                break
            except Exception as e:
                last_err = e
                from app.agents.ceo_agent import _is_rate_limit
                if attempt == 0 and _is_rate_limit(e):
                    log.warning(f"Workflow step {role} rate-limited — retrying once")
                    time.sleep(2)
                    continue
                raise
        if last_err:
            raise last_err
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

        workers = min(_PARALLEL_WORKERS, len(branches) or 1)
        futures = [_WORKFLOW_POOL.submit(run_branch, b) for b in branches]
        for fut in as_completed(futures):
            bid, text = fut.result()
            outputs[bid] = text

        combined = "\n\n---\n\n".join(f"[{k}]\n{v[:1200]}" for k, v in outputs.items())
        return {"role": "parallel", "output": combined, "summary": f"{len(outputs)} branches completed"}

    def _invoke_agent(
        self, company_id: str, department_id: str, role: str, task: str, context: str,
    ) -> tuple[dict, str]:
        """Resolve the department agent for `role` and run one task (with a single
        rate-limit retry). Returns (node, output_text)."""
        from app.agents.registry import agent_for

        node = self._agents.find_in_department(department_id, role)
        if not node:
            raise RuntimeError(f"No active agent for role '{role}' in department")
        agent = agent_for(company_id, node, depth=0)
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                result = agent.run(task, context)
                last_err = None
                break
            except Exception as e:
                last_err = e
                from app.agents.ceo_agent import _is_rate_limit
                if attempt == 0 and _is_rate_limit(e):
                    log.warning(f"Agent {role} rate-limited — retrying once")
                    time.sleep(2)
                    continue
                raise
        if last_err:
            raise last_err
        return node, (result.get("output") or "").strip()

    def _run_discussion_step(
        self, company_id: str, department_id: str, step: dict, inputs: dict, state: dict,
    ) -> dict:
        """Roundtable: each participant proposes an approach, then the lead synthesises
        ONE agreed approach the team will execute. Output feeds downstream steps."""
        question = render_template(step.get("question") or step.get("task") or "", inputs, state)
        participants = [r for r in (step.get("participants") or []) if r]
        lead = step.get("lead") or (participants[0] if participants else None)
        if len(participants) < 2 or not lead:
            raise RuntimeError("Discussion needs >=2 participants and a lead")
        base_context = self._prior_outputs_context(state)
        log.info(f"Workflow discussion: {len(participants)} agents on '{question[:60]}'")

        proposals: dict[str, str] = {}
        names: dict[str, str] = {}

        def propose(role: str) -> tuple[str, str, str]:
            prompt = (
                f"TEAM DISCUSSION — as the {role.replace('_', ' ')}, propose YOUR approach. "
                "Be specific and concise (3-6 bullets). This is a proposal the team will "
                f"debate, not the final plan.\n\nQuestion: {question}"
            )
            node, out = self._invoke_agent(company_id, department_id, role, prompt, base_context)
            return role, node.get("name") or role, out

        futures = [_WORKFLOW_POOL.submit(propose, r) for r in participants]
        for fut in as_completed(futures):
            role, name, out = fut.result()
            proposals[role] = out
            names[role] = name

        transcript = "\n\n".join(
            f"[{names.get(r, r)} — {r.replace('_', ' ')}]\n{proposals.get(r, '')[:1200]}"
            for r in participants
        )
        synth_task = (
            "You are leading this discussion. Below are your teammates' proposals. Weigh them, "
            "resolve disagreements, and produce ONE clear agreed approach the team will execute "
            "— combine the best ideas, drop the weak ones, state the decision plainly with brief "
            f"reasoning.\n\nQuestion: {question}\n\nProposals:\n{transcript}"
        )
        lead_node, decision = self._invoke_agent(
            company_id, department_id, lead, synth_task, base_context,
        )

        state.setdefault("discussions", {})[step.get("id")] = {
            "question": question,
            "proposals": {names.get(r, r): proposals.get(r, "") for r in participants},
            "lead": lead_node.get("name") or lead,
            "decision": decision,
        }
        output = (
            f"AGREED APPROACH (decided by {lead_node.get('name') or lead} after team "
            f"discussion):\n{decision}"
        )
        return {
            "role": lead,
            "agent_name": lead_node.get("name"),
            "output": output[:_OUTPUT_CAP],
            "summary": decision[:800],
        }

    def _run_review_step(
        self, company_id: str, department_id: str, step: dict, inputs: dict, state: dict,
    ) -> dict:
        """Critique loop: worker does the task, a reviewer critiques, worker revises —
        up to `rounds` times (stops early on 'APPROVED'). Output is the final work."""
        role = step.get("role")
        reviewer = step.get("reviewer")
        task = render_template(step.get("task") or "", inputs, state)
        rounds = max(1, min(2, int(step.get("rounds") or 1)))
        base_context = self._prior_outputs_context(state)
        log.info(f"Workflow review: {role} reviewed by {reviewer} ({rounds} round max)")

        worker_node, work = self._invoke_agent(company_id, department_id, role, task, base_context)
        critiques: list[str] = []

        for _ in range(rounds):
            critique_task = (
                f"Critique the work below as a {reviewer.replace('_', ' ')}. Be specific: list "
                "concrete problems and how to fix them. If it is already strong, reply exactly "
                f"'APPROVED'. Keep it short.\n\nOriginal task: {task}\n\nWork:\n{work[:2500]}"
            )
            _, critique = self._invoke_agent(
                company_id, department_id, reviewer, critique_task, base_context,
            )
            critiques.append(critique)
            if critique.strip().upper().startswith("APPROVED"):
                break
            revise_task = (
                "Revise your work to address this review feedback. Keep what works, fix what's "
                f"flagged.\n\nOriginal task: {task}\n\nYour previous work:\n{work[:2500]}\n\n"
                f"Reviewer feedback:\n{critique[:1500]}"
            )
            worker_node, work = self._invoke_agent(
                company_id, department_id, role, revise_task, base_context,
            )

        state.setdefault("reviews", {})[step.get("id")] = {
            "worker": worker_node.get("name") or role,
            "reviewer": reviewer,
            "rounds": len(critiques),
            "critiques": critiques,
        }
        return {
            "role": role,
            "agent_name": worker_node.get("name"),
            "output": work[:_OUTPUT_CAP],
            "summary": work[:800],
        }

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

    def _enrich_run(
        self,
        run: dict | None,
        template: dict,
        *,
        role_names: dict[str, str] | None = None,
    ) -> dict:
        if not run:
            return {}
        definition = template.get("definition") or {}
        steps = definition.get("steps") or []
        idx = int(run.get("current_step_index") or 0)
        state = run.get("state") or {}
        steps_state = state.get("steps") or {}
        current_step_id = steps[idx].get("id") if idx < len(steps) else None
        progress = {
            "total_steps": len(steps),
            "completed_steps": sum(
                1 for s in steps
                if steps_state.get(s.get("id"), {}).get("status") == STEP_DONE
            ),
            "current_step_index": idx,
            "current_step_id": current_step_id,
        }
        phases = build_phases_for_run(
            steps,
            steps_state=steps_state,
            current_step_index=idx,
            current_step_id=current_step_id,
            run_status=run.get("status") or "",
            pending_step_id=state.get("pending_step_id"),
            role_names=role_names or {},
            discussions=state.get("discussions"),
            reviews=state.get("reviews"),
        )
        progress["total_phases"] = len(phases)
        progress["completed_phases"] = sum(1 for p in phases if p.get("status") == "done")
        progress["current_phase_id"] = current_phase_id(phases)
        progress["current_phase_name"] = next(
            (p["name"] for p in phases if p.get("id") == progress["current_phase_id"]),
            None,
        )
        return {
            **run,
            "template_name": template.get("name"),
            "progress": progress,
            "phases": phases,
        }
