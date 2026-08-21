"""
Learning loop - capture outcomes and feedback, inject into future runs.

Closes the Mindra-style quality-improvement gap:
  • Approval rejection → durable lesson (preferences + memory)
  • Workflow completed → LLM distills what worked → durable memory
  • Planner + specialists read lessons before acting
  • Capability scores updated on rejection/completion (Gap 1)
  • Rejection lessons saved to specific agent's memory (Gap 2)
  • Repeated-failure pattern detection → escalation flag (Gap 3)
  • Prompt improvement: analyses rejection history → system_prompt suggestions
"""

from __future__ import annotations

import json

from app.core.groq_client import get_groq
from app.repositories.memory_repository import MemoryRepository
from app.repositories.preference_repository import PreferenceRepository
from app.repositories.capability_repository import CapabilityRepository
from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)

#: Imported, not re-typed. This file used to hold its own copy of the model name, and when
#: Groq retired that model the copy went on 404-ing after the shared constant was fixed -
#: which is the whole argument against a second copy of a name that can expire.
from app.agents.ceo.agent import GROQ_MODEL as _GROQ_MODEL

_MAX_LESSON_CHARS = 480
_MAX_OUTCOME_CHARS = 600

# Below this EMA score AND >= _PATTERN_MIN_SAMPLES → repeated-failure pattern detected.
# Math: starting at 5.0 seed with α=0.3 toward 0: after 3 rejections score ≈ 1.7.
_PATTERN_SCORE_THRESHOLD = 2.5
_PATTERN_MIN_SAMPLES = 3

def _fallback_capability_tag(role: str = "") -> str:
    """Last-resort tag when LLM classification is unavailable: the agent's role."""
    return (role or "general").strip().lower().replace(" ", "_")


