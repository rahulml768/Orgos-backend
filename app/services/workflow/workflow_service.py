"""Workflow orchestration - templates (DB) + runs (dynamic executor)."""

from __future__ import annotations

import threading

from app.workflows.engine import WorkflowEngine
from app.workflows.seeds.marketing_workflows import MARKETING_WORKFLOW_SEEDS
from app.workflows.seeds.sales_workflows import SALES_WORKFLOW_SEEDS
from app.workflows.validator import normalize_role, validate_workflow_seed
from app.repositories.workflow_repository import WorkflowRepository
from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class WorkflowService:

    def __init__(self):
        self._repo = WorkflowRepository()
        self._engine = WorkflowEngine()
        self._agents = AgentRepository()

    # ── Template sync (dynamic catalog - not hardcoded in executor) ───────────

    # The seeds are constants in the code, the same for every company, so syncing them per
    # install repeated ~40 database calls for nothing. Once per process, after a deploy.
    _synced: dict[str, int] = {}
    _sync_lock = threading.Lock()

    def _sync_department_templates(self, dept_name: str, seeds: list[dict]) -> int:
        with self._sync_lock:
            if dept_name in self._synced:
                return self._synced[dept_name]
            count = self._sync_department_templates_now(dept_name, seeds)
            if count:
                self._synced[dept_name] = count
            return count

    def _sync_department_templates_now(self, dept_name: str, seeds: list[dict]) -> int:
        tpl_id = self._repo.department_template_id_for_name(dept_name)
        if not tpl_id:
            log.warning(f"{dept_name} department template not found - skip workflow seed")
            return 0
        count = 0
        for seed in seeds:
            cleaned, errors = validate_workflow_seed(seed)
            if not cleaned:
                log.error(f"Skipping invalid workflow seed '{seed.get('slug')}': {errors}")
                continue
            if self._repo.upsert_template(tpl_id, cleaned):
                count += 1
        log.info(f"Synced {count} {dept_name} workflow templates")
        return count

    def sync_marketing_templates(self) -> int:
        return self._sync_department_templates("Marketing", MARKETING_WORKFLOW_SEEDS)

    def sync_sales_templates(self) -> int:
        return self._sync_department_templates("Sales", SALES_WORKFLOW_SEEDS)

    def _dept_template_id(self, department_id: str) -> str | None:
        dept = self._agents.get_department(department_id)
        if not dept:
            return None
        return self._repo.department_template_id_for_name(dept.get("name") or "")

    def _assert_dept_access(self, company_id: str, department_id: str) -> dict:
        dept = self._agents.get_department(department_id)
        if not dept or dept.get("company_id") != company_id:
            raise ValueError("Department not found")
        return dept

    # ── Templates API ─────────────────────────────────────────────────────────

    def list_templates(self, company_id: str, department_id: str) -> list:
        self._assert_dept_access(company_id, department_id)
        tpl_id = self._dept_template_id(department_id)
        if not tpl_id:
            return []
        rows = self._repo.list_templates(tpl_id)
        return [
            {
                "slug": r["slug"],
                "name": r["name"],
                "description": r.get("description"),
                "version": r.get("version"),
                "inputs": (r.get("definition") or {}).get("inputs") or [],
                "step_count": len((r.get("definition") or {}).get("steps") or []),
            }
            for r in rows
        ]

    def get_template(self, company_id: str, department_id: str, slug: str) -> dict | None:
        self._assert_dept_access(company_id, department_id)
        tpl_id = self._dept_template_id(department_id)
        if not tpl_id:
            return None
        row = self._repo.get_template_by_slug(tpl_id, slug)
        if not row:
            return None
        defn = row.get("definition") or {}
        return {
            "slug": row["slug"],
            "name": row["name"],
            "description": row.get("description"),
            "version": row.get("version"),
            "inputs": defn.get("inputs") or [],
            "steps": [
                {"id": s.get("id"), "kind": s.get("kind"), "role": s.get("role"),
                 "depends_on": s.get("depends_on")}
                for s in (defn.get("steps") or [])
            ],
        }

    # ── Runs ──────────────────────────────────────────────────────────────────

    def start_run(
        self,
        company_id: str,
        department_id: str,
        slug: str,
        inputs: dict,
        *,
        started_by: str | None = None,
        background: bool = False,
        chat_session_id: str | None = None,
    ) -> dict:
        tpl_id = self._dept_template_id(department_id)
        if not tpl_id:
            raise ValueError("Department has no workflow templates")
        template = self._repo.get_template_by_slug(tpl_id, slug)
        if not template:
            raise ValueError(f"Workflow template '{slug}' not found")
        self._validate_inputs(template, inputs)
        # Same gate a delegated task gets: verify publish platforms are connected
        # BEFORE any agent work runs, so the run can't die halfway on a missing tool.
        from app.repositories.integration_repository import IntegrationRepository
        from app.services.workflow.workflow_preflight import (
            WorkflowIntegrationsMissing, missing_integrations_for_workflow,
        )
        missing = missing_integrations_for_workflow(
            IntegrationRepository(), company_id, template, inputs,
        )
        if missing:
            raise WorkflowIntegrationsMissing(missing)
        runner = self._engine.start_and_run_async if background else self._engine.start_and_run
        run = runner(
            company_id, department_id, template, inputs, started_by=started_by,
            chat_session_id=chat_session_id,
        )
        # Let Slack know a workflow kicked off - a campaign going live is worth surfacing.
        try:
            from app.services.social.slack_service import notify
            from app.core.config import SLACK_WORK_CHANNEL
            name = template.get("name") or slug.replace("_", " ")
            notify(company_id, f":rocket: *Workflow started:* {name} - the team is on it.",
                   channel=SLACK_WORK_CHANNEL)
        except Exception:
            pass
        return run

    def advance_run(self, company_id: str, run_id: str) -> dict:
        run = self._repo.get_run(run_id, company_id)
        if not run:
            raise ValueError("Run not found")
        template = self._engine._load_template_for_run(run)
        if not template:
            raise ValueError("Template not found for run")
        return self._engine.advance(run_id, company_id, template)

    def _role_display_names(self, department_id: str) -> dict[str, str]:
        names: dict[str, str] = {}
        for emp in self._agents.get_by_department(department_id):
            role = normalize_role(emp.get("role"))
            if role:
                names[role] = emp.get("name") or role.replace("_", " ").title()
        return names

    def get_run(self, company_id: str, run_id: str, *, include_audit: bool = True) -> dict | None:
        run = self._repo.get_run(run_id, company_id)
        if not run:
            return None
        template = self._engine._load_template_for_run(run)
        if template:
            role_names = self._role_display_names(run.get("department_id") or "")
            enriched = self._engine._enrich_run(run, template, role_names=role_names)
        else:
            enriched = run
        if include_audit:
            try:
                from app.services.company.audit_service import AuditService
                enriched["audit_trail"] = AuditService().list_actions(
                    company_id, workflow_run_id=run_id, limit=80,
                )
            except Exception:
                enriched["audit_trail"] = []
        enriched["resumable"] = (enriched.get("status") or "") in (
            "running", "waiting_approval", "pending",
        )
        ctx = (enriched.get("state") or {}).get("context") or {}
        if ctx.get("chat_session_id"):
            enriched["chat_session_id"] = ctx["chat_session_id"]
        return enriched

    def workflow_started_payload(self, run: dict, *, department: str | None = None) -> dict:
        return {
            "type": "workflow_started",
            "run_id": run.get("id"),
            "workflow_name": run.get("template_name") or run.get("template_slug"),
            "slug": run.get("template_slug"),
            "status": run.get("status"),
            "department_id": run.get("department_id"),
            "department": department,
            "progress": run.get("progress"),
            "phases": run.get("phases"),
            "waiting_approval": run.get("status") == "waiting_approval",
        }

    def link_chat_session(self, company_id: str, run_id: str, session_id: str) -> None:
        run = self._repo.get_run(run_id, company_id)
        if not run:
            return
        state = dict(run.get("state") or {})
        ctx = dict(state.get("context") or {})
        ctx["chat_session_id"] = session_id
        state["context"] = ctx
        self._repo.update_run(run_id, company_id, {"state": state})

    def list_resumable_runs(self, company_id: str, department_id: str | None = None) -> list:
        """Runs that can be continued after interruption (DB-backed checkpoints)."""
        rows = self._repo.list_runs(company_id, department_id, limit=30)
        out = []
        for r in rows:
            if r.get("status") not in ("running", "waiting_approval", "pending"):
                continue
            full = self.get_run(company_id, r["id"], include_audit=False)
            if full:
                out.append({
                    "id": full.get("id"),
                    "status": full.get("status"),
                    "template_slug": full.get("template_slug"),
                    "template_name": full.get("template_name"),
                    "current_step_index": full.get("current_step_index"),
                    "progress": full.get("progress"),
                    "updated_at": full.get("updated_at"),
                    "resumable": True,
                })
        return out

    def resume_run(self, company_id: str, run_id: str) -> dict:
        """Manually resume a durable workflow from its last DB checkpoint."""
        run = self._repo.get_run(run_id, company_id)
        if not run:
            raise ValueError("Run not found")
        status = run.get("status") or ""
        if status == "waiting_approval":
            raise ValueError(
                "This run is waiting for approval - approve or reject in Approvals first."
            )
        if status in ("completed", "cancelled", "failed"):
            raise ValueError(f"Run already finished with status: {status}")

        template = self._engine._load_template_for_run(run)
        if not template:
            raise ValueError("Template not found for run")

        from app.services.company.audit_service import AuditService
        AuditService().log(
            company_id,
            "workflow_resumed",
            f"Resumed workflow from checkpoint (step {run.get('current_step_index', 0)})",
            actor_type="user",
            entity_type="workflow_run",
            entity_id=run_id,
            workflow_run_id=run_id,
            department_id=run.get("department_id"),
        )
        self._engine.advance_async(run_id, company_id, template)
        return self.get_run(company_id, run_id) or run

    def cancel_run(
        self,
        company_id: str,
        run_id: str,
        *,
        cancelled_by: str | None = None,
    ) -> dict:
        from app.workflows.types import RUN_TERMINAL
        run = self._repo.get_run(run_id, company_id)
        if not run:
            raise ValueError("Run not found")
        if (run.get("status") or "") in RUN_TERMINAL:
            raise ValueError(f"Run already finished with status: {run.get('status')}")
        updated = self._repo.update_run(run_id, company_id, {"status": "cancelled"})
        from app.services.company.audit_service import AuditService
        AuditService().log(
            company_id, "workflow_cancelled",
            f"Workflow cancelled by {cancelled_by or 'user'}",
            actor_type="user", actor_name=cancelled_by,
            entity_type="workflow_run", entity_id=run_id,
            workflow_run_id=run_id, department_id=run.get("department_id"),
        )
        return updated or run

    def takeover_run(
        self,
        company_id: str,
        run_id: str,
        *,
        note: str | None = None,
        taken_over_by: str | None = None,
    ) -> dict:
        """Human claims the workflow - stops AI execution and returns full context
        so the human can continue the work manually.  A task is created to track it."""
        from app.workflows.types import RUN_TERMINAL, RUN_TAKEN_OVER, STEP_DONE
        run = self._repo.get_run(run_id, company_id)
        if not run:
            raise ValueError("Run not found")
        if (run.get("status") or "") in RUN_TERMINAL:
            raise ValueError(f"Run already finished with status: {run.get('status')}")

        state = dict(run.get("state") or {})
        steps_state = dict(state.get("steps") or {})

        # Build ordered context from completed steps
        template = self._engine._load_template_for_run(run)
        all_steps: list[dict] = []
        if template:
            defn = (template.get("definition") or {})
            all_steps = defn.get("steps") or []

        context_steps: list[dict] = []
        pending_step: dict | None = None
        for step in all_steps:
            sid = step.get("id") or ""
            ss = steps_state.get(sid) or {}
            status = ss.get("status") or "pending"
            if status == STEP_DONE:
                context_steps.append({
                    "step_id": sid,
                    "kind": step.get("kind", "agent"),
                    "role": ss.get("role") or step.get("role"),
                    "output": (ss.get("output") or "")[:2000],
                    "summary": (ss.get("summary") or ss.get("output") or "")[:400],
                    "status": "done",
                })
            elif status in ("running", "waiting_approval") and not pending_step:
                pending_step = {
                    "step_id": sid,
                    "kind": step.get("kind", "agent"),
                    "role": step.get("role"),
                    "title": step.get("title") or step.get("task"),
                    "status": status,
                }

        # Persist taken-over status
        self._repo.update_run(run_id, company_id, {"status": RUN_TAKEN_OVER})

        # Create a task so the human has a trackable item with all AI context
        context_text = "\n\n".join(
            f"**[{cs['step_id']}]** ({cs.get('role') or cs['kind']})\n{cs['summary']}"
            for cs in context_steps
        ) or "No steps were completed before takeover."
        workflow_name = run.get("template_name") or run.get("template_slug") or "Workflow"
        task_data = {
            "title": f"Manual continuation: {workflow_name}",
            "description": (
                f"You took over the **{workflow_name}** workflow"
                + (f"\n\n**Note:** {note}" if note else "")
                + (f"\n\n**Stopped at:** {pending_step['step_id']} ({pending_step.get('role') or pending_step['kind']})"
                   if pending_step else "")
                + f"\n\n---\n\n**AI work completed before takeover:**\n\n{context_text}"
            ),
            "status": "pending",
            "department_id": run.get("department_id"),
            "created_by": taken_over_by or "takeover",
            "metadata": {
                "source": "workflow_takeover",
                "workflow_run_id": run_id,
                "takeover_note": note,
            },
        }
        task = None
        try:
            from app.services.workflow.task_service import TaskService
            task = TaskService().create_task(company_id, task_data)
        except Exception as e:
            log.warning(f"takeover task creation failed: {e}")

        from app.services.company.audit_service import AuditService
        AuditService().log(
            company_id, "workflow_taken_over",
            f"Workflow taken over by {taken_over_by or 'user'} at step "
            f"{pending_step['step_id'] if pending_step else 'N/A'}",
            actor_type="user", actor_name=taken_over_by,
            entity_type="workflow_run", entity_id=run_id,
            workflow_run_id=run_id, department_id=run.get("department_id"),
            payload={"note": note, "pending_step": pending_step},
        )

        return {
            "run_id": run_id,
            "workflow_name": workflow_name,
            "context_steps": context_steps,
            "pending_step": pending_step,
            "task": task,
            "status": RUN_TAKEN_OVER,
        }

    def list_runs(self, company_id: str, department_id: str | None = None) -> list:
        return self._repo.list_runs(company_id, department_id)

    def recover_stuck_runs(self, *, older_than_minutes: int = 30, max_runs: int = 5) -> int:
        """Watchdog: re-advance workflow runs stuck in 'running' (e.g. the executor
        crashed or lost the network mid-step). `advance` re-executes from the
        persisted current_step_index, so recovery is just a normal advance.
        Bounded per call; returns the number of runs recovered."""
        stuck = self._repo.list_stuck_runs(older_than_minutes, limit=max_runs)
        recovered = 0
        for r in stuck:
            run_id, company_id = r.get("id"), r.get("company_id")
            if not run_id or not company_id:
                continue
            # Re-fetch to avoid racing a run that has since moved on.
            fresh = self._repo.get_run(run_id, company_id)
            if not fresh or fresh.get("status") != "running":
                continue
            template = self._engine._load_template_for_run(fresh)
            if not template:
                log.warning(f"watchdog: no template for stuck run {run_id} - skipping")
                continue
            try:
                log.info(f"watchdog: recovering stuck run {run_id} at step "
                         f"{fresh.get('current_step_index')}")
                self._engine.advance(run_id, company_id, template)
                from app.services.company.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "workflow_recovered",
                    f"Auto-recovered stuck workflow at step {fresh.get('current_step_index', 0)}",
                    actor_type="system",
                    actor_name="watchdog",
                    entity_type="workflow_run",
                    entity_id=run_id,
                    workflow_run_id=run_id,
                    department_id=fresh.get("department_id"),
                )
                recovered += 1
            except Exception as e:
                log.warning(f"watchdog: recovery failed for {run_id}: {e}")
        if recovered:
            log.info(f"watchdog: recovered {recovered} stuck workflow run(s)")
        return recovered

    def resume_from_approval(
        self,
        approval: dict,
        *,
        approved: bool,
        feedback: str | None = None,
        edited_inputs: dict | None = None,
    ) -> dict | None:
        payload = approval.get("payload") or {}
        run_id = payload.get("workflow_run_id")
        if not run_id:
            return None
        company_id = approval.get("company_id")
        if approved and edited_inputs:
            run = self._repo.get_run(run_id, company_id)
            if run:
                inputs = {**(run.get("inputs") or {}), **edited_inputs}
                self._repo.update_run(run_id, company_id, {"inputs": inputs})
        self._engine.resume_after_approval(
            run_id,
            company_id,
            approved=approved,
            feedback=feedback,
            approval_id=approval.get("id"),
        )
        return self.get_run(company_id, run_id)

    def resume_from_human_task(self, task: dict) -> dict | None:
        """A workflow-linked task was marked done - resume the paused run with
        the teammate's submitted output as that step's result."""
        run_id = task.get("workflow_run_id")
        company_id = task.get("company_id")
        if not run_id or not company_id:
            return None
        self._engine.resume_after_human_task(run_id, company_id, task=task)
        return self.get_run(company_id, run_id)

    def replan_after_rejection(
        self,
        company_id: str,
        run_id: str,
        feedback: str | None,
    ) -> dict | None:
        """After a workflow approval is rejected - build a revised plan for the user."""
        run = self._repo.get_run(run_id, company_id)
        if not run:
            return None
        department_id = run.get("department_id")
        if not department_id:
            return None

        inputs = dict(run.get("inputs") or {})
        state = run.get("state") or {}
        done_bits: list[str] = []
        for sid, info in (state.get("steps") or {}).items():
            if info.get("status") != "done":
                continue
            label = info.get("role") or info.get("agent") or sid
            text = (info.get("summary") or info.get("output") or "").strip()
            if text:
                done_bits.append(f"- {label}: {text[:240]}")

        original = (inputs.get("goal") or inputs.get("topic") or "").strip()
        reject_at = (state.get("rejection") or {}).get("at_step_id") or state.get("pending_step_id")

        goal = (
            "Revise the marketing deliverable - the user REJECTED the approval gate.\n"
            f"Rejection feedback: {feedback or 'No reason given'}\n"
            f"Original goal: {original or 'see inputs'}\n"
            + (f"Rejected at step: {reject_at}\n" if reject_at else "")
            + ("Work completed before rejection:\n" + "\n".join(done_bits[-8:]) if done_bits else "")
            + "\n\nDesign a revised pipeline that addresses the feedback. "
            "Reuse prior work where still valid; replace what was rejected."
        )

        from app.services.workflow.workflow_planner_service import WorkflowPlannerService
        plan = WorkflowPlannerService().plan(
            company_id, department_id, goal, inputs=inputs,
        )
        if plan.get("status") != "ready":
            return None

        dept = self._agents.get_department(department_id) or {}
        plan["type"] = "workflow_replan"
        plan["replaces_run_id"] = run_id
        plan["rejection_feedback"] = feedback or ""
        plan["department"] = dept.get("name") or plan.get("department")
        return plan

    # ── Visual agent graph (structure + optional active run overlay) ─────────

    def get_agent_graph(self, company_id: str, department_id: str, *, run_id: str | None = None) -> dict:
        dept = self._assert_dept_access(company_id, department_id)

        nodes_raw = self._agents.get_by_department(department_id)
        nodes = []
        edges = []
        for n in nodes_raw:
            nodes.append({
                "id": n["id"],
                "name": n.get("name"),
                "role": n.get("role"),
                "node_type": n.get("node_type") or "specialist",
                "field": n.get("field"),
                "status": "idle",
            })
            if n.get("parent_id"):
                edges.append({"from": n["parent_id"], "to": n["id"], "type": "reports_to"})

        if run_id:
            run = self.get_run(company_id, run_id)
            if run:
                steps_state = (run.get("state") or {}).get("steps") or {}
                role_status: dict[str, str] = {}
                for _sid, info in steps_state.items():
                    role = info.get("role")
                    if role:
                        role_status[role] = info.get("status") or "done"
                for node in nodes:
                    role = (node.get("role") or "").lower()
                    if role in role_status:
                        st = role_status[role]
                        node["status"] = "running" if st == "running" else (
                            "waiting" if st == "waiting_approval" else "done"
                        )
                if run.get("status") == "waiting_approval":
                    for node in nodes:
                        if node.get("status") == "idle":
                            node["status"] = "pending"

        return {"nodes": nodes, "edges": edges, "department": dept.get("name")}

    @staticmethod
    def _validate_inputs(template: dict, inputs: dict) -> None:
        defn = template.get("definition") or {}
        for spec in defn.get("inputs") or []:
            if not spec.get("required"):
                continue
            val = inputs.get(spec["key"])
            if val is None:
                raise ValueError(f"Missing required input: {spec['key']}")
            if isinstance(val, str) and not val.strip():
                raise ValueError(f"Missing required input: {spec['key']}")

    # ── Chat / agent helpers ──────────────────────────────────────────────────

    _SLUG_HINTS: dict[str, list[str]] = {}  # deprecated - planner uses LLM pick; kept for compat

    def resolve_slug(self, company_id: str, department_id: str, hint: str) -> str | None:
        """Match workflow slug from explicit slug or template name only (no phrase hacks)."""
        hint_l = (hint or "").strip().lower()
        if not hint_l:
            return None
        templates = self.list_templates(company_id, department_id)
        for t in templates:
            if t["slug"] == hint_l:
                return t["slug"]
        for t in templates:
            name = (t.get("name") or "").lower()
            if hint_l == name or hint_l in name or name in hint_l:
                return t["slug"]
        for t in templates:
            slug = t["slug"]
            if hint_l == slug.replace("_", " ") or slug.replace("_", " ") == hint_l:
                return slug
        return None

    def input_status(self, template_row: dict, inputs: dict | None) -> tuple[dict, list[dict], list[dict]]:
        """Return (merged_inputs, missing_required_specs, all_input_specs)."""
        defn = template_row.get("definition") or {}
        specs = defn.get("inputs") or []
        merged = {**(inputs or {})}
        missing: list[dict] = []
        for spec in specs:
            key = spec.get("key")
            if not key:
                continue
            val = merged.get(key)
            if spec.get("required") and (val is None or (isinstance(val, str) and not str(val).strip())):
                missing.append(spec)
            elif val is not None and isinstance(val, str) and val.strip():
                merged[key] = val.strip()
        return merged, missing, specs

    def prepare_start(
        self,
        company_id: str,
        department_id: str,
        slug_hint: str,
        inputs: dict | None,
    ) -> dict:
        """Validate and either return intake_needed or ready to start."""
        dept = self._assert_dept_access(company_id, department_id)
        slug = self.resolve_slug(company_id, department_id, slug_hint)
        if not slug:
            templates = self.list_templates(company_id, department_id)
            return {
                "status": "not_found",
                "message": f"No workflow matching '{slug_hint}'",
                "available": [{"slug": t["slug"], "name": t["name"]} for t in templates[:12]],
                "department": dept.get("name"),
            }
        tpl_id = self._dept_template_id(department_id)
        template_row = self._repo.get_template_by_slug(tpl_id, slug) if tpl_id else None
        if not template_row:
            return {"status": "not_found", "message": f"Template '{slug}' not found"}
        merged, missing, specs = self.input_status(template_row, inputs)
        meta = {
            "slug": slug,
            "name": template_row.get("name"),
            "description": template_row.get("description"),
            "department_id": department_id,
            "department": dept.get("name"),
            "inputs_partial": merged,
            "input_specs": specs,
        }
        if missing:
            return {
                "status": "intake_needed",
                **meta,
                "missing_fields": missing,
                "instruction": (
                    "Ask the user for the missing fields in ONE friendly message (2-4 bullets). "
                    "Do NOT call start_workflow again until they answer."
                ),
            }
        return {"status": "ready", **meta, "inputs": merged, "template_row": template_row}

    def get_template_row(
        self, company_id: str, department_id: str, slug: str,
    ) -> dict | None:
        self._assert_dept_access(company_id, department_id)
        tpl_id = self._dept_template_id(department_id)
        if not tpl_id:
            return None
        return self._repo.get_template_by_slug(tpl_id, slug)

    def upsert_generated_template(
        self, company_id: str, department_id: str, seed: dict,
    ) -> dict:
        """Save an AI-generated or user-edited workflow definition (idempotent upsert by slug)."""
        from app.workflows.validator import validate_workflow_seed

        self._assert_dept_access(company_id, department_id)
        tpl_id = self._dept_template_id(department_id)
        if not tpl_id:
            raise ValueError("Department has no workflow templates")
        cleaned_seed, errors = validate_workflow_seed(seed)
        if not cleaned_seed:
            raise ValueError("; ".join(errors) or "Invalid workflow definition")
        row = self._repo.upsert_template(tpl_id, cleaned_seed)
        if not row:
            raise ValueError("Could not save generated workflow")
        return row

    def list_roles(self, company_id: str, department_id: str) -> list[dict]:
        """Agent roles available in the workflow step editor."""
        from app.workflows.validator import KNOWN_ROLES
        from app.services.workflow.workflow_planner_service import WorkflowPlannerService

        self._assert_dept_access(company_id, department_id)
        names = WorkflowPlannerService()._role_display_names(department_id)
        return [
            {"role": r, "label": names.get(r, r.replace("_", " ").title())}
            for r in sorted(KNOWN_ROLES)
        ]

    def template_as_plan(self, company_id: str, department_id: str, slug: str) -> dict | None:
        """Load a DB template as a reviewable workflow_plan (for the visual editor)."""
        tpl = self.get_template(company_id, department_id, slug)
        if not tpl:
            return None
        defn = tpl.get("definition") or {}
        seed = {
            "slug": tpl["slug"],
            "name": tpl["name"],
            "description": tpl.get("description") or "",
            "version": tpl.get("version") or 1,
            "inputs": tpl.get("inputs") or defn.get("inputs") or [],
            "steps": defn.get("steps") or [],
        }
        from app.services.workflow.workflow_planner_service import WorkflowPlannerService
        return WorkflowPlannerService()._build_plan_payload(
            company_id, department_id, seed, {}, source="template",
        )

    def rebuild_plan_from_steps(
        self, company_id: str, department_id: str, plan: dict, steps_ui: list[dict],
    ) -> dict:
        """Apply drag-and-drop / field edits from the visual editor."""
        from app.services.workflow.workflow_planner_service import WorkflowPlannerService
        from app.workflows.validator import validate_workflow_seed
        from app.workflows.phases import build_phases_for_plan

        self._assert_dept_access(company_id, department_id)
        planner = WorkflowPlannerService()
        seed = planner.ui_steps_to_seed(plan, steps_ui)
        cleaned, errors = validate_workflow_seed(seed)
        if not cleaned:
            raise ValueError("; ".join(errors) or "Invalid workflow steps")

        role_names = planner._role_display_names(department_id)
        steps_for_ui = planner._steps_for_ui(cleaned["steps"], role_names)
        phases_ui = build_phases_for_plan(cleaned["steps"], steps_for_ui, role_names)
        integrations = planner._integrations_for_goal(plan.get("inputs") or {}, cleaned)
        integrations = planner.enrich_integrations_connected(company_id, integrations)

        updated = {
            **plan,
            "slug": cleaned["slug"],
            "name": cleaned["name"],
            "description": cleaned.get("description") or plan.get("description") or "",
            "steps": steps_for_ui,
            "phases": phases_ui,
            "definition": cleaned,
            "integrations": integrations,
            "source": "generated",
            "user_edited": True,
        }
        return updated

    def start_from_plan(
        self, company_id: str, department_id: str, plan: dict, *, background: bool = True,
    ) -> dict:
        """After user approves a workflow_plan card - save if generated, then run."""
        slug = (plan.get("slug") or "").strip()
        inputs = plan.get("inputs") if isinstance(plan.get("inputs"), dict) else {}
        definition = plan.get("definition") or {}
        source = plan.get("source") or "template"
        user_edited = bool(plan.get("user_edited"))

        if user_edited and definition:
            self.upsert_generated_template(company_id, department_id, definition)
            slug = (definition.get("slug") or slug).strip()
        elif source == "generated" or slug.startswith("gen-"):
            if definition:
                self.upsert_generated_template(company_id, department_id, definition)
            else:
                raise ValueError("Generated plan missing definition")

        prepared = self.prepare_start(company_id, department_id, slug, inputs)
        if prepared.get("status") == "intake_needed":
            missing = ", ".join(
                f.get("key", "") for f in prepared.get("missing_fields") or []
            )
            raise ValueError(f"Missing required inputs: {missing}")
        if prepared.get("status") != "ready":
            raise ValueError(prepared.get("message") or "Workflow not ready to start")

        return self.start_run(
            company_id, department_id, prepared["slug"], prepared["inputs"],
            started_by="user_approved_plan", background=background,
        )
