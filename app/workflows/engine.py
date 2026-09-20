"""Dynamic workflow executor - reads step definitions from DB at runtime."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

from app.workflows.renderer import render_template
from app.workflows.types import (
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_RUNNING,
    RUN_WAITING_APPROVAL,
    RUN_WAITING_TASK,
    STEP_AGENT,
    STEP_APPROVAL,
    STEP_DISCUSSION,
    STEP_DONE,
    STEP_FAILED,
    STEP_HUMAN_TASK,
    STEP_PARALLEL,
    STEP_REVIEW,
    STEP_RUNNING,
    STEP_SPLIT_TASK,
    STEP_WAITING,
)
from app.workflows.phases import build_phases_for_run, current_phase_id
from app.repositories.agent_repository import AgentRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.services.workflow.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)

_OUTPUT_CAP = 3500
_MAX_STEPS_PER_TICK = 24
_PARALLEL_WORKERS = 8

# Step kinds that pause the entire run until an external actor (human reviewer,
# or an assigned teammate) resolves them. split_task *may* pause (only if any
# share of the work resolves to a real human) - treated the same as human_task
# when it does; if every share resolves to an AI agent, it completes inline.
_PAUSING_KINDS = (STEP_APPROVAL, STEP_HUMAN_TASK, STEP_SPLIT_TASK)

# Reused pool - parallel branches + background run kicks avoid per-step pool spin-up.
_WORKFLOW_POOL = ThreadPoolExecutor(max_workers=_PARALLEL_WORKERS, thread_name_prefix="orgos-wf-")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _finish_timing(existing: dict) -> dict:
    """finished_at + duration_ms computed from the step's started_at stamp."""
    now = datetime.now(timezone.utc)
    out: dict = {"finished_at": now.isoformat()}
    started = (existing or {}).get("started_at")
    if started:
        try:
            s = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
            out["duration_ms"] = int(max(0.0, (now - s).total_seconds()) * 1000)
        except Exception:
            pass
    return out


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
        from app.services.company.audit_service import AuditService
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
    """Executes workflow templates dynamically - no hardcoded graphs."""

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
        chat_session_id: str | None = None,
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
        run = self._seed_chat_session(company_id, run, chat_session_id)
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
        chat_session_id: str | None = None,
    ) -> dict:
        """Create run and execute in a background thread - returns immediately."""
        run = self._repo.create_run(
            company_id=company_id,
            department_id=department_id,
            template=template,
            inputs=inputs,
            started_by=started_by,
        )
        if not run:
            raise RuntimeError("Could not create workflow run")
        run = self._seed_chat_session(company_id, run, chat_session_id)
        _audit(
            company_id, "workflow_run_started",
            f"Started workflow '{template.get('name') or template.get('slug')}'",
            run_id=run["id"], department_id=department_id,
            entity_type="workflow_run", entity_id=run["id"],
            payload={"slug": template.get("slug"), "inputs": inputs, "background": True},
        )
        _WORKFLOW_POOL.submit(self._run_safe, run, company_id, template)
        return self._enrich_run({**run, "status": RUN_RUNNING}, template)

    def _seed_chat_session(self, company_id: str, run: dict, chat_session_id: str | None) -> dict:
        """Store the originating chat session in the run's state up front, so when the run
        completes its deliverables can be posted back to the exact chat it was started from."""
        if not chat_session_id:
            return run
        state = dict(run.get("state") or {})
        ctx = dict(state.get("context") or {})
        ctx["chat_session_id"] = chat_session_id
        state["context"] = ctx
        try:
            updated = self._repo.update_run(run["id"], company_id, {"state": state})
            return updated or {**run, "state": state}
        except Exception as e:
            log.debug(f"seed chat session failed: {e}")
            return {**run, "state": state}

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
                "Approval rejected - workflow stopped",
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
                **_finish_timing(steps_state.get(step_id, {})),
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

        # With DAG execution current_step_index = number of completed steps.
        definition = template.get("definition") or {}
        _all_steps = definition.get("steps") or []
        idx = self._done_count(_all_steps, steps_state)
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
            "Approval accepted - continuing workflow" if approved else "Approval rejected - workflow stopped",
            run_id=run_id,
            department_id=run.get("department_id"),
            entity_type="workflow_run",
            entity_id=run_id,
            payload={"approval_id": approval_id, "feedback": feedback},
            actor_type="user",
        )
        _WORKFLOW_POOL.submit(self._run_safe, run, company_id, template)
        return self._enrich_run({**run, "status": RUN_RUNNING}, template)

    @staticmethod
    def _assignee_name(company_id: str, user_id: str | None) -> str:
        """A person's name for crediting their work, or "" when we can't name them."""
        if not user_id:
            return ""
        try:
            from app.repositories.department_authority_repository import (
                DepartmentAuthorityRepository,
            )
            # list_for_company joins the user record; the authority row alone has no name.
            for row in (DepartmentAuthorityRepository().list_for_company(company_id) or []):
                if row.get("user_id") != user_id:
                    continue
                name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
                return name or row.get("email") or ""
        except Exception:
            pass
        return ""

    def resume_after_human_task(
        self,
        run_id: str,
        company_id: str,
        *,
        task: dict,
    ) -> dict | None:
        """One real teammate's task completed. A step can have MORE THAN ONE
        person working it at once (a split_task shared across several real
        humans) - the run only resumes once every pending task for that step
        is done; until then we just record this person's output and wait."""
        run = self._repo.get_run(run_id, company_id)
        if not run:
            log.warning(f"resume_after_human_task: run {run_id} not found")
            return None

        state = run.get("state") or {}
        pending_ids = list(state.get("pending_task_ids") or [])
        status = run.get("status") or ""
        task_id = task.get("id")

        # Allow resume whenever the run is paused on this task (no time limit).
        at_gate = status == RUN_WAITING_TASK
        if task_id and pending_ids and task_id not in pending_ids:
            log.warning(
                f"resume_after_human_task: task {task_id} not in pending {pending_ids} "
                f"on run {run_id}"
            )
            return run
        elif not at_gate and not (pending_ids and task_id in pending_ids):
            log.warning(
                f"resume_after_human_task: run {run_id} not at task gate "
                f"(status={status})"
            )
            return run

        template = self._load_template_for_run(run)
        if not template:
            log.warning(f"resume_after_human_task: no template for run {run_id}")
            return run

        step_id = state.get("pending_step_id")
        steps_state = state.setdefault("steps", {})

        output = task.get("output")
        if isinstance(output, dict):
            # Name any attached files in the step's text output. A later step reads
            # this as its context, so a doc the person uploaded is invisible unless it
            # is mentioned - the work would look empty to everyone downstream.
            note = (output.get("note") or "").strip()
            files = [a.get("name") for a in (output.get("attachments") or [])
                     if isinstance(a, dict) and a.get("name")]
            if note or files:
                parts = [note] if note else []
                if files:
                    parts.append("Attached files: " + ", ".join(files))
                output_text = "\n\n".join(parts)
            else:
                output_text = json.dumps(output)
        else:
            output_text = str(output or "")
        output_text = output_text.strip() or (task.get("description") or "Completed")

        # Credit the person by name. The raw column holds a user id, so using it
        # directly stamped a UUID - or the word "None" - onto the front of the step's
        # output, which then travels into every later step and the final deliverable.
        who = self._assignee_name(company_id, task.get("assigned_to"))
        partials = state.setdefault("split_task_partial_outputs", {}).setdefault(step_id, {})
        partials[str(task_id)] = f"{who}: {output_text}" if who else output_text

        remaining = [t for t in pending_ids if t != task_id]
        if remaining:
            # Other teammates are still working this same step - persist this
            # person's output but don't resume the DAG yet.
            state["pending_task_ids"] = remaining
            run = self._repo.update_run(run_id, company_id, {"state": state}) or run
            _audit(
                company_id, "workflow_task_partial",
                f"One of several teammates finished step: {step_id} "
                f"({len(remaining)} still working)",
                run_id=run_id, department_id=run.get("department_id"),
                entity_type="task", entity_id=task_id,
                payload={"step_id": step_id, "task_id": task_id, "remaining": remaining},
                actor_type="user",
            )
            return self._enrich_run(run, template)

        # Everyone assigned to this step is done - combine any AI shares (run
        # inline before the pause) with every human's output into one result.
        ai_output = (state.get("split_task_ai_output") or {}).pop(step_id, None)
        human_output = "\n\n".join(partials.values())
        combined = "\n\n".join(x for x in (ai_output, human_output) if x) or "Completed"
        (state.get("split_task_partial_outputs") or {}).pop(step_id, None)

        if step_id:
            steps_state[step_id] = {
                **steps_state.get(step_id, {}),
                "status": STEP_DONE,
                "role": "human_task",
                "output": combined[:_OUTPUT_CAP],
                "summary": combined[:800],
            }
        state.pop("pending_task_ids", None)
        state.pop("pending_step_id", None)
        # Accumulate the time parked at this gate so it never counts toward runtime.
        _wait_started = state.pop("task_wait_started_at", None)
        if _wait_started:
            try:
                _ws = datetime.fromisoformat(str(_wait_started).replace("Z", "+00:00"))
                state["task_wait_seconds"] = float(state.get("task_wait_seconds") or 0) + max(
                    0.0, (datetime.now(timezone.utc) - _ws).total_seconds()
                )
            except Exception:
                pass

        # With DAG execution current_step_index = number of completed steps.
        definition = template.get("definition") or {}
        _all_steps = definition.get("steps") or []
        idx = self._done_count(_all_steps, steps_state)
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
            "workflow_task_resumed",
            "Human task(s) completed - continuing workflow",
            run_id=run_id,
            department_id=run.get("department_id"),
            entity_type="workflow_run",
            entity_id=run_id,
            payload={"task_id": task_id},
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

    # ── DAG helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _ready_steps(steps: list, steps_state: dict) -> list[tuple[int, dict, str]]:
        """Return (index, step, step_id) for every step whose deps are all DONE
        and that hasn't started yet. This is the DAG frontier."""
        ready = []
        for i, step in enumerate(steps):
            sid = step.get("id") or f"step_{i}"
            existing = steps_state.get(sid) or {}
            if existing.get("status") in (STEP_RUNNING, STEP_DONE, STEP_FAILED, STEP_WAITING):
                continue
            deps = step.get("depends_on") or []
            if all((steps_state.get(d) or {}).get("status") == STEP_DONE for d in deps):
                ready.append((i, step, sid))
        return ready

    @staticmethod
    def _done_count(steps: list, steps_state: dict) -> int:
        return sum(
            1 for s in steps
            if (steps_state.get(s.get("id") or "") or {}).get("status") == STEP_DONE
        )

    def _execute_until_pause(self, run: dict, company_id: str, template: dict) -> dict:
        """DAG executor - runs all dependency-free steps in parallel each tick.

        Steps with no `depends_on` (or whose deps are all done) are the 'frontier'.
        Each tick we launch the entire frontier concurrently; when all complete we
        recompute the frontier and repeat. Approval gates pause everything.
        """
        definition = template.get("definition") or {}
        steps = definition.get("steps") or []
        run_id = run["id"]
        department_id = run["department_id"]
        inputs = run.get("inputs") or {}
        state = dict(run.get("state") or {"steps": {}, "context": {}})
        state.setdefault("steps", {})
        # So every step's job file can name the workflow it belongs to - see _run_job_file.
        state.setdefault("context", {}).setdefault(
            "workflow_name", template.get("name") or template.get("slug") or "")
        steps_state = state["steps"]

        run = self._repo.update_run(run_id, company_id, {"status": RUN_RUNNING}) or run
        ticks = 0

        guard = self._guardrail_check(company_id, run)
        if not guard.get("allowed"):
            return self._repo.update_run(run_id, company_id, {
                "status": RUN_CANCELLED, "error": guard.get("reason"), "state": state,
            })

        while ticks < _MAX_STEPS_PER_TICK:
            guard = self._guardrail_check(company_id, {**run, "state": state})
            if not guard.get("allowed"):
                done = self._done_count(steps, steps_state)
                return self._repo.update_run(run_id, company_id, {
                    "status": RUN_CANCELLED, "error": guard.get("reason"),
                    "current_step_index": done, "state": state,
                })

            frontier = self._ready_steps(steps, steps_state)
            if not frontier:
                break  # all done or stuck (unresolvable deps / failed step)

            # Approval/human-task gates pause EVERYTHING - run the gate first, then stop.
            pausing_steps = [(i, s, sid) for i, s, sid in frontier
                             if (s.get("kind") or STEP_AGENT) in _PAUSING_KINDS]
            if pausing_steps:
                i, step, step_id = pausing_steps[0]
                kind = step.get("kind") or STEP_AGENT
                steps_state[step_id] = {
                    "status": STEP_RUNNING, "kind": kind, "started_at": _now_iso(),
                }
                self._repo.update_run(run_id, company_id, {"state": state})
                outcome = self._run_step(
                    company_id, department_id, run_id, step, inputs, state, template
                )
                if outcome.get("wait"):
                    steps_state[step_id]["status"] = STEP_WAITING
                    state["pending_step_id"] = step_id
                    if kind in (STEP_HUMAN_TASK, STEP_SPLIT_TASK):
                        task_ids = outcome.get("task_ids") or (
                            [outcome["task_id"]] if outcome.get("task_id") else []
                        )
                        state["pending_task_ids"] = task_ids
                        state["task_wait_started_at"] = datetime.now(timezone.utc).isoformat()
                        _audit(
                            company_id, "workflow_paused_task",
                            f"Paused for {len(task_ids)} teammate(s) at step: {step_id}",
                            run_id=run_id, department_id=department_id,
                            entity_type="task", entity_id=task_ids[0] if task_ids else None,
                            payload={"step_id": step_id, "task_ids": task_ids},
                        )
                        done = self._done_count(steps, steps_state)
                        return self._repo.update_run(run_id, company_id, {
                            "status": RUN_WAITING_TASK,
                            "current_step_index": done, "state": state,
                        })
                    state["pending_approval_id"] = outcome.get("approval_id")
                    state["approval_wait_started_at"] = datetime.now(timezone.utc).isoformat()
                    _audit(
                        company_id, "workflow_paused_approval",
                        f"Paused for approval at step: {step_id}",
                        run_id=run_id, department_id=department_id,
                        entity_type="approval", entity_id=outcome.get("approval_id"),
                        payload={"step_id": step_id, "approval_id": outcome.get("approval_id")},
                    )
                    done = self._done_count(steps, steps_state)
                    return self._repo.update_run(run_id, company_id, {
                        "status": RUN_WAITING_APPROVAL,
                        "current_step_index": done, "state": state,
                    })
                # A split_task whose shares all resolved to AI agents doesn't
                # pause - finalize it like a normal completed step, persist, and
                # re-loop so downstream steps it unlocked get picked up (rather
                # than falling through and possibly breaking on an empty frontier).
                steps_state[step_id] = {
                    **steps_state.get(step_id, {}),
                    "status": STEP_DONE,
                    "role": outcome.get("role"),
                    "agent": outcome.get("agent_name"),
                    "output": (outcome.get("output") or "")[:_OUTPUT_CAP],
                    "summary": (outcome.get("summary") or "")[:800],
                    **_finish_timing(steps_state.get(step_id, {})),
                }
                _audit(
                    company_id, "workflow_step_completed",
                    f"Step completed: {step_id} (split_task, all AI)",
                    run_id=run_id, department_id=department_id,
                    entity_type="workflow_step", entity_id=step_id,
                    payload={"kind": STEP_SPLIT_TASK},
                )
                done = self._done_count(steps, steps_state)
                state["last_checkpoint_at"] = datetime.now(timezone.utc).isoformat()
                self._repo.update_run(run_id, company_id, {
                    "current_step_index": done, "state": state,
                })
                ticks += 1
                continue

            # Non-pausing frontier - run ALL in parallel via the shared pool.
            runnable = [(i, s, sid) for i, s, sid in frontier
                        if (s.get("kind") or STEP_AGENT) not in _PAUSING_KINDS]
            if not runnable:
                break

            for i, step, step_id in runnable:
                steps_state[step_id] = {
                    **steps_state.get(step_id, {}),
                    "status": STEP_RUNNING, "kind": step.get("kind"),
                    "started_at": steps_state.get(step_id, {}).get("started_at") or _now_iso(),
                }
            state["last_checkpoint_at"] = datetime.now(timezone.utc).isoformat()
            self._repo.update_run(run_id, company_id, {"state": state})

            for _, step, step_id in runnable:
                _audit(
                    company_id, "workflow_step_started",
                    f"Step started: {step_id} ({step.get('kind') or STEP_AGENT})",
                    run_id=run_id, department_id=department_id,
                    entity_type="workflow_step", entity_id=step_id,
                    payload={"kind": step.get("kind"), "role": step.get("role")},
                )

            if len(runnable) == 1:
                results = [self._run_one_dag_step(
                    company_id, department_id, run_id, runnable[0][1],
                    runnable[0][2], inputs, state, template,
                )]
            else:
                futures = {
                    _WORKFLOW_POOL.submit(
                        self._run_one_dag_step,
                        company_id, department_id, run_id,
                        step, step_id, inputs, state, template,
                    ): (i, step, step_id)
                    for i, step, step_id in runnable
                }
                results = []
                for fut in as_completed(futures):
                    results.append(fut.result())

            failed = False
            for step_id, outcome_or_exc in results:
                if isinstance(outcome_or_exc, Exception):
                    e = outcome_or_exc
                    log.error(f"Workflow step failed [{step_id}]: {e}")
                    steps_state[step_id] = {
                        **steps_state.get(step_id, {}),
                        "status": STEP_FAILED, "output": str(e)[:500],
                        **_finish_timing(steps_state.get(step_id, {})),
                    }
                    state["failure_count"] = int(state.get("failure_count") or 0) + 1
                    _audit(
                        company_id, "workflow_step_failed",
                        f"Step failed: {step_id} - {str(e)[:120]}",
                        run_id=run_id, department_id=department_id,
                        entity_type="workflow_step", entity_id=step_id,
                        payload={"error": str(e)[:300]},
                    )
                    failed = True
                else:
                    outcome = outcome_or_exc
                    steps_state[step_id] = {
                        **steps_state.get(step_id, {}),
                        "status": STEP_DONE,
                        "role": outcome.get("role"),
                        "agent": outcome.get("agent_name"),
                        "output": (outcome.get("output") or "")[:_OUTPUT_CAP],
                        "summary": (outcome.get("summary") or "")[:800],
                        **_finish_timing(steps_state.get(step_id, {})),
                    }
                    _audit(
                        company_id, "workflow_step_completed",
                        f"Step completed: {step_id}"
                        + (f" ({outcome.get('agent_name') or outcome.get('role')})"
                           if outcome.get("role") else ""),
                        run_id=run_id, department_id=department_id,
                        entity_type="workflow_step", entity_id=step_id,
                        payload={"role": outcome.get("role"),
                                 "summary": (outcome.get("summary") or "")[:200]},
                    )

            done = self._done_count(steps, steps_state)
            state["last_checkpoint_at"] = datetime.now(timezone.utc).isoformat()
            self._repo.update_run(run_id, company_id, {
                "current_step_index": done, "state": state,
            })

            if failed:
                guard_after = self._guardrail_check(company_id, {**run, "state": state})
                if not guard_after.get("allowed"):
                    return self._repo.update_run(run_id, company_id, {
                        "status": RUN_CANCELLED, "error": guard_after.get("reason"),
                        "current_step_index": done, "state": state,
                    })
                return self._repo.update_run(run_id, company_id, {
                    "status": RUN_FAILED, "error": "A step failed",
                    "current_step_index": done, "state": state,
                })

            ticks += len(runnable)

        done = self._done_count(steps, steps_state)
        all_done = done == len(steps)
        final_status = RUN_COMPLETED if all_done else RUN_RUNNING

        if final_status == RUN_COMPLETED:
            _audit(
                company_id, "workflow_completed",
                f"Workflow '{template.get('name') or template.get('slug')}' completed",
                run_id=run_id, department_id=department_id,
                entity_type="workflow_run", entity_id=run_id,
            )
            try:
                from app.services.memory.learning_service import LearningService
                LearningService().capture_workflow_completion(
                    company_id, {**run, "state": state}, template, state,
                )
            except Exception as e:
                log.warning(f"workflow learning capture failed: {e}")
            # Requirement-driven cross-department handoff (e.g. finished campaign
            # → sales builds pipeline, or the reverse - any installed department).
            # Runs on the pool AFTER this result returns, so completion stays fast;
            # when no other department needs to act, nothing happens.
            try:
                from app.workflows.handoff_router import WorkflowHandoffRouter
                _WORKFLOW_POOL.submit(
                    WorkflowHandoffRouter().maybe_handoff,
                    company_id, {**run, "state": state}, template, state,
                )
            except Exception as e:
                log.warning(f"handoff router submit failed: {e}")
            # Surface the actual deliverables into the chat the workflow was started from -
            # the whole point of running it is the work it produced, and "Complete" with
            # nothing to show reads as if nothing happened.
            try:
                self._surface_deliverables(company_id, state, template)
            except Exception as e:
                log.warning(f"deliverable surfacing failed: {e}")

        updated = self._repo.update_run(run_id, company_id, {
            "status": final_status, "current_step_index": done, "state": state,
        })
        run = updated or {**run, "status": final_status, "current_step_index": done, "state": state}
        return self._enrich_run(run, template)

    def _surface_deliverables(self, company_id: str, state: dict, template: dict) -> None:
        """Post the workflow's real deliverables into the chat it was started from, and
        register them in Documents - so a finished run shows the work, not just 'Complete'."""
        ctx = state.get("context") or {}
        session_id = ctx.get("chat_session_id")
        steps_state = state.get("steps") or {}
        items = list(steps_state.values()) if isinstance(steps_state, dict) else list(steps_state)

        blocks: list[str] = []
        for s in items:
            if not isinstance(s, dict):
                continue
            out = (s.get("output") or "").strip()
            # Skip the approval marker, empties, and pure connect/no-op stubs.
            if not out or out.strip().lower() in ("approved", "rejected", "done"):
                continue
            who = s.get("agent") or ""
            role = (s.get("role") or s.get("kind") or "").replace("_", " ").strip()
            label = f"*{role.title()}*" + (f" · {who}" if who else "")
            body = out if len(out) <= 2600 else out[:2600].rstrip() + "\n… _(full version saved to Documents)_"
            blocks.append(f"{label}\n{body}")

        if not blocks:
            return
        name = template.get("name") or template.get("slug") or "Workflow"
        message = (f":white_check_mark: *{name} - here's what the team delivered:*\n\n"
                   + "\n\n---\n\n".join(blocks))

        # 1. Save the deliverables to memory so they're searchable/recallable later, not
        # lost in the chat scroll.
        try:
            from app.repositories.memory_repository import MemoryRepository
            MemoryRepository().save(company_id, "workflow_deliverable",
                                    title=f"{name} deliverables",
                                    content=message[:8000], source="workflow")
        except Exception as e:
            log.debug(f"deliverable memory save skipped: {e}")

        # 2. Post into the originating chat so the founder actually sees the work.
        if session_id:
            try:
                from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository
                sessions = ChatSessionRepository()
                if sessions.belongs_to_company(session_id, company_id):
                    ChatMessageRepository().add(session_id, "assistant", message,
                                                metadata={"workflow_deliverables": True})
                    sessions.touch(session_id)
            except Exception as e:
                log.warning(f"deliverable chat post failed: {e}")

        # 3. Slack + the founder's channel, so it lands even outside the app.
        try:
            from app.services.social.slack_service import notify
            notify(company_id, message)
        except Exception as e:
            log.debug(f"deliverable slack notify skipped: {e}")

    def _run_one_dag_step(
        self,
        company_id: str,
        department_id: str,
        run_id: str,
        step: dict,
        step_id: str,
        inputs: dict,
        state: dict,
        template: dict,
    ) -> tuple[str, object]:
        """Run a single step; return (step_id, outcome_dict | Exception).

        Wrapped in the shared retry policy (app.core.retry) - the whole step
        (agent / parallel / discussion / review) is retried up to 2 times on
        any failure before being reported as failed. This is the single,
        common retry point for step execution; individual agent calls
        (_run_agent_step, _invoke_agent) no longer retry on their own.
        """
        from app.core.retry import run_with_retries

        def _attempt():
            return self._run_step(
                company_id, department_id, run_id, step, inputs, state, template,
            )

        try:
            outcome = run_with_retries(_attempt, label=f"workflow step '{step_id}'")
            return step_id, outcome
        except Exception as e:
            return step_id, e

    _CONTEXT_STEP_CAP = 700
    _CONTEXT_MAX_STEPS = 8

    def _guardrail_check(self, company_id: str, run: dict) -> dict:
        try:
            from app.services.company.guardrail_service import GuardrailService
            return GuardrailService().check_workflow_continue(company_id, run)
        except Exception as e:
            log.warning(f"guardrail check failed: {e}")
            return {"allowed": True, "reason": ""}

    _REVIEW_ITEM_CAP = 3000
    _REVIEW_MAX_ITEMS = 6

    def _pending_review_items(self, steps: list, steps_state: dict) -> list[dict]:
        """The actual work produced so far - surfaced at an approval gate so the
        founder reviews the deliverable (the post, the report) BEFORE approving,
        instead of okaying a title blind. Ordered by the template's step order;
        approval markers and empty/no-op stubs are skipped."""
        items: list[dict] = []
        for s in steps:
            sid = s.get("id")
            ss = steps_state.get(sid) or {}
            if ss.get("status") != STEP_DONE:
                continue
            if (s.get("kind") or ss.get("kind")) == "approval":
                continue
            out = (ss.get("output") or "").strip()
            if not out or out.lower() in ("approved", "rejected", "done"):
                continue
            body = out if len(out) <= self._REVIEW_ITEM_CAP else (
                out[: self._REVIEW_ITEM_CAP].rstrip() + "\n\n… _(truncated - full version in Documents)_"
            )
            items.append({
                "step_id": sid,
                "role": ss.get("role") or s.get("role"),
                "agent": ss.get("agent"),
                "title": s.get("title") or s.get("task"),
                "output": body,
            })
        return items[-self._REVIEW_MAX_ITEMS:]

    # ── The run's job file (agents/job_file.py) ───────────────────────────────
    #
    # ONE FILE FOR THE WHOLE RUN, not one per step. Steps run minutes or days apart, in
    # different processes, and a step that opened its own file would know only the
    # sentence rendered into its own task - which is how a condition the founder gave at
    # intake stops travelling after the first step. It lives in the run's state, which is
    # already persisted between steps, and is rebuilt for each one.

    def _run_job_file(self, inputs: dict, state: dict, template: dict | None = None):
        from app.agents.job_file import JobFile

        ctx = state.setdefault("context", {})
        given = "\n".join(
            f"{k}: {v}" for k, v in (inputs or {}).items()
            if v not in (None, "", []) and not str(k).startswith("_")
        )
        # The name is stored on the run rather than passed down: most steps never see the
        # template, and "Workflow started: this workflow" tells the agent nothing about
        # what it is part of.
        name = ((template or {}).get("name") or (template or {}).get("slug")
                or ctx.get("workflow_name") or "this workflow")
        request = f"Workflow started: {name}\n{given}".strip()
        return JobFile.open(
            request,
            requested_by="the founder, in what they filled in to start this workflow",
            prior=ctx.get("job_file"),
        )

    @staticmethod
    def _keep_job_file(state: dict, job) -> None:
        if job is None:
            return
        try:
            state.setdefault("context", {})["job_file"] = job.to_persist()
        except Exception as e:
            log.warning(f"workflow job file save failed: {e}")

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
            parts.append(f"[{sid} - {label}]\n{text[:self._CONTEXT_STEP_CAP]}")
        if not parts:
            return ""
        parts = parts[-self._CONTEXT_MAX_STEPS:]
        return (
            "WORK ALREADY COMPLETED IN THIS WORKFLOW (use it directly - do NOT "
            "re-research, re-delegate, or fetch files to retrieve it):\n\n"
            + "\n\n".join(parts)
        )

    def _deps_met(self, step: dict, state: dict) -> bool:
        deps = step.get("depends_on") or []
        if not deps:
            return True
        steps_state = state.get("steps") or {}
        return all((steps_state.get(d) or {}).get("status") == STEP_DONE for d in deps)

    def _resolve_step_department(
        self, company_id: str, department_id: str, step: dict,
    ) -> str:
        """Cross-department steps: a step may name another installed department
        (e.g. a Marketing workflow hands off to Sales once its part is done - no
        CEO round-trip needed). Resolves the name to that department's id;
        falls back to the run's own department if not found."""
        target = (step.get("department") or "").strip()
        if not target:
            return department_id
        try:
            from app.repositories.department_repository import DepartmentRepository
            for d in DepartmentRepository().get_by_company(company_id) or []:
                if (d.get("name") or "").strip().lower() == target.lower():
                    return d["id"]
            log.warning(
                f"Step department '{target}' not installed for company - "
                "running in the workflow's own department instead"
            )
        except Exception as e:
            log.warning(f"department override resolution failed: {e}")
        return department_id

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
        department_id = self._resolve_step_department(company_id, department_id, step)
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
        if kind == STEP_HUMAN_TASK:
            return self._run_human_task_step(company_id, department_id, run_id, step, inputs, state)
        if kind == STEP_SPLIT_TASK:
            return self._run_split_task_step(company_id, department_id, run_id, step, inputs, state)
        raise ValueError(f"Unknown step kind: {kind}")

    def _run_agent_step(
        self, company_id: str, department_id: str, step: dict, inputs: dict, state: dict,
        job=None,
    ) -> dict:
        """`job` is passed in when several branches of one step run at the same time: they
        share the single file (it is thread-safe) instead of each rebuilding one from the
        stored copy and then overwriting the others' entries on the way out."""
        from app.agents.registry import agent_for

        role = (step.get("role") or "").strip().lower()
        task = render_template(step.get("task") or "", inputs, state)
        node = self._agents.find_in_department(department_id, role)
        if not node:
            raise RuntimeError(f"No active agent for role '{role}' in department")

        context = self._prior_outputs_context(state)
        log.info(f"Workflow agent step: {role} - {task[:80]}")
        agent = agent_for(company_id, node, depth=0)
        shared_job = job is not None
        job = job or self._run_job_file(inputs, state)
        agent._job = job
        job.assign("This workflow", f"{node.get('name') or role} ({role})", task)
        # Single attempt - retries are handled once, uniformly, by the caller
        # (_run_one_dag_step wraps the whole step in the shared retry policy).
        result = agent.run(task, context)
        output = (result.get("output") or "").strip()
        job.deliver(f"{node.get('name') or role} ({role})", output)
        if not shared_job:
            self._keep_job_file(state, job)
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
        # Branches run together, so they share one file - each of them can then see what
        # the others were asked for, which is the whole reason it is recorded up front.
        job = self._run_job_file(inputs, state)
        for branch in branches:
            role = (branch.get("role") or "").strip()
            # Resolved to the same label _run_agent_step uses, or the pre-record and the
            # branch's own record are two entries for one piece of work.
            node = self._agents.find_in_department(department_id, role) if role else None
            job.assign("This workflow",
                       f"{(node or {}).get('name') or role or 'specialist'} ({role})",
                       branch.get("task") or "")

        def run_branch(branch: dict) -> tuple[str, str]:
            bid = branch.get("id") or branch["role"]
            branch_started = {"started_at": _now_iso()}
            state.setdefault("steps", {})[bid] = {
                "status": STEP_RUNNING, "role": branch["role"], **branch_started,
            }
            sub = {**step, "kind": STEP_AGENT, "role": branch["role"], "task": branch["task"],
                   "id": bid}
            out = self._run_agent_step(company_id, department_id, sub, inputs, state, job)
            state.setdefault("steps", {})[bid] = {
                "status": STEP_DONE,
                "role": branch["role"],
                "output": out["output"][:_OUTPUT_CAP],
                **branch_started,
                **_finish_timing(branch_started),
            }
            return bid, out["output"]

        workers = min(_PARALLEL_WORKERS, len(branches) or 1)
        futures = [_WORKFLOW_POOL.submit(run_branch, b) for b in branches]
        for fut in as_completed(futures):
            bid, text = fut.result()
            outputs[bid] = text

        self._keep_job_file(state, job)
        combined = "\n\n---\n\n".join(f"[{k}]\n{v[:1200]}" for k, v in outputs.items())
        return {"role": "parallel", "output": combined, "summary": f"{len(outputs)} branches completed"}

    def _invoke_agent(
        self, company_id: str, department_id: str, role: str, task: str, context: str,
        *,
        director_reply_fn=None,
        job=None,
    ) -> tuple[dict, str]:
        """Resolve the department agent for `role` and run one task. Returns
        (node, output_text). Single attempt - retries are handled once,
        uniformly, by the caller's step-level wrapper (_run_one_dag_step).

        director_reply_fn: optional callable(question) -> answer, enables the agent
        to call `clarify` before executing. Pass when a lead/director is available
        (e.g. in discussion steps each participant can clarify to the lead).
        """
        from app.agents.registry import agent_for

        node = self._agents.find_in_department(department_id, role)
        if not node:
            raise RuntimeError(f"No active agent for role '{role}' in department")
        depth = 1 if director_reply_fn else 0
        agent = agent_for(company_id, node, depth=depth)
        if director_reply_fn:
            agent._director_reply_fn = director_reply_fn
        if job is not None:
            agent._job = job
            job.assign("This workflow", f"{node.get('name') or role} ({role})", task)
        result = agent.run(task, context)
        output = (result.get("output") or "").strip()
        if job is not None:
            job.deliver(f"{node.get('name') or role} ({role})", output)
        return node, output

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
        job = self._run_job_file(inputs, state)
        log.info(f"Workflow discussion: {len(participants)} agents on '{question[:60]}'")

        proposals: dict[str, str] = {}
        names: dict[str, str] = {}

        # Build a reply fn so non-lead participants can call clarify() before proposing.
        # The lead answers using its own persona + the discussion question as context.
        lead_node_for_reply = self._agents.find_in_department(department_id, lead) or {}
        from app.agents.base import llm, GROQ_TEMPERATURE_CHAT
        lead_persona = (lead_node_for_reply.get("system_prompt") or "").strip()
        lead_name = lead_node_for_reply.get("name") or lead

        def _lead_reply(question: str) -> str:
            msgs = [
                {
                    "role": "system",
                    "content": (
                        f"{lead_persona}\n\n" if lead_persona else ""
                    ) + (
                        f"You are {lead_name}, leading a team discussion on: {question[:300]}. "
                        "A team member has a quick clarifying question. Answer directly and briefly."
                    ),
                },
                {"role": "user", "content": question},
            ]
            try:
                resp = llm(msgs, None, GROQ_TEMPERATURE_CHAT, max_tokens=150)
                return (resp.choices[0].message.content or "").strip() or "Use your professional judgement."
            except Exception:
                return "Use your professional judgement."

        def propose(role: str) -> tuple[str, str, str]:
            prompt = (
                f"TEAM DISCUSSION - as the {role.replace('_', ' ')}, propose YOUR approach. "
                "Be specific and concise (3-6 bullets). This is a proposal the team will "
                f"debate, not the final plan.\n\nQuestion: {question}"
            )
            # Non-lead participants get the clarify tool; the lead itself doesn't need to ask itself
            reply_fn = _lead_reply if role != lead else None
            node, out = self._invoke_agent(
                company_id, department_id, role, prompt, base_context,
                director_reply_fn=reply_fn, job=job,
            )
            return role, node.get("name") or role, out

        futures = [_WORKFLOW_POOL.submit(propose, r) for r in participants]
        for fut in as_completed(futures):
            role, name, out = fut.result()
            proposals[role] = out
            names[role] = name

        transcript = "\n\n".join(
            f"[{names.get(r, r)} - {r.replace('_', ' ')}]\n{proposals.get(r, '')[:1200]}"
            for r in participants
        )
        synth_task = (
            "You are leading this discussion. Below are your teammates' proposals. Weigh them, "
            "resolve disagreements, and produce ONE clear agreed approach the team will execute "
            "- combine the best ideas, drop the weak ones, state the decision plainly with brief "
            f"reasoning.\n\nQuestion: {question}\n\nProposals:\n{transcript}"
        )
        lead_node, decision = self._invoke_agent(
            company_id, department_id, lead, synth_task, base_context, job=job,
        )
        # The agreed approach is the decision the rest of the run has to build on, so it
        # goes in as one rather than being left inside a step output nobody reads again.
        job.note(f"{lead_node.get('name') or lead} (lead)", "decision", decision)
        self._keep_job_file(state, job)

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
        """Validation-gated critique loop.

        1. Worker produces output.
        2. Validation rules run (pure Python, no LLM).
           • All pass  → ship directly, reviewer skipped entirely.
           • Any fail  → reviewer gets the specific failure list + work.
        3. If no validation_rules defined → reviewer always runs (old behaviour).
        """
        from app.workflows.validation import validate_output

        role = step.get("role")
        reviewer = step.get("reviewer")
        task = render_template(step.get("task") or "", inputs, state)
        rounds = max(1, min(2, int(step.get("rounds") or 1)))
        validation_rules: list[dict] = step.get("validation_rules") or []
        base_context = self._prior_outputs_context(state)
        step_id = step.get("id") or role
        # The reviewer needs it most: a critique is judged against what was actually asked
        # for, and a reviewer reading only the rendered step task is reviewing a paraphrase.
        job = self._run_job_file(inputs, state)

        log.info(
            f"Workflow review: {role} → {reviewer} "
            f"({rounds} round max, {len(validation_rules)} validation rules)"
        )

        worker_node, work = self._invoke_agent(
            company_id, department_id, role, task, base_context, job=job,
        )

        # ── Validation gate (free, no LLM) ───────────────────────────────────
        if validation_rules:
            val = validate_output(work, validation_rules)
            if val.passed:
                log.info(
                    f"Workflow review: {role} passed all {len(val.results)} checks"
                    " - reviewer skipped"
                )
                state.setdefault("reviews", {})[step_id] = {
                    "worker": worker_node.get("name") or role,
                    "reviewer": None,
                    "rounds": 0,
                    "validation": "passed",
                    "checks": val.as_record(),
                }
                return {
                    "role": role,
                    "agent_name": worker_node.get("name"),
                    "output": work[:_OUTPUT_CAP],
                    "summary": work[:800],
                }

            # Validation failed - give reviewer the exact failure list
            log.info(
                f"Workflow review: {len(val.failures)} check(s) failed"
                f" ({', '.join(f.check for f in val.failures)}) - routing to {reviewer}"
            )
            failure_block = (
                "Automated quality checks found these issues:\n"
                + val.reviewer_context()
                + "\n\nFix the failing checks and improve overall quality."
            )
        else:
            val = None
            failure_block = ""

        # ── Reviewer loop (only runs when validation failed or no rules) ──────
        critiques: list[str] = []

        for _ in range(rounds):
            critique_task = (
                (failure_block + "\n\n" if failure_block else "")
                + f"Critique the work below as a {(reviewer or '').replace('_', ' ')}. "
                "Be specific: list concrete problems and how to fix them. "
                "If it is already strong, reply exactly 'APPROVED'. Keep it short.\n\n"
                f"Original task: {task}\n\nWork:\n{work[:2500]}"
            )
            _, critique = self._invoke_agent(
                company_id, department_id, reviewer, critique_task, base_context, job=job,
            )
            critiques.append(critique)
            if critique.strip().upper().startswith("APPROVED"):
                break
            revise_task = (
                "Revise your work to address this review feedback. "
                "Keep what works, fix what's flagged.\n\n"
                f"Original task: {task}\n\n"
                f"Your previous work:\n{work[:2500]}\n\n"
                f"Reviewer feedback:\n{critique[:1500]}"
            )
            worker_node, work = self._invoke_agent(
                company_id, department_id, role, revise_task, base_context, job=job,
            )
            failure_block = ""  # subsequent rounds: reviewer has full context
        self._keep_job_file(state, job)

        state.setdefault("reviews", {})[step_id] = {
            "worker": worker_node.get("name") or role,
            "reviewer": reviewer,
            "rounds": len(critiques),
            "critiques": critiques,
            "validation": "failed" if val and not val.passed else "skipped",
            "checks": val.as_record() if val else [],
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

    def _run_human_task_step(
        self,
        company_id: str,
        department_id: str,
        run_id: str,
        step: dict,
        inputs: dict,
        state: dict,
    ) -> dict:
        """Hand this step to a real teammate - no AI agent call. A dynamic
        planner reads the department's ACTUAL people plus the task/context and
        picks the best-suited person (and a realistic time estimate). If it
        can't decide, `assigned_to` is left unset and the director/CEO assigns
        at run time via PATCH /tasks/{id}."""
        task_text = render_template(step.get("task") or "Manual step required", inputs, state)
        context = self._prior_outputs_context(state)

        plan = self._work_planner().plan(
            company_id, department_id, task_text, context, allow_ai=False,
        )
        chosen = plan.humans[0] if plan.humans else None

        from app.services.workflow.task_service import TaskService
        task_data = {
            "title": task_text[:200],
            "description": task_text,
            "department_id": department_id,
            "status": "pending",
            "source": "workflow_human_task",
            "workflow_run_id": run_id,
            "workflow_step_id": step.get("id"),
        }
        if chosen:
            task_data["assigned_to"] = chosen.user_id
        if plan.estimated_minutes:
            task_data["estimated_minutes"] = plan.estimated_minutes
        task = TaskService().create_task(company_id, task_data)
        if not task:
            raise RuntimeError("Could not create task for workflow human_task step")
        return {"wait": True, "task_ids": [task["id"]]}

    @staticmethod
    def _work_planner():
        from app.workflows.work_distribution import WorkDistributionPlanner
        return WorkDistributionPlanner()

    def _run_split_task_step(
        self,
        company_id: str,
        department_id: str,
        run_id: str,
        step: dict,
        inputs: dict,
        state: dict,
    ) -> dict:
        """Divide bulk work across AI agents and real teammates. A dynamic
        planner reads the department's ACTUAL AI agents + real people plus the
        task/context and decides who does how much. AI shares run immediately
        in-line; every distinct real person gets their own task, all created up
        front, and the run waits until every one of them is done."""
        task_text = render_template(step.get("task") or "Split task", inputs, state)
        context = self._prior_outputs_context(state)

        plan = self._work_planner().plan(
            company_id, department_id, task_text, context, allow_ai=True,
        )

        from app.agents.registry import agent_for
        ai_outputs: list[str] = []
        job = self._run_job_file(inputs, state)
        for alloc in plan.ai:
            agent = agent_for(company_id, alloc.node, depth=0)
            agent._job = job
            sub_task = f"Do {alloc.count} of the following: {task_text}"
            job.assign("This workflow", alloc.name, sub_task)
            result = agent.run(sub_task, context)
            out_text = (result.get("output") or "").strip()
            job.deliver(alloc.name, out_text)
            ai_outputs.append(f"{alloc.name} ({alloc.count}): {out_text}")
        self._keep_job_file(state, job)
        combined_ai_output = "\n\n".join(ai_outputs)

        # Merge by user_id so the same person named twice gets one task.
        human_allocs: dict[str, tuple[str, int]] = {}
        for alloc in plan.humans:
            prev_name, prev_count = human_allocs.get(alloc.user_id, (alloc.name, 0))
            human_allocs[alloc.user_id] = (prev_name, prev_count + alloc.count)

        if not human_allocs:
            output = combined_ai_output or "No workers resolved from the split."
            return {
                "role": "split_task", "agent_name": None,
                "output": output[:_OUTPUT_CAP], "summary": output[:800],
            }

        from app.services.workflow.task_service import TaskService
        task_ids: list[str] = []
        for user_id, (name, count) in human_allocs.items():
            human_task_text = f"Do {count} of the following: {task_text}"
            task = TaskService().create_task(company_id, {
                "title": human_task_text[:200],
                "description": human_task_text,
                "department_id": department_id,
                "status": "pending",
                "source": "workflow_human_task",
                "workflow_run_id": run_id,
                "workflow_step_id": step.get("id"),
                "assigned_to": user_id,
            })
            if not task:
                raise RuntimeError(f"Could not create task for split_task step (worker {name})")
            task_ids.append(task["id"])

        state.setdefault("split_task_ai_output", {})[step.get("id")] = combined_ai_output
        return {"wait": True, "task_ids": task_ids}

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
            inputs=run.get("inputs") or {},
        )
        progress["total_phases"] = len(phases)
        progress["completed_phases"] = sum(1 for p in phases if p.get("status") == "done")
        progress["current_phase_id"] = current_phase_id(phases)
        progress["current_phase_name"] = next(
            (p["name"] for p in phases if p.get("id") == progress["current_phase_id"]),
            None,
        )
        enriched = {
            **run,
            "template_name": template.get("name"),
            "progress": progress,
            "phases": phases,
            "pending_approval_id": state.get("pending_approval_id"),
        }
        # When paused on a human approval, hand back the work produced so far so the
        # review UI can show the founder WHAT they're approving (the post, the report)
        # - not just the gate's title.
        if state.get("pending_approval_id"):
            review = self._pending_review_items(steps, steps_state)
            if review:
                enriched["pending_review"] = review
        return enriched