class LearningService:

    def __init__(self) -> None:
        self._memory = MemoryRepository()
        self._preferences = PreferenceRepository()
        self._capabilities = CapabilityRepository()
        self._agents = AgentRepository()

    # ── Capability tagging (LLM judgment, anchored to tags already in use) ────

    def classify_capability_tags(self, company_id: str, items: list[dict]) -> list[str]:
        """Tag each item {'text','role'} with a fine-grained capability via ONE
        batched LLM call. Existing company tags are provided so the model reuses
        them (scores stay consolidated) and only coins a new snake_case tag when
        nothing fits. Falls back to the role slug per item on any failure -
        never a keyword map."""
        if not items:
            return []
        existing = self._capabilities.tags_for_company(company_id)
        existing_text = ", ".join(existing) if existing else "(none yet)"
        numbered = "\n".join(
            f"{i + 1}. role={it.get('role') or 'unknown'} | work: {(it.get('text') or '')[:280]}"
            for i, it in enumerate(items)
        )
        prompt = (
            "Tag each piece of agent work below with ONE fine-grained capability tag "
            "(finer than the agent's role - e.g. a writer's blog work and ad-copy work "
            "are different capabilities).\n\n"
            f"Tags already in use at this company (STRONGLY prefer reusing one that fits, "
            f"so performance scores stay consolidated): {existing_text}\n\n"
            f"Work items:\n{numbered}\n\n"
            "If no existing tag fits an item, coin a short new snake_case tag (1-2 words). "
            'Return ONLY JSON: {"tags": ["tag_for_item_1", "tag_for_item_2", ...]} '
            "with exactly one tag per item, in order."
        )
        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {"role": "system", "content": "You classify work into capability tags. Return only the JSON."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=30 + 15 * len(items),
                response_format={"type": "json_object"},
            )
            raw = (resp.choices[0].message.content or "").strip()
            tags = json.loads(raw[raw.index("{"): raw.rindex("}") + 1]).get("tags") or []
            out = []
            for i, it in enumerate(items):
                t = str(tags[i]).strip().lower().replace(" ", "_") if i < len(tags) and tags[i] else ""
                out.append(t or _fallback_capability_tag(it.get("role") or ""))
            return out
        except Exception as e:
            log.info(f"capability tag classification failed (falling back to roles): {e}")
            return [_fallback_capability_tag(it.get("role") or "") for it in items]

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

        # The record of what happened. Useful in a history, and it is NOT what should be
        # read back as guidance - it names one recipient and quotes one subject line.
        lesson = (
            f"Rejected {type_} '{title}'"
            + (f": {fb}" if fb else "")
            + ". Revise future work to address this feedback."
        )[:_MAX_LESSON_CHARS]

        # What the feedback actually TEACHES, which is a different sentence and usually
        # no sentence at all. Ten of the log lines above were reaching the system prompt
        # as though they were rules, on every turn: the model cannot follow "Rejected
        # inbound_reply 'Reply to rushil.sehgal@...'" except by being odd about one
        # person. A standing rule has to survive without naming anybody, or not exist.
        rule = None
        if fb:
            try:
                from app.services.memory.rule_extraction import extract_rule

                rule = extract_rule(fb, what=f"a {type_.replace('_', ' ')}")
            except Exception as e:
                log.warning(f"rule extraction skipped: {e}")
        if rule:
            self._preferences.add(company_id, rule, kind="preference",
                                  source="approval_rejection")
            log.info(f"learned a standing rule: {rule[:90]}")

        dept_id = department_id or approval.get("department_id")

        # Resolve the specific agent who produced the rejected work.
        agent_node = self._resolve_agent_from_approval(company_id, approval, dept_id)
        agent_id = (agent_node or {}).get("id")
        agent_role = (agent_node or {}).get("role") or ""

        # Gap 2: Save lesson to dept-level AND agent-specific memory.
        self._save_lesson(
            company_id, lesson, source="approval_rejection",
            department_id=dept_id, agent_id=agent_id,
        )

        # Gap 1: Record capability score hit for the rejection.
        if agent_id:
            tag = self.classify_capability_tags(
                company_id, [{"text": f"{title} {fb}", "role": agent_role}],
            )[0]
            try:
                result = self._capabilities.record_outcome(
                    company_id, agent_id, tag, "rejected", department_id=dept_id,
                )
                # Gap 3: Detect repeated-failure pattern.
                if result:
                    self._detect_repeat_pattern(
                        company_id, agent_id, agent_role, tag,
                        new_score=float(result.get("score") or 5.0),
                        sample_count=int(result.get("sample_count") or 0),
                        dept_id=dept_id,
                    )
            except Exception as e:
                log.warning(f"capability rejection scoring failed: {e}")

        log.info(
            f"Learning captured from rejection: {title[:60]}"
            + (f" agent={agent_id[:8]}" if agent_id else "")
        )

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
        self._score_workflow_steps(company_id, dept_id, state)

    def _score_workflow_steps(
        self, company_id: str, department_id: str | None, state: dict,
    ) -> None:
        """Credit each agent that completed a step with a capability score nudge.
        Best-effort and silent - never disrupts the completion flow."""
        steps = (state or {}).get("steps") or {}
        if not department_id:
            return
        # Collect scoreable steps first, then tag them all in ONE batched LLM call.
        scoreable: list[tuple[str, str]] = []  # (agent_id, role)
        items: list[dict] = []
        for sid, info in steps.items():
            if info.get("status") != "done":
                continue
            role = (info.get("role") or "").strip().lower()
            if not role or role in ("parallel", "approval"):
                continue
            node = self._agents.find_in_department(department_id, role)
            agent_id = (node or {}).get("id")
            if not agent_id:
                continue
            scoreable.append((agent_id, role))
            items.append({"text": info.get("summary") or info.get("output") or "", "role": role})
        if not scoreable:
            return
        tags = self.classify_capability_tags(company_id, items)
        for (agent_id, role), tag in zip(scoreable, tags):
            try:
                self._capabilities.record_outcome(
                    company_id, agent_id, tag, "completed", department_id=department_id,
                )
            except Exception as e:
                log.warning(f"capability scoring skipped for {role}: {e}")

    # ── Retrieval (prompt injection) ──────────────────────────────────────────

    def get_planner_context(self, company_id: str, department_id: str | None = None) -> str:
        return self._format_block(
            company_id, department_id, header="PAST WORKFLOW LESSONS (honour these when planning)",
        )

    def get_agent_context(
        self,
        company_id: str,
        department_id: str | None,
        query: str = "",
        agent_id: str | None = None,
    ) -> str:
        """Return team learnings + this agent's personal lessons (if agent_id given)."""
        team_block = self._format_block(
            company_id, department_id,
            header="TEAM LEARNINGS (build on these - do not repeat rejected patterns)",
            query=query,
        )
        if not agent_id:
            return team_block

        # Personal lessons: rejection feedback tied specifically to this agent (Gap 2 output).
        personal = self._memory.get_agent_memory(company_id, agent_id, limit=5)
        if not personal:
            return team_block

        personal_lines = [
            f"  • {(r.get('content') or '')[:_MAX_LESSON_CHARS]}"
            for r in personal
        ]
        personal_block = (
            "YOUR PERSONAL LESSONS (past mistakes you must not repeat):\n"
            + "\n".join(personal_lines)
        )
        return (team_block + "\n\n" + personal_block).strip() if team_block else personal_block

    # ── Internals ─────────────────────────────────────────────────────────────

    def _save_lesson(
        self,
        company_id: str,
        lesson: str,
        *,
        source: str,
        department_id: str | None = None,
        agent_id: str | None = None,
    ) -> None:
        # Deliberately NOT written to preferences. This text is the record of one
        # rejection - it names the recipient and quotes the subject - and preferences are
        # read into the system prompt on every turn, where a model can only act on it by
        # being strange about one person. The generalisable half is extracted separately
        # and stored as kind="preference"; see `capture_approval_rejection`.
        #
        # Department-level: shared across the whole team, permanent.
        self._memory.save(
            company_id,
            "workflow_learning",
            title="Lesson",
            content=lesson,
            source=source,
            department_id=department_id,
            permanent=True,
        )
        # Gap 2: Agent-scoped copy so the specific agent sees it in their personal context.
        if agent_id:
            self._memory.save(
                company_id,
                "agent_learning",
                title="Personal Rejection Lesson",
                content=lesson,
                source=source,
                department_id=department_id,
                agent_id=agent_id,
            )

    def _resolve_agent_from_approval(
        self, company_id: str, approval: dict, department_id: str | None,
    ) -> dict | None:
        """Find the specific agent who produced the work being rejected."""
        payload = approval.get("payload") or {}
        workflow_run_id = payload.get("workflow_run_id")

        # Workflow rejection: load run state → find last completed worker step → agent
        if workflow_run_id and department_id:
            try:
                from app.repositories.workflow_repository import WorkflowRepository
                run = WorkflowRepository().get_run(workflow_run_id, company_id)
                if run:
                    state = run.get("state") or {}
                    steps = state.get("steps") or {}
                    done_workers = [
                        (sid, info) for sid, info in steps.items()
                        if info.get("status") == "done"
                        and (info.get("role") or "").lower() not in ("approval", "parallel", "")
                    ]
                    if done_workers:
                        _, last_info = done_workers[-1]
                        role = (last_info.get("role") or "").strip()
                        if role:
                            node = self._agents.find_in_department(department_id, role)
                            if node:
                                return node
            except Exception as e:
                log.warning(f"_resolve_agent workflow lookup failed: {e}")

        # Fallback: first non-director agent in department
        if department_id:
            try:
                agents = self._agents.get_by_department(department_id)
                workers = [a for a in agents if "director" not in (a.get("role") or "").lower()]
                return workers[0] if workers else (agents[0] if agents else None)
            except Exception as e:
                log.warning(f"_resolve_agent dept fallback failed: {e}")

        return None

    def _detect_repeat_pattern(
        self,
        company_id: str,
        agent_id: str,
        agent_role: str,
        capability_tag: str,
        new_score: float,
        sample_count: int,
        *,
        dept_id: str | None = None,
    ) -> None:
        """Gap 3: Flag an agent when they repeatedly fail the same capability type."""
        if new_score > _PATTERN_SCORE_THRESHOLD or sample_count < _PATTERN_MIN_SAMPLES:
            return

        flag = (
            f"REPEATED FAILURE: Agent '{agent_role}' has been rejected "
            f"{sample_count}+ times on '{capability_tag}' tasks "
            f"(capability score fell to {new_score:.1f}/10). "
            "Action needed: review system_prompt, provide examples, "
            "or reassign. Call suggest_prompt_improvement() for AI-generated fixes."
        )
        self._memory.save(
            company_id,
            "agent_escalation",
            title=f"Repeated failure: {agent_role} on {capability_tag}",
            content=flag,
            source="pattern_detection",
            department_id=dept_id,
            agent_id=agent_id,
            permanent=True,
        )
        log.warning(
            f"[pattern] {agent_role} rejected {sample_count}x on '{capability_tag}' "
            f"score={new_score:.1f} - escalation saved"
        )

    # ── Prompt improvement ────────────────────────────────────────────────────

    def suggest_prompt_improvement(
        self,
        company_id: str,
        agent_id: str,
        *,
        department_id: str | None = None,
    ) -> dict | None:
        """
        Analyse an agent's personal rejection lessons + capability scores,
        then generate specific improvements to their system_prompt.
        Saves the suggestion as a durable memory for human review.
        Returns the suggestion dict, or None if insufficient data.
        """
        lessons = self._memory.get_agent_memory(company_id, agent_id, limit=12)
        rejection_lessons = [
            r.get("content", "") for r in lessons
            if "rejected" in (r.get("content") or "").lower()
        ]
        if len(rejection_lessons) < 2:
            log.info(f"suggest_prompt_improvement: insufficient data for {agent_id[:8]}")
            return None

        node = self._agents.get_node(agent_id)
        if not node:
            return None
        current_prompt = (node.get("system_prompt") or "").strip()
        agent_role = node.get("role") or "unknown"
        agent_name = node.get("name") or agent_role

        scores = self._capabilities.for_agent(agent_id)
        scores_text = "; ".join(
            f"{s['capability_tag']}={s['score']:.1f}/10" for s in scores[:5]
        ) if scores else "no data"

        user_msg = (
            f"Agent: {agent_name} (role: {agent_role})\n"
            f"Capability scores: {scores_text}\n\n"
            f"Current system prompt:\n{current_prompt[:800]}\n\n"
            f"Recent rejection lessons ({len(rejection_lessons)}):\n"
            + "\n".join(f"  • {l[:200]}" for l in rejection_lessons[:8])
            + "\n\nWrite 3-5 SPECIFIC, actionable improvements to the system prompt above "
            "that would prevent these rejections. Quote the exact phrase to change/add "
            "and explain why. Return plain bullets, no intro."
        )

        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are an AI prompt engineer. Suggest precise improvements to "
                            "an agent's system prompt based on its failure patterns. "
                            "Be specific - quote the exact additions or rewrites needed."
                        ),
                    },
                    {"role": "user", "content": user_msg},
                ],
                temperature=0.2,
                max_tokens=400,
            )
            suggestion_text = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"suggest_prompt_improvement LLM failed: {e}")
            return None

        if not suggestion_text:
            return None

        content = (
            f"Agent: {agent_name} | Role: {agent_role} | "
            f"Based on {len(rejection_lessons)} rejections\n\n"
            f"Suggested improvements:\n{suggestion_text}"
        )
        saved = self._memory.save(
            company_id,
            "prompt_improvement",
            title=f"Prompt improvement for {agent_name}",
            content=content[:_MAX_OUTCOME_CHARS],
            source="prompt_analysis",
            department_id=department_id,
            agent_id=agent_id,
            permanent=True,
        )
        log.info(f"Prompt improvement suggestion saved for {agent_name}")
        return {
            "agent_id": agent_id,
            "agent_name": agent_name,
            "suggestion": suggestion_text,
            "rejection_count": len(rejection_lessons),
            "memory_id": (saved or {}).get("id"),
        }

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
