"""Dynamic post-workflow handoff - requirement-driven, not hardcoded.

When a workflow run completes, ONE small LLM call reasons over the user's goal,
the finished deliverable, and the company's ACTUAL installed departments to
decide whether another department must now act to fulfil the goal (any
department - marketing→sales, sales→marketing, anything installed). If yes, the
target department's director is briefed and runs automatically - no CEO
round-trip. If the deliverable itself fulfils the goal, nothing happens and the
result simply returns to the user.

Cost/latency: zero LLM calls when the company has no other department; exactly
one otherwise, off the request path (fired from the engine's background pool
AFTER the run result is already returned).
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)

_OUTPUT_DIGEST_CAP = 2200
_TASK_CAP = 600


class WorkflowHandoffRouter:

    def __init__(self, departments_repo=None, employees_repo=None):
        # Injectable for tests, lazy by default to keep imports light.
        if departments_repo is None or employees_repo is None:
            from app.repositories.department_repository import (
                DepartmentRepository,
                DepartmentEmployeeRepository,
            )
            departments_repo = departments_repo or DepartmentRepository()
            employees_repo = employees_repo or DepartmentEmployeeRepository()
        self._departments = departments_repo
        self._employees = employees_repo

    # ── Entry point (called off the request path) ─────────────────────────────

    def maybe_handoff(self, company_id: str, run: dict, template: dict, state: dict) -> dict | None:
        """Decide and, when warranted, execute a cross-department follow-up.
        Returns the created task dict, or None when no handoff happened."""
        try:
            # A handed-off follow-up is a plain task, not a workflow run, so
            # cascades are structurally impossible - but skip runs that were
            # themselves started as a handoff, for belt-and-braces safety.
            if (run.get("inputs") or {}).get("_handoff_from"):
                return None

            own_dept_id = str(run.get("department_id") or "")
            others = [d for d in (self._departments.get_by_company(company_id) or [])
                      if str(d.get("id")) != own_dept_id]
            if not others:
                return None  # nothing to hand off to - zero LLM cost

            decision = self._decide(run, template, state, others)
            if not decision:
                return None

            target = decision["department"]
            task_text = decision["task"]
            log.info(
                f"Workflow handoff: '{template.get('slug')}' → {target.get('name')} - "
                f"{decision.get('reason', '')[:120]}"
            )
            return self._execute_handoff(company_id, run, template, state, target, task_text,
                                         reason=decision.get("reason") or "")
        except Exception as e:
            log.warning(f"workflow handoff failed (non-fatal): {e}")
            return None

    # ── The one LLM decision ──────────────────────────────────────────────────

    def _decide(self, run: dict, template: dict, state: dict,
                departments: list[dict]) -> dict | None:
        """One LLM call: does fulfilling the user's goal now REQUIRE another
        department to act on this deliverable? Returns {department, task, reason}
        or None. Reasons from goal+output+real departments - no keyword rules."""
        goal = json.dumps(
            {k: v for k, v in (run.get("inputs") or {}).items() if not k.startswith("_")},
            ensure_ascii=False,
        )[:500]
        digest = self._outputs_digest(state)

        roster = self._department_roster(departments)
        dept_lines = "\n".join(
            f"- {d['name']}: {', '.join(roster.get(str(d.get('id')), [])) or 'no active agents'}"
            for d in departments
        )
        by_name = {(d.get("name") or "").strip().lower(): d for d in departments}

        system = (
            "A department just completed a workflow. You decide whether fulfilling the USER'S "
            "GOAL now REQUIRES a different department to act on the deliverable - reason from "
            "the goal and what was actually produced, not from surface keywords.\n\n"
            "Hand off ONLY when the deliverable clearly creates work that another available "
            "department must do next for the goal to be met, and that work is concrete enough "
            "to brief. If the deliverable itself fulfils the goal, if the natural next step "
            "belongs to the same department or to a human decision, or if you are unsure, "
            "do NOT hand off - the result goes back to the user.\n\n"
            f"Available departments (with their specialists):\n{dept_lines}\n\n"
            'Return ONLY JSON: {"handoff": true|false, "department": "<exact name or null>", '
            '"task": "<specific brief for that department, or null>", "reason": "<one line>"}'
        )
        user = (
            f"Workflow: {template.get('name') or template.get('slug')}\n"
            f"User's goal/inputs: {goal}\n\n"
            f"Deliverable produced:\n{digest}"
        )
        try:
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content": system},
                 {"role": "user", "content": user}],
                None, 0, max_tokens=250,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
        except Exception as e:
            log.warning(f"handoff decision LLM failed - returning to user: {e}")
            return None

        if not isinstance(data, dict) or not data.get("handoff"):
            return None
        target = by_name.get(str(data.get("department") or "").strip().lower())
        task = (data.get("task") or "").strip()
        if not target or not task:
            return None  # named a department we don't have, or no brief - back to user
        return {"department": target, "task": task[:_TASK_CAP],
                "reason": (data.get("reason") or "").strip()}

    # ── Execution: brief the target department's director ─────────────────────

    def _execute_handoff(self, company_id: str, run: dict, template: dict, state: dict,
                         target: dict, task_text: str, *, reason: str) -> dict | None:
        digest = self._outputs_digest(state)
        context = (
            f"HANDOFF from the {template.get('name') or 'previous'} workflow. "
            f"Why you: {reason}\n\nWhat was produced (build on it, don't redo it):\n{digest}"
        )

        from app.services.workflow.task_service import TaskService
        tasks = TaskService()
        task = tasks.create_task(company_id, {
            "title": f"[Handoff] {task_text[:180]}",
            "description": task_text,
            "department_id": target["id"],
            "status": "in_progress",
            "source": "workflow_handoff",
        })

        self._audit(
            company_id, "workflow_handoff_started",
            f"Handoff → {target.get('name')}: {task_text[:120]}",
            run=run, target=target, task=task, payload={"reason": reason},
        )
        self._notify_chat(
            run, company_id,
            f"{template.get('name') or 'The workflow'} is done - its output needs "
            f"{target.get('name')} next ({reason or 'follow-up work'}), so I've handed "
            "it over. I'll post their result here.",
        )

        # Run the target department's director (or best available agent) NOW.
        try:
            candidates = [a for a in (self._employees.get_active_employees(target["id"]) or [])]
            node = next((a for a in candidates
                         if "director" in (a.get("role") or "").lower()), None) \
                or (candidates[0] if candidates else None)
            if not node:
                tasks.update_task(task["id"], company_id, {"status": "pending"})
                return task
            from app.agents.registry import agent_for
            from app.agents.job_file import JobFile
            agent = agent_for(company_id, node, depth=0)
            # The handoff crosses into another department, which is exactly where the
            # original request stops travelling: this task text was written by the
            # workflow about the workflow. The run's own job file carries what the
            # founder asked at intake, and what the first department decided.
            ctx = (state or {}).get("context") or {}
            inputs = run.get("inputs") or {}
            given = "\n".join(f"{k}: {v}" for k, v in inputs.items()
                              if v not in (None, "", []) and not str(k).startswith("_"))
            agent._job = JobFile.open(
                f"Workflow started: {template.get('name') or template.get('slug') or ''}\n{given}".strip(),
                requested_by="the founder, in what they filled in to start this workflow",
                prior=ctx.get("job_file"),
            )
            agent._job.assign(
                f"{template.get('name') or 'The previous workflow'}",
                f"{node.get('name') or target.get('name')} ({target.get('name')})",
                task_text,
            )
            result = agent.run(task_text, context)
            output = (result.get("output") or "").strip()
            tasks.update_task(task["id"], company_id,
                              {"status": "done", "output": output[:12000]})
            self._audit(
                company_id, "workflow_handoff_completed",
                f"{target.get('name')} finished the handoff task",
                run=run, target=target, task=task,
            )
            self._notify_chat(
                run, company_id,
                f"{node.get('name') or target.get('name')} finished the handoff work:\n\n"
                f"{output[:1500]}",
            )
        except Exception as e:
            log.error(f"handoff execution failed: {e}")
            try:
                tasks.update_task(task["id"], company_id, {"status": "pending"})
            except Exception:
                pass
        return task

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _department_roster(self, departments: list[dict]) -> dict[str, list[str]]:
        roster: dict[str, list[str]] = {}
        for d in departments:
            try:
                agents = self._employees.get_active_employees(d["id"]) or []
            except Exception:
                agents = []
            roster[str(d.get("id"))] = [
                (a.get("role") or "").replace("_", " ") for a in agents if a.get("role")
            ]
        return roster

    @staticmethod
    def _outputs_digest(state: dict) -> str:
        parts: list[str] = []
        for sid, info in (state.get("steps") or {}).items():
            if info.get("status") != "done":
                continue
            out = (info.get("summary") or info.get("output") or "").strip()
            if out:
                parts.append(f"[{sid}] {out[:400]}")
        return "\n".join(parts)[:_OUTPUT_DIGEST_CAP] or "(no step outputs recorded)"

    @staticmethod
    def _audit(company_id: str, action_type: str, summary: str, *,
               run: dict, target: dict, task: dict | None, payload: dict | None = None) -> None:
        try:
            from app.services.company.audit_service import AuditService
            AuditService().log(
                company_id, action_type, summary,
                actor_type="workflow", actor_name="HandoffRouter",
                entity_type="task", entity_id=(task or {}).get("id"),
                payload={**(payload or {}), "target_department": target.get("name")},
                workflow_run_id=run.get("id"),
                department_id=target.get("id"),
            )
        except Exception as e:
            log.warning(f"handoff audit failed: {e}")

    @staticmethod
    def _notify_chat(run: dict, company_id: str, content: str) -> None:
        session_id = ((run.get("state") or {}).get("context") or {}).get("chat_session_id")
        if not session_id:
            return
        try:
            from app.repositories.chat_repository import (
                ChatMessageRepository, ChatSessionRepository,
            )
            sessions = ChatSessionRepository()
            if not sessions.belongs_to_company(session_id, company_id):
                return
            ChatMessageRepository().add(session_id, "assistant", content)
            sessions.touch(session_id)
        except Exception as e:
            log.warning(f"handoff chat notify failed: {e}")
