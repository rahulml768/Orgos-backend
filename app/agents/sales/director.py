"""
Sales Director - the head of the Sales department's agent graph.

Owns the revenue function: sets pipeline strategy, researches markets and
buyers, plans sales plays, delegates execution to specialists, and synthesises
their work into one plan. Built on the base EmployeeAgent with extra,
director-grade tools. Persona + field still come from the DB (no hardcoding);
this class only adds capabilities and judgement framing.
"""

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.services.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)


class SalesDirector(EmployeeAgent):

    ROLE = "sales_director"

    # ── Dynamic team brief ────────────────────────────────────────────────────

    def _build_team_brief(self) -> str:
        """Build team description from actual DB agents - never hardcoded."""
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            lines = []
            for a in agents:
                role = (a.get("role") or "").lower()
                if not role or "director" in role:
                    continue
                name = a.get("name") or role.replace("_", " ").title()
                sp = (a.get("system_prompt") or "").strip()
                cap = sp.split(".")[0].split("\n")[0].strip()[:90] if sp else role.replace("_", " ")
                lines.append(f"  - {name} [{role}]: {cap}")
            return "\n".join(lines) if lines else "  - (no specialists installed yet)"
        except Exception as e:
            log.warning(f"_build_team_brief failed: {e}")
            return "  - (team unavailable)"

    def _role_brief(self) -> str:
        team = self._build_team_brief()
        return (
            "AS SALES DIRECTOR you think in pipeline stages, conversion rates, deal velocity "
            "and revenue targets. Your job is orchestration - never produce the deliverable "
            "yourself, always delegate to the right specialist.\n\n"
            f"YOUR TEAM (live from company config):\n{team}\n\n"
            "HOW TO ROUTE: read each teammate's capability line above and match the task to "
            "the specialist whose remit it clearly falls in - prospecting/lead lists vs "
            "outreach copy vs deals/proposals vs pipeline analytics. If a task spans several "
            "remits, decompose_task FIRST, then delegate each piece.\n\n"
            "STRATEGY PATH (new market, big deal, quarter plan):\n"
            "  1) prospect_market_research / buyer_insight first - ground decisions in live data\n"
            "  2) Decide the play (segment, motion, message)\n"
            "  3) Delegate execution to specialists (in ONE step - they run in parallel)\n"
            "  4) Synthesise into one revenue plan\n\n"
            "RULES:\n"
            "  - Outbound emails NEVER send directly → sequences are drafts until a human "
            "approves (request_approval for anything that touches a real prospect).\n"
            "  - Pricing/discounts beyond list terms → request_approval (high risk).\n"
            "  - Never write the final outreach, proposal or analysis yourself - that is the "
            "specialist's job. You decide, delegate, and synthesise."
        )

    # ── Extra director tools ──────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool("prospect_market_research",
                 "Research a market/segment from multiple angles at once. Pass 2-5 specific "
                 "questions; returns synthesised live findings. Use before choosing a target "
                 "segment or sales motion.",
                 {"market": {"type": "string"},
                  "questions": {"type": "array", "items": {"type": "string"}}},
                 ["market", "questions"]),
            tool("buyer_insight",
                 "Research a buyer persona: who signs, who influences, what pain drives urgency, "
                 "what objections come up, where they gather.",
                 {"buyer": {"type": "string", "description": "e.g. 'CTOs at Series-A fintechs in India'"}},
                 ["buyer"]),
            tool("competitor_deal_scan",
                 "Scan named competitors for pricing, packaging and how they sell (motion, "
                 "channels, claims) - so we position and counter in live deals.",
                 {"competitors": {"type": "array", "items": {"type": "string"}}},
                 ["competitors"]),
            tool("plan_sales_play",
                 "Produce a structured sales play (no sending). Segment, entry message, "
                 "multi-touch motion, owner per step, and the primary KPI.",
                 {"objective": {"type": "string"},
                  "segment": {"type": "string"},
                  "motion": {"type": "string", "description": "e.g. outbound, inbound follow-up, expansion, win-back"},
                  "target": {"type": "string", "description": "Revenue/meetings target as text"}},
                 ["objective"]),
            tool("decompose_task",
                 "Break a complex or unfamiliar task (enterprise pursuit, new-market entry, "
                 "channel partnership, event-based selling, etc.) into concrete sub-tasks and "
                 "map each to the best available team member. Call this BEFORE delegating when "
                 "the task is multi-step or doesn't obviously belong to a single specialist.",
                 {"task": {"type": "string",
                           "description": "The full task description to decompose"}},
                 ["task"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "prospect_market_research":
            return self._prospect_market_research(args)
        if name == "buyer_insight":
            return self._buyer_insight(args)
        if name == "competitor_deal_scan":
            return self._competitor_deal_scan(args)
        if name == "plan_sales_play":
            return self._plan_sales_play(args)
        if name == "decompose_task":
            return self._decompose_task(args)
        return None

    # ── Tool implementations (real research, then synthesise) ─────────────────

    def _prospect_market_research(self, args: dict):
        market = (args.get("market") or "").strip()
        questions = args.get("questions") or []
        if not market and not questions:
            return {"error": "market or questions required"}, {"type": "error", "tool": "prospect_market_research"}
        queries = [market + " " + q for q in questions] if market else list(questions)
        findings = self.web_research(queries or [market])
        synthesis = self._synthesise(
            f"Sales market research on '{market}'. Summarise into decision-ready bullets a "
            f"sales leader can act on - market size signals, buying triggers, who's spending, "
            f"named segments worth targeting (numbers where available):\n\n{findings}")
        return ({"market": market, "findings": synthesis},
                {"type": "market_researched", "topic": market, "agent": self.ROLE})

    def _buyer_insight(self, args: dict):
        buyer = (args.get("buyer") or "").strip()
        if not buyer:
            return {"error": "buyer required"}, {"type": "error", "tool": "buyer_insight"}
        findings = self.web_research([
            f"{buyer} buying process decision makers",
            f"{buyer} pain points priorities budget",
            f"how to sell to {buyer} objections",
        ])
        synthesis = self._synthesise(
            f"Buyer insight for '{buyer}'. Give: who signs vs who influences, the pain that "
            f"creates urgency, top objections we'll hit, and the opening angle that lands:\n\n{findings}")
        return ({"buyer": buyer, "insight": synthesis},
                {"type": "audience_researched", "audience": buyer, "agent": self.ROLE})

    def _competitor_deal_scan(self, args: dict):
        comps = args.get("competitors") or []
        if not comps:
            return {"error": "competitors required"}, {"type": "error", "tool": "competitor_deal_scan"}
        queries = [f"{c} pricing packaging sales model 2026" for c in comps[:5]]
        findings = self.web_research(queries)
        synthesis = self._synthesise(
            "Competitor deal scan. For each competitor give: pricing/packaging as known, how "
            "they sell (motion/channel), their strongest claim, and the counter we use in a "
            f"live deal:\n\n{findings}")
        return ({"competitors": comps, "analysis": synthesis},
                {"type": "competitor_scanned", "competitors": comps, "agent": self.ROLE})

    def _plan_sales_play(self, args: dict):
        objective = (args.get("objective") or "").strip()
        segment = args.get("segment") or "the target segment"
        motion = args.get("motion") or "best-fit motion"
        target = args.get("target")
        play = self._synthesise(
            f"Write a tight sales play.\nObjective: {objective}\nSegment: {segment}\n"
            f"Motion: {motion}\nTarget: {target}\n"
            "Include: entry message/angle, multi-touch cadence outline (channels + spacing), "
            "who on the team owns each step, exit criteria (when to stop/recycle a lead), and "
            "the primary KPI. Be concrete.")
        return ({"objective": objective, "play": play},
                {"type": "campaign_planned", "objective": objective, "agent": self.ROLE})

    def _decompose_task(self, args: dict):
        task = (args.get("task") or "").strip()
        if not task:
            return ({"error": "task is required"},
                    {"type": "error", "tool": "decompose_task"})

        # Build live team list from DB so decomposition uses actual available agents.
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            team = [
                {
                    "role": a.get("role", ""),
                    "name": a.get("name", ""),
                    "capability": (a.get("system_prompt") or "").split(".")[0].split("\n")[0].strip()[:120],
                }
                for a in agents
                if a.get("role") and "director" not in (a.get("role") or "").lower()
            ]
        except Exception as e:
            log.warning(f"decompose_task team load failed: {e}")
            team = []

        team_text = "\n".join(
            f"  - {t['role']} ({t['name']}): {t['capability']}" for t in team
        ) or "  - (no specialists available)"

        prompt = (
            "You are a sales director. Break the task below into the minimum set of "
            "concrete sub-tasks needed, then assign each to the BEST available team member.\n\n"
            f"Task: {task}\n\n"
            f"Available team members:\n{team_text}\n\n"
            "Rules:\n"
            "  - Each sub-task must map to exactly ONE team member's role slug.\n"
            "  - Use only roles from the list above - do NOT invent new roles.\n"
            "  - Order sub-tasks by dependency (research before outreach, outreach before close).\n"
            'Return ONLY JSON: {"subtasks": [{"role": str, "task": str}]}'
        )
        plan = self._synthesise(prompt)
        return ({"task": task, "decomposition": plan,
                 "instruction": "Now delegate each sub-task to its assigned role via delegate_to."},
                {"type": "task_decomposed", "task": task[:100], "agent": self.ROLE})

    def _synthesise(self, instruction: str) -> str:
        try:
            resp = llm(
                [{"role": "system", "content": "You are a sharp revenue strategist. Be concise and concrete."},
                 {"role": "user", "content": instruction}],
                None, GROQ_TEMPERATURE_CHAT)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"synthesise failed: {e}")
            return ""

    # ── High-risk actions go through approvals ────────────────────────────────

    def request_send_approval(self, title: str, payload: dict) -> dict | None:
        """Create a human approval before anything touches a real prospect."""
        return ApprovalService().request_approval(
            company_id=self.company_id,
            title=title,
            type="workflow_gate",
            payload=payload,
            department_id=self.node.get("department_id"),
            risk_level="high",
            created_by=self.node.get("name"),
        )
