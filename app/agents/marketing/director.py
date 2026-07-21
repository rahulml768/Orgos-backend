"""
Marketing Director — the head of the Marketing department's agent graph.

Owns the marketing function: sets strategy, runs market/competitor research,
defines campaign briefs, delegates execution to specialists, and synthesises
their work into a single plan. Built on the base EmployeeAgent with extra,
director-grade tools. Persona + field still come from the DB (no hardcoding);
this class only adds capabilities and judgement framing.
"""

import json

from app.agents.base import EmployeeAgent, tool, llm, _consolidate_by_role, GROQ_TEMPERATURE_CHAT
from app.services.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)


class MarketingDirector(EmployeeAgent):

    ROLE = "marketing_director"

    # ── Role framing ──────────────────────────────────────────────────────────

    # ── Dynamic team brief ────────────────────────────────────────────────────

    def _build_team_brief(self) -> str:
        """Build team description from actual DB agents — never hardcoded."""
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
            "AS MARKETING DIRECTOR you think in funnels, audiences, channels and ROI. "
            "Your job is orchestration — never write content yourself, always delegate.\n\n"
            f"YOUR TEAM (live from company config):\n{team}\n\n"
            "STEP 1 — COUNT THE DELIVERABLES the user asked for.\n"
            "  A deliverable is a distinct artefact: copy, images, a schedule, a landing page,\n"
            "  an email, a keyword plan. 'A LinkedIn post with images' is TWO (copy + visuals).\n"
            "  'Write a blog' is ONE.\n\n"
            "  TWO OR MORE deliverables, OR the task is unfamiliar/multi-step (webinar, podcast,\n"
            "  product launch, event) → you MUST call decompose_task FIRST. Do not delegate\n"
            "  anything before decompose_task returns. Then issue ALL delegations from its plan\n"
            "  together in ONE step.\n\n"
            "  EXACTLY ONE deliverable → skip decompose_task and use the FAST PATH below.\n\n"
            "FAST PATH — single-deliverable requests only:\n"
            "  blog/article/long-form copy → content_writer\n"
            "  images/graphics/visuals/carousel → creative_designer\n"
            "  email/newsletter/drip → email_ops or email_marketing_manager\n"
            "  SEO/keywords/meta → seo_specialist\n"
            "  a post for a NAMED platform (LinkedIn/Instagram/X/Facebook/TikTok) →\n"
            "    content_writer AND social_media_manager together. Blake drafts the copy;\n"
            "    Quinn adapts it to that platform (hook, length, hashtags, format) and\n"
            "    queues it. A platform post is NOT done until Quinn has shaped it.\n"
            "  scheduling/publishing/posting calendar → social_media_manager\n\n"
            "STRATEGY PATH (campaigns, ads, budget):\n"
            "  1) market_research / competitor_scan first\n"
            "  2) Decide channel mix\n"
            "  3) Delegate to specialists\n"
            "  4) Synthesise into one plan\n\n"
            "RULES:\n"
            "  - If the user asks for images/graphics/visuals in ANY form, creative_designer\n"
            "    MUST be one of your delegations. Never let a copy specialist stand in for it.\n"
            "  - Delegate to each specialist AT MOST ONCE per request. If their output looks\n"
            "    incomplete, that is a synthesis problem for you to solve — not a reason to\n"
            "    re-delegate to the same person.\n"
            "  - Paid ads NEVER launch directly → use launch_ads_campaign (creates approval).\n"
            "  - Never write the final content yourself — that is the specialist's job.\n\n"
            "WHEN YOU HAND BACK — what a director owes that a specialist cannot give:\n"
            "  Your specialists already delivered their artefacts, and those are shown to the\n"
            "  founder in full alongside your reply. Repeating their copy back is not a summary,\n"
            "  it is duplication — the founder then reads the same post twice and cannot tell\n"
            "  what you actually decided.\n"
            "  Your hand-back is the judgement layer over their work. Cover, in this order:\n"
            "    1. What was produced and by whom — one line each, naming the person.\n"
            "    2. Your call: what goes out first, on which channel, and why that order. If the\n"
            "       specialists' outputs disagree or overlap, resolve it here — that is your job.\n"
            "    3. What is missing or weak, stated plainly, including anything a specialist\n"
            "       could not do because a tool is not connected or an input is unknown.\n"
            "    4. The single decision you need from the founder before this moves. If none,\n"
            "       say it is ready to publish and stop.\n"
            "  Keep it short. A founder should be able to act on your hand-back without opening\n"
            "  a single attachment. Never invent a number, a date or a result to fill a section —\n"
            "  an honest 'not measured yet' is the correct content for a gap.\n"
            "  Do not re-export your team's files under your own name. The specialist who made\n"
            "  the artefact owns it; a second copy from you just makes the founder choose."
        )

    # ── Extra director tools ──────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool("market_research",
                 "Research a market/topic from multiple angles at once. Pass 2-5 specific questions; "
                 "returns synthesised live findings. Use before making channel/budget decisions.",
                 {"topic": {"type": "string"},
                  "questions": {"type": "array", "items": {"type": "string"}}},
                 ["topic", "questions"]),
            tool("competitor_scan",
                 "Scan named competitors for their positioning, channels and recent marketing moves.",
                 {"competitors": {"type": "array", "items": {"type": "string"}}},
                 ["competitors"]),
            tool("audience_insight",
                 "Research a target audience: who they are, where they spend attention, what messaging resonates.",
                 {"audience": {"type": "string"}},
                 ["audience"]),
            tool("plan_campaign",
                 "Produce a structured campaign brief (no spend). Use to design a campaign before launching.",
                 {"objective": {"type": "string"}, "audience": {"type": "string"},
                  "channels": {"type": "array", "items": {"type": "string"}},
                  "budget": {"type": "string", "description": "Budget amount as text, e.g. '75000' or 'Rs 75,000'"}},
                 ["objective"]),
            tool("launch_ads_campaign",
                 "Launch a PAID ads campaign. This SPENDS MONEY, so it does NOT run directly — it "
                 "creates a high-risk approval request for the human to approve first. platform: "
                 "meta_ads | google_ads | linkedin_ads | tiktok_ads.",
                 {"platform": {"type": "string"}, "objective": {"type": "string"},
                  "audience": {"type": "string"}, "budget": {"type": "string", "description": "Budget amount as text"},
                  "targeting": {"type": "string"}, "creative_angle": {"type": "string"}},
                 ["platform", "objective", "budget"]),
            tool("decompose_task",
                 "Break a complex or unfamiliar task (webinar, podcast, product launch, event, etc.) "
                 "into concrete sub-tasks and map each to the best available team member. "
                 "Call this BEFORE delegating when the task is multi-step or doesn't obviously "
                 "belong to a single specialist.",
                 {"task": {"type": "string",
                           "description": "The full task description to decompose"}},
                 ["task"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "market_research":
            return self._market_research(args)
        if name == "competitor_scan":
            return self._competitor_scan(args)
        if name == "audience_insight":
            return self._audience_insight(args)
        if name == "plan_campaign":
            return self._plan_campaign(args)
        if name == "launch_ads_campaign":
            return self._launch_ads_campaign(args)
        if name == "decompose_task":
            return self._decompose_task(args)
        return None

    # ── Tool implementations (real research, then synthesise) ─────────────────

    def _market_research(self, args: dict):
        topic = (args.get("topic") or "").strip()
        questions = args.get("questions") or []
        if not topic and not questions:
            return {"error": "topic or questions required"}, {"type": "error", "tool": "market_research"}
        queries = [topic + " " + q for q in questions] if topic else list(questions)
        findings = self.web_research(queries or [topic])
        synthesis = self._synthesise(
            f"Market research on '{topic}'. Summarise the key findings into tight, decision-ready "
            f"bullets (numbers where available, with their source angle):\n\n{findings}")
        return ({"topic": topic, "findings": synthesis},
                {"type": "market_researched", "topic": topic, "agent": self.ROLE})

    def _competitor_scan(self, args: dict):
        comps = args.get("competitors") or []
        if not comps:
            return {"error": "competitors required"}, {"type": "error", "tool": "competitor_scan"}
        queries = [f"{c} marketing strategy channels positioning 2026" for c in comps[:5]]
        findings = self.web_research(queries)
        synthesis = self._synthesise(
            "Competitor scan. For each competitor give: positioning, main channels, and one move "
            f"we can learn from or counter:\n\n{findings}")
        return ({"competitors": comps, "analysis": synthesis},
                {"type": "competitor_scanned", "competitors": comps, "agent": self.ROLE})

    def _audience_insight(self, args: dict):
        audience = (args.get("audience") or "").strip()
        if not audience:
            return {"error": "audience required"}, {"type": "error", "tool": "audience_insight"}
        findings = self.web_research([
            f"{audience} demographics behaviour",
            f"where does {audience} spend time online channels",
            f"messaging that resonates with {audience}",
        ])
        synthesis = self._synthesise(
            f"Audience insight for '{audience}'. Give: who they are, top 2-3 channels to reach them, "
            f"and the angle/message that lands:\n\n{findings}")
        return ({"audience": audience, "insight": synthesis},
                {"type": "audience_researched", "audience": audience, "agent": self.ROLE})

    def _plan_campaign(self, args: dict):
        objective = (args.get("objective") or "").strip()
        audience = args.get("audience") or "the target audience"
        channels = ", ".join(args.get("channels") or []) or "best-fit channels"
        budget = args.get("budget")
        brief = self._synthesise(
            f"Write a tight campaign brief.\nObjective: {objective}\nAudience: {audience}\n"
            f"Channels: {channels}\nBudget: {budget}\n"
            "Include: positioning/message, channel plan with budget split, timeline (weeks), "
            "creative concept, and the primary KPI. Be concrete.")
        return ({"objective": objective, "brief": brief},
                {"type": "campaign_planned", "objective": objective, "agent": self.ROLE})

    def _launch_ads_campaign(self, args: dict):
        platform = (args.get("platform") or "").strip().lower()
        objective = (args.get("objective") or "").strip()
        try:
            budget = float(args.get("budget")) if args.get("budget") is not None else None
        except (TypeError, ValueError):
            budget = None
        if not platform or not objective or budget is None:
            return ({"error": "platform, objective and budget are required"},
                    {"type": "error", "tool": "launch_ads_campaign"})
        payload = {
            "platform": platform,
            "objective": objective,
            "audience": args.get("audience"),
            "budget": budget,
            "targeting": args.get("targeting"),
            "creative_angle": args.get("creative_angle"),
            "requested_by": self.node.get("name"),
        }
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Launch {platform} ads: {objective} (₹{budget})",
            type="ads_campaign",
            payload=payload,
            department_id=self.node.get("department_id"),
            risk_level="high",
            created_by=self.node.get("name"),
        )
        if not approval:
            return ({"success": False, "error": "could not create approval request"},
                    {"type": "error", "tool": "launch_ads_campaign"})
        return (
            {"success": True, "status": "pending_approval", "approval_id": approval["id"],
             "message": f"Campaign queued — needs human approval before it spends ₹{budget} on {platform}."},
            {"type": "approval_requested", "approval_id": approval["id"],
             "title": approval.get("title"), "risk": "high", "agent": self.ROLE},
        )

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
            "You are a marketing director. Break the task below into the minimum set of "
            "concrete sub-tasks needed, then assign each to the BEST available team member.\n\n"
            f"Task: {task}\n\n"
            f"Available team members:\n{team_text}\n\n"
            "Rules:\n"
            "  - Each sub-task must map to exactly ONE team member's role slug.\n"
            "  - Use only roles from the list above — do NOT invent new roles.\n"
            "  - If no team member can handle a sub-task, add it to 'gaps'.\n"
            "  - Be specific about each sub-task (e.g. 'Write 500-word webinar promotional blog').\n"
            "  - If the task names a social platform (LinkedIn, Instagram, X, Facebook, TikTok),\n"
            "    split it: content_writer drafts the copy, then social_media_manager adapts that\n"
            "    draft to the platform (hook, length, hashtags, format) and queues it.\n"
            "  - If the task mentions images, graphics, visuals or creative of any kind, one\n"
            "    sub-task MUST go to creative_designer. Never fold visuals into a copy task.\n\n"
            "Return ONLY valid JSON:\n"
            '{"sub_tasks": [{"task": "...", "role": "role_slug", "reason": "..."}], '
            '"gaps": ["capability not covered by any agent"]}'
        )

        try:
            resp = llm(
                [{"role": "system",
                  "content": "You are a precise marketing director. Return only valid JSON, no markdown."},
                 {"role": "user", "content": prompt}],
                None, 0.1, max_tokens=600,
            )
            raw = (resp.choices[0].message.content or "").strip()
            # Strip markdown fences if model wraps in ```json
            import re as _re
            raw = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=_re.MULTILINE).strip()
            plan = json.loads(raw)
        except Exception as e:
            log.warning(f"decompose_task LLM/parse failed: {e}")
            return (
                {"error": "Could not decompose task", "detail": str(e)},
                {"type": "error", "tool": "decompose_task"},
            )

        sub_tasks = plan.get("sub_tasks") or []
        gaps = plan.get("gaps") or []
        sub_tasks = _consolidate_by_role(sub_tasks)

        summary_lines = [f"  • [{s['role']}] {s['task']}" for s in sub_tasks]
        if gaps:
            summary_lines.append(f"  ⚠ Gaps (no agent available): {', '.join(gaps)}")

        log.info(
            f"decompose_task: '{task[:60]}' → {len(sub_tasks)} sub-tasks"
            + (f", {len(gaps)} gaps" if gaps else "")
        )

        return (
            {"task": task, "sub_tasks": sub_tasks, "gaps": gaps,
             "summary": "\n".join(summary_lines)},
            {"type": "task_decomposed", "task": task,
             "sub_task_count": len(sub_tasks), "gaps": gaps, "agent": self.ROLE},
        )

    # ── internal ──────────────────────────────────────────────────────────────

    def _synthesise(self, instruction: str) -> str:
        try:
            resp = llm(
                [{"role": "system", "content": "You are a sharp marketing analyst. Be concise and concrete."},
                 {"role": "user", "content": instruction}],
                None, GROQ_TEMPERATURE_CHAT)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"synthesise failed: {e}")
            return instruction[:400]
