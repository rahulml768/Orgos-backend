"""Dynamic work distribution - decide who does a hand-off / bulk task.

No magic markers or keyword maps: the planner reads the department's ACTUAL
live workforce (real invited people + AI agent personas) plus the task and the
prior workflow context, and reasons over them with the LLM to decide who does
what. Falls back to "leave it for a human to pick" whenever it can't decide,
so a workflow is never blocked by a bad or missing decision.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.core.logger import get_logger

log = get_logger(__name__)

# Guardrail, not business logic: an LLM can hallucinate absurd durations, so a
# single hand-off step's estimate is bounded to a sane window.
_MIN_ESTIMATE_MINUTES = 15
_MAX_ESTIMATE_MINUTES = 480


@dataclass
class Allocation:
    kind: str            # 'ai' | 'human'
    count: int
    name: str
    node: dict | None = None       # resolved AI agent node (kind == 'ai')
    user_id: str | None = None     # resolved real user id (kind == 'human')


@dataclass
class WorkPlan:
    allocations: list[Allocation] = field(default_factory=list)
    estimated_minutes: int | None = None

    @property
    def humans(self) -> list[Allocation]:
        return [a for a in self.allocations if a.kind == "human"]

    @property
    def ai(self) -> list[Allocation]:
        return [a for a in self.allocations if a.kind == "ai"]


class WorkDistributionPlanner:

    def __init__(self, agents_repo=None, authorities_repo=None):
        # Lazy imports keep this module import-light and easy to stub in tests.
        if agents_repo is None:
            from app.repositories.agent_repository import AgentRepository
            agents_repo = AgentRepository()
        if authorities_repo is None:
            from app.repositories.department_authority_repository import (
                DepartmentAuthorityRepository,
            )
            authorities_repo = DepartmentAuthorityRepository()
        self._agents = agents_repo
        self._authorities = authorities_repo

    def _real_people(self, company_id: str, department_id: str) -> list[dict]:
        """Live roster of real invited humans in this department, with what each is
        already carrying - a roster of bare names gives the model no way to spread work,
        so on a large team it keeps picking the same person while others sit idle."""
        try:
            from app.repositories.task_repository import TaskRepository
            load = TaskRepository().open_task_counts_by_assignee(company_id)
        except Exception:
            load = {}

        people = []
        for r in self._authorities.list_for_company(company_id):
            if str(r.get("department_id")) != str(department_id):
                continue
            name = f"{r.get('first_name') or ''} {r.get('last_name') or ''}".strip()
            if not name or not r.get("user_id"):
                continue
            people.append({
                "user_id": r["user_id"],
                "name": name,
                "role": (r.get("department_role") or "").replace("_", " ").strip(),
                "open_tasks": load.get(r["user_id"], 0),
            })
        return people

    def _ai_agents(self, department_id: str) -> list[dict]:
        """Live roster of AI agent personas in this department."""
        agents = []
        for n in self._agents.get_by_department(department_id):
            name = n.get("name") or n.get("role")
            if name:
                agents.append({"node": n, "name": name, "role": n.get("role")})
        return agents

    def plan(
        self,
        company_id: str,
        department_id: str,
        task_text: str,
        context: str,
        *,
        allow_ai: bool,
        total_units: int | None = None,
    ) -> WorkPlan:
        """Decide how to distribute `task_text`. `allow_ai=False` restricts the
        choice to real people (a manual hand-off step); `allow_ai=True` lets the
        work be split across AI agents and real people (bulk divisible work)."""
        people = self._real_people(company_id, department_id)
        agents = self._ai_agents(department_id) if allow_ai else []

        if not people and not agents:
            return WorkPlan()

        try:
            decision = self._llm_allocate(
                task_text, context, people, agents,
                allow_ai=allow_ai, total_units=total_units,
            )
        except Exception as e:
            log.warning(f"work distribution LLM failed: {e}")
            return WorkPlan()

        return self._resolve(decision, people, agents)

    # ── LLM decision ──────────────────────────────────────────────────────────

    def _llm_allocate(
        self, task_text, context, people, agents, *, allow_ai, total_units,
    ) -> dict:
        people_desc = "\n".join(
            f"- {p['name']} (real person"
            + (f", {p['role']}" if p.get("role") else "")
            + f", currently has {p.get('open_tasks', 0)} open task"
            + ("s" if p.get("open_tasks", 0) != 1 else "")
            + ")"
            for p in people
        ) or "  (none)"
        agents_desc = (
            "\n".join(f"- {a['name']} (AI agent, role: {a['role']})" for a in agents)
            or "  (none)"
        )
        units_line = f"\nTotal units of work to divide: {total_units}." if total_units else ""
        ai_rule = (
            "You MAY split the work across AI agents and/or real people. Prefer AI "
            "agents for routine, scalable production; involve a real person where "
            "human judgment, physical presence, relationships, or final accountability "
            "matters."
            if allow_ai else
            "Between people who could both do it well, give it to the one carrying "
            "less - a queue on one person is the whole team's delay. Skill fit still "
            "wins over an even split; balance only breaks the tie.\n"
            "This step must be handled by a REAL PERSON (no AI). Choose exactly the "
            "single most suitable person."
        )
        system = (
            "You assign work to a team. Decide who does how much based on the task, "
            "the prior context, and the ACTUAL available workers below - reason about "
            "fit, do not invent names.\n"
            f"{ai_rule}\n"
            "Also estimate how long the human portion realistically takes.\n"
            "Return ONLY JSON: {\"allocations\": [{\"worker\": <exact name>, "
            "\"type\": \"ai\"|\"human\", \"count\": <int>=1>}], "
            "\"estimated_minutes\": <int>}.\n"
            f"AI agents:\n{agents_desc}\n"
            f"Real people:\n{people_desc}"
        )
        user = f"Task:\n{task_text}{units_line}\n\nPrior context:\n{(context or '')[:2000]}"

        # Cross-provider llm() (configured LLM_PROVIDER primary, Groq fallback) so
        # a single provider's rate limit can't silently kill task assignment.
        from app.agents.base import llm
        resp = llm(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            None,
            0.15,
            max_tokens=400,
        )
        raw = (resp.choices[0].message.content or "").strip()
        raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}

    # ── Resolve LLM names back to concrete workers ────────────────────────────

    def _resolve(self, decision: dict, people, agents) -> WorkPlan:
        people_by_name = {p["name"].lower(): p for p in people}
        agents_by_name = {a["name"].lower(): a for a in agents}
        # Also allow matching an AI agent by its role (e.g. "content_writer").
        agents_by_role = {(a["role"] or "").lower(): a for a in agents if a.get("role")}

        allocations: list[Allocation] = []
        for raw in decision.get("allocations") or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("worker") or "").strip()
            key = name.lower()
            try:
                count = max(1, int(raw.get("count") or 1))
            except (TypeError, ValueError):
                count = 1
            wtype = str(raw.get("type") or "").lower()

            if wtype != "ai" and key in people_by_name:
                p = people_by_name[key]
                allocations.append(Allocation("human", count, p["name"], user_id=p["user_id"]))
            elif key in agents_by_name:
                a = agents_by_name[key]
                allocations.append(Allocation("ai", count, a["name"], node=a["node"]))
            elif key in agents_by_role:
                a = agents_by_role[key]
                allocations.append(Allocation("ai", count, a["name"], node=a["node"]))
            elif key in people_by_name:
                p = people_by_name[key]
                allocations.append(Allocation("human", count, p["name"], user_id=p["user_id"]))
            else:
                log.warning(f"work distribution: unknown worker '{name}' - skipped")

        minutes = None
        try:
            m = int(decision.get("estimated_minutes"))
            minutes = max(_MIN_ESTIMATE_MINUTES, min(_MAX_ESTIMATE_MINUTES, m))
        except (TypeError, ValueError):
            minutes = None

        return WorkPlan(allocations=allocations, estimated_minutes=minutes)
