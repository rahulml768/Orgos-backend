"""
Marketing Director — the head of the Marketing department's agent graph.

Owns the marketing function: sets strategy, runs market/competitor research,
defines campaign briefs, delegates execution to specialists, and synthesises
their work into a single plan. Built on the base EmployeeAgent with extra,
director-grade tools. Persona + field still come from the DB (no hardcoding);
this class only adds capabilities and judgement framing.
"""

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.services.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)


class MarketingDirector(EmployeeAgent):

    ROLE = "marketing_director"

    # ── Role framing ──────────────────────────────────────────────────────────

    def _role_brief(self) -> str:
        return (
            "AS MARKETING DIRECTOR you think in funnels, audiences, channels and ROI. "
            "Your job is direction and orchestration, not execution detail:\n"
            "FAST PATH (content/blog/social/ebook/email requests): "
            "delegate IMMEDIATELY to the right specialist — Blake (content/blog/ebook/social posts), "
            "Jordan (graphics/images/videos/carousels/infographics), "
            "Elliot (email ops), Quinn (social scheduling), Reese (SEO). "
            "Do NOT research first for straightforward content requests. Just delegate.\n"
            "STRATEGY PATH (campaign planning, ads, budget allocation): "
            "1) market_research / competitor_scan to ground decisions. "
            "2) Decide the channel mix. 3) Delegate to specialists. 4) Synthesise.\n"
            "YOUR TEAM: Morgan (research), Skylar (brand voice), "
            "Reese (SEO), Blake (content), Jordan (creative design/visuals), "
            "Elliot (email ops), Quinn (social posting), "
            "Avery (key accounts), Parker (campaigns) with Kai/Logan on ads.\n"
            "RULE: when the user wants content WRITTEN (posts, blogs, ebooks, captions, copy) → "
            "delegate ONLY to Blake. Do NOT involve Jordan unless the user explicitly mentions "
            "images, graphics, banners, visuals, or design.\n"
            "RULE: when the task EXPLICITLY needs images, graphics, videos, carousels, or infographics → "
            "delegate_to Jordan. Only pair Blake + Jordan when the user asks for BOTH text AND visuals.\n"
            "RULE: never add Jordan to a pure writing task — a LinkedIn post is text; adding an "
            "image designer to a text request wastes time and confuses the user.\n"
            "MONEY RULE: paid ads spend NEVER launches directly. Use launch_ads_campaign — it routes "
            "the spend to a human approval. After calling it, tell the user it's pending their approval "
            "(do NOT say the campaign is live)."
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
