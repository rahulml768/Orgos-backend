"""
Learning loop — capture outcomes and feedback, inject into future runs.

Closes the Mindra-style quality-improvement gap:
  • Approval rejection → durable lesson (preferences + memory)
  • Workflow completed → LLM distills what worked → durable memory
  • Planner + specialists read lessons before acting
"""

from __future__ import annotations

import json

from app.core.groq_client import get_groq
from app.repositories.memory_repository import MemoryRepository
from app.repositories.preference_repository import PreferenceRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_GROQ_MODEL = "llama-3.3-70b-versatile"
_MAX_LESSON_CHARS = 480
_MAX_OUTCOME_CHARS = 600


class LearningService:

    def __init__(self) -> None:
        self._memory = MemoryRepository()
        self._preferences = PreferenceRepository()

    # ── Capture ───────────────────────────────────────────────────────────────

    def capture_approval_rejection(
        self,
        company_id: str,
        approval: dict,
        feedback: str | None,
        *,
        department_id: str | None = None,
    ) -> None:
        fb = (feedback or "").strip()
        title = (approval.get("title") or "Approval").strip()
        type_ = approval.get("type") or "request"
        if not fb and not title:
            return

        lesson = (
            f"Rejected {type_} '{title}'"
            + (f": {fb}" if fb else "")
            + ". Revise future work to address this feedback."
        )[:_MAX_LESSON_CHARS]

        dept_id = department_id or approval.get("department_id")
        self._save_lesson(company_id, lesson, source="approval_rejection", department_id=dept_id)
        log.info(f"Learning captured from rejection: {title[:60]}")

    def capture_workflow_completion(
        self,
        company_id: str,
        run: dict,
        template: dict,
        state: dict,
    ) -> None:
        """Distill completed workflow into durable lessons for the next run."""
        lesson = self._summarize_outcome(run, template, state)
        if not lesson:
            return
        dept_id = run.get("department_id")
        self._memory.save(
            company_id,
            "workflow_outcome",
            title=f"Workflow: {template.get('name') or template.get('slug') or 'run'}",
            content=lesson[:_MAX_OUTCOME_CHARS],
            source="workflow_complete",
            department_id=dept_id,
            permanent=True,
        )
        log.info(f"Workflow outcome saved for company {company_id}")

    # ── Retrieval (prompt injection) ──────────────────────────────────────────

    def get_planner_context(self, company_id: str, department_id: str | None = None) -> str:
        return self._format_block(
            company_id, department_id, header="PAST WORKFLOW LESSONS (honour these when planning)",
        )

    def get_agent_context(
        self, company_id: str, department_id: str | None, query: str = "",
    ) -> str:
        return self._format_block(
            company_id, department_id,
            header="TEAM LEARNINGS (build on these — do not repeat rejected patterns)",
            query=query,
        )

    # ── Internals ─────────────────────────────────────────────────────────────

    def _save_lesson(
        self,
        company_id: str,
        lesson: str,
        *,
        source: str,
        department_id: str | None = None,
    ) -> None:
        self._preferences.add(
            company_id, lesson, kind="learning", source=source,
        )
        self._memory.save(
            company_id,
            "workflow_learning",
            title="Lesson",
            content=lesson,
            source=source,
            department_id=department_id,
            permanent=True,
        )

    def _format_block(
        self,
        company_id: str,
        department_id: str | None,
        *,
        header: str,
        query: str = "",
        limit: int = 8,
    ) -> str:
        lines: list[str] = []
        seen: set[str] = set()

        prefs = self._preferences.get_active(company_id, limit=20)
        for p in prefs:
            if p.get("kind") != "learning":
                continue
            c = (p.get("content") or "").strip()
            if not c or c in seen:
                continue
            seen.add(c)
            lines.append(f"  • {c[:_MAX_LESSON_CHARS]}")
            if len(lines) >= limit:
                break

        durable = self._memory.get_durable_learnings(company_id, department_id, limit=limit)
        if query and len(durable) < limit:
            try:
                extra = self._memory.search(company_id, query, limit=3)
                for r in extra:
                    if r.get("memory_type") in ("workflow_learning", "workflow_outcome"):
                        durable.append(r)
            except Exception:
                pass

        for r in durable:
            c = (r.get("content") or "").strip()
            if not c or c in seen:
                continue
            seen.add(c)
            tag = "outcome" if r.get("memory_type") == "workflow_outcome" else "lesson"
            lines.append(f"  • [{tag}] {c[:_MAX_LESSON_CHARS]}")
            if len(lines) >= limit:
                break

        if not lines:
            return ""
        return f"{header}:\n" + "\n".join(lines)

    def _summarize_outcome(self, run: dict, template: dict, state: dict) -> str | None:
        steps = state.get("steps") or {}
        done_lines: list[str] = []
        for sid, info in steps.items():
            if info.get("status") != "done":
                continue
            label = info.get("role") or info.get("agent") or sid
            text = (info.get("summary") or info.get("output") or "").strip()
            if text:
                done_lines.append(f"{label}: {text[:280]}")

        if not done_lines:
            return None

        inputs = run.get("inputs") or {}
        goal = (inputs.get("goal") or inputs.get("topic") or "").strip()
        wf_name = template.get("name") or template.get("slug") or "workflow"

        user = (
            f"Workflow: {wf_name}\n"
            f"Goal: {goal or 'n/a'}\n"
            f"Inputs: {json.dumps({k: inputs[k] for k in list(inputs)[:6]})}\n\n"
            "Step outputs:\n" + "\n".join(done_lines[-10:])
        )

        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Extract 2-4 durable lessons for future marketing workflows at this company. "
                            "Focus on: what worked, tone/style, channel choices, audience fit, things to repeat "
                            "or avoid. Be specific and actionable. Return plain bullets, one per line, no intro."
                        ),
                    },
                    {"role": "user", "content": user},
                ],
                temperature=0.2,
                max_tokens=280,
            )
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text[:_MAX_OUTCOME_CHARS]
        except Exception as e:
            log.warning(f"workflow outcome LLM summarize failed: {e}")

        return (
            f"Completed '{wf_name}' for goal: {goal[:120]}. "
            f"Key outputs: {'; '.join(done_lines[-3:])}"
        )[:_MAX_OUTCOME_CHARS]
