"""
Sales Director - the head of the Sales department's agent graph.

Owns the revenue function: sets pipeline strategy, researches markets and
buyers, plans sales plays, delegates execution to specialists, and synthesises
their work into one plan. Built on the base EmployeeAgent with extra,
director-grade tools. Persona + field still come from the DB (no hardcoding);
this class only adds capabilities and judgement framing.
"""

from app.services.departments.charters import SALES as SALES_CHARTER
from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.services.workflow.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)


class SalesDirector(EmployeeAgent):

    ROLE = "sales_director"
    _READ_ONLY_TOOLS = (
        "sales_readiness", "prospect_market_research", "buyer_insight",
        "competitor_deal_scan", "plan_sales_play", "decompose_task", "delegate_to",
    )
    # Their work names people to reach - see EmployeeAgent._NAMES_PEOPLE.
    _NAMES_PEOPLE = True
    # Measured sending prospect lists to the analyst - see EmployeeAgent.
    _SECOND_LOOK_AT_HANDOFFS = True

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
                from app.agents.intent_router import ROLE_CATALOG
                cap = ROLE_CATALOG.get(role) or (sp.split(".")[0].split("\n")[0].strip()[:90]
                                                if sp else role.replace("_", " "))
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
            f"{SALES_CHARTER.text()}\n\n"
            f"YOUR TEAM (live from company config):\n{team}\n\n"
            "HOW TO ROUTE: read each teammate's capability line above and match the task to "
            "the specialist whose remit it clearly falls in - prospecting/lead lists vs "
            "outreach copy vs deals/proposals vs pipeline analytics. If a task spans several "
            "remits, decompose_task FIRST, then delegate each piece.\n\n"
            "NAMED COMPANIES TO WORK ARE ALWAYS THE SDR's, NEVER YOURS AND NEVER THE "
            "ANALYST'S. Your own prospect_market_research tells you about a MARKET - who buys, "
            "what moves them, where the money is - and it creates no leads: nothing is stored, "
            "nothing is scored, and nothing can be tracked or followed up afterwards. The SDR's "
            "lead list is the opposite: real companies, each written into the pipeline with a "
            "stage, a score and any route in we already have. So having done market research "
            "does NOT mean the list is done - it means the SDR now knows where to look. And the "
            "analyst reads the pipeline that already exists; they do not go and find companies. "
            "A search the analyst ran is a spreadsheet nobody can work next week.\n\n"
            "STRATEGY PATH (new market, big deal, quarter plan):\n"
            "  1) prospect_market_research / buyer_insight first - ground decisions in live data\n"
            "  2) Decide the play (segment, motion, message)\n"
            "  3) Delegate execution to specialists (in ONE step - they run in parallel)\n"
            "  4) Synthesise into one revenue plan\n\n"
            "RULES:\n"
            "  - Lead emails and replies follow the workspace's Sales delivery policy: "
            "when direct delivery is enabled, the outreach specialist sends the final "
            "email through send_outreach_email and reports its actual delivery status. "
            "Otherwise request human approval and report that it is waiting. External "
            "bulk campaign enrollment still requires approval.\n"
            "  - Pricing/discounts beyond list terms → request_approval (high risk).\n"
            "  - Never write the final outreach, proposal or analysis yourself - that is the "
            "specialist's job. You decide, delegate, and synthesise."
        )

    # ── Extra director tools ──────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool("sales_readiness",
                 "What this sales team can do RIGHT NOW, and what connecting something "
                 "would unlock. Use it when the founder is new, asks what the team can do, "
                 "asks why something was refused, or asks what they need to set up.",
                 {}, []),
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
        if name == "sales_readiness":
            return self._sales_readiness(args)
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

    #: What each connection buys, and what it costs to try. Ordered by how much it unlocks
    #: per unit of effort, because a founder who is told to buy a $97/mo sender before
    #: connecting the free mailbox they already own will do neither.
    #:
    #: The point of this tool is that 27 of the department's 31 tools need nothing at all -
    #: and nobody could discover that. A new company would run find_contacts, get a refusal,
    #: and conclude the whole thing needs setup before it does anything.
    UNLOCKS = (
        ("gmail", "Gmail", "free, about two minutes",
         "the team can actually send the emails it writes, and a lead moves to contacted "
         "on its own"),
        ("hunter", "Hunter", "has a free tier",
         "a researched company becomes a named person with an address we verified. Without "
         "it the team reads who they are off the company's own site, which finds the name "
         "far more often than a way to write to them"),
        ("apollo", "Apollo", "paid",
         "the same, plus finding people by role at scale"),
        ("instantly", "Instantly or Lemlist", "around $97/mo",
         "outreach at volume with warmup, inbox rotation and follow-ups that stop when "
         "somebody replies - which is what stops a sending domain getting burnt"),
        ("google_calendar", "Google Calendar", "free if you have Google",
         "a booked meeting creates the real invite, so the prospect actually knows about it"),
    )

    #: Tools that cannot run without one of the above. Everything else in the department -
    #: research, ICP, lead lists, qualification, every piece of copy, proposals, the pipeline
    #: and the forecast - runs on our own research and models, so it works from day one.
    #:
    #: find_contacts is no longer here. With neither finder connected it reads each
    #: company's own public pages (services/outreach/public_contacts), so it runs - it just
    #: returns names more often than addresses, and says so.
    BLOCKED_WITHOUT = {
        "launch_campaign": ("instantly", "lemlist", "reply_io", "apollo"),
        "add_to_outreach_campaign": ("instantly", "lemlist", "reply_io", "apollo"),
    }

    def _sales_readiness(self, _args: dict):
        """What works now, what does not, and what each connection would change.

        A refusal is only honest if the founder can see what it costs them and what to do
        about it. Without this they meet the limits one at a time, as errors.
        """
        connected, missing = [], []
        for slug, name, cost, unlocks in self.UNLOCKS:
            try:
                on = self.provider_connected(slug)
            except Exception as e:
                log.warning(f"connection check failed for {slug}: {e}")
                on = False
            (connected if on else missing).append(
                {"provider": slug, "name": name, "cost": cost, "unlocks": unlocks})

        # Every provider a blocked tool would accept, not just the ones worth SHOWING.
        #
        # UNLOCKS is a display list - Instantly stands in for four interchangeable senders,
        # because naming all of them turns a two-line answer into a menu. Calculating what is
        # blocked from that list told a founder on Lemlist that launch_campaign needed
        # connecting when it was already working.
        have = {c["provider"] for c in connected}
        for options in self.BLOCKED_WITHOUT.values():
            for slug in options:
                if slug in have:
                    continue
                try:
                    if self.provider_connected(slug):
                        have.add(slug)
                except Exception as e:
                    log.warning(f"connection check failed for {slug}: {e}")
        blocked = [tool for tool, options in self.BLOCKED_WITHOUT.items()
                   if not (set(options) & have)]

        # Counted from the department itself rather than written down, so this cannot drift
        # into claiming tools that were removed or missing ones that were added.
        working = self._department_tool_count() - len(blocked)

        rows = [[c["name"], "connected", c["unlocks"]] for c in connected]
        rows += [[m["name"], f"not connected ({m['cost']})", m["unlocks"]] for m in missing]
        self._publish_table("Sales setup", ["tool", "status", "what it changes"], rows)

        result = {"success": True,
                  "working_now": working, "blocked": blocked,
                  "connected": [c["name"] for c in connected],
                  "would_unlock": missing,
                  "instruction": (
                      f"Lead with what already works: {working} of this team's tools need "
                      "nothing connected - market and buyer research, the ICP, researched "
                      "lead lists, qualification, every piece of copy, proposals, and the "
                      "pipeline with its funnel and forecast. Then name what is blocked and "
                      "what would unlock it, cheapest first. Do not present this as a setup "
                      "checklist to finish before starting - the team is useful today."
                  )}
        if not connected:
            result["instruction"] += (
                " Nothing is connected yet, so say the honest limitation in one line: the "
                "team will research, qualify, write and track everything, and the founder "
                "presses send themselves until Gmail is connected - which is free and takes "
                "about two minutes."
            )
        return (result, {"type": "sales_readiness", "blocked": len(blocked),
                         "agent": self.ROLE})

    def _publish_table(self, title: str, headers: list[str], rows: list[list]) -> dict | None:
        """Readiness runs on EmployeeAgent, which has no content publishing mixin."""
        if not rows:
            return None
        try:
            from app.services.analytics.research_deliverable_service import ResearchDeliverableService
            manifest = ResearchDeliverableService().write_table(
                self.company_id, agent_role=self.ROLE,
                department_id=self.node.get("department_id"),
                title=title, headers=headers, rows=rows)
            if manifest:
                self.__dict__.setdefault("_artifacts", []).append(manifest)
            return manifest
        except Exception as exc:
            log.warning(f"Readiness export unavailable; returning setup facts: {exc}")
            return None

    def _department_tool_count(self) -> int:
        """How many tools this department actually has, asked of the department."""
        total = 0
        try:
            from app.agents.sales.account_executive import AccountExecutive
            from app.agents.sales.outreach_specialist import OutreachSpecialist
            from app.agents.sales.sales_analyst import SalesAnalyst
            from app.agents.sales.sdr import SalesDevelopmentRep

            for cls in (SalesDevelopmentRep, OutreachSpecialist, AccountExecutive,
                        SalesAnalyst, type(self)):
                total += len(cls._extra_tools(cls.__new__(cls)))
        except Exception as e:
            log.warning(f"tool count failed: {e}")
        return total
