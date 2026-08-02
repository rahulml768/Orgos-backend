"""Morgan - Account Executive.

Owns the deal from first call to signature: discovery plans, demo scripts,
proposals, negotiation prep, and mutual close plans. Morgan does NOT prospect
(Jordan) or write cold outreach (Casey). Anything that changes price or terms
goes through human approval.

Built on ContentBaseAgent - the shared executor base (memory-aware LLM calls,
auto-saved learnings, CSV/xlsx + .md exports, human-touch quality gate).
"""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.services.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)


class AccountExecutive(ContentBaseAgent):

    ROLE = "account_executive"

    def _specialty_brief(self) -> str:
        return (
            "You are the Account Executive - run the deal, advise don't push.\n"
            "DO NOT: prospect/build lists (SDR), write cold outreach (outreach specialist), "
            "or pipeline analytics (sales analyst).\n"
            "DO: discovery call plans, demo scripts, proposals, negotiation prep, "
            "mutual close plans, deal reviews.\n"
            "DEAL RULES (non-negotiable):\n"
            "- Understand the problem before pitching - discovery questions come from THEIR "
            "context, not a generic checklist.\n"
            "- Proposals quote only pricing that exists in company memory/context. If none is "
            "on file, mark pricing '[TO CONFIRM]' - never invent numbers.\n"
            "- Discounts or non-standard terms NEVER go out directly - request_discount_approval "
            "first (human decides).\n"
            "- Write like a trusted advisor: plain words, honest trade-offs, no pressure tactics."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        for p in ("hubspot", "salesforce", "gmail", "zoom"):
            if self.provider_connected(p):
                parts.append(f"{p} connected")
        try:
            rows = self._memory.search(self.company_id, "pricing plans packages rate card", limit=1)
            if rows:
                parts.append("pricing ON FILE - quote from it")
            else:
                parts.append("no pricing on file - mark quotes [TO CONFIRM]")
        except Exception:
            pass
        return ", ".join(parts)

    def _extra_tools(self) -> list:
        return [
            tool(
                "discovery_call_plan",
                "Build a discovery call plan for a specific prospect: agenda, tailored "
                "questions by theme, red flags to listen for, and the close-of-call ask.",
                {
                    "prospect": {"type": "string", "description": "Who + everything we know about them"},
                    "call_goal": {"type": "string", "description": "e.g. qualify budget, map stakeholders"},
                },
                ["prospect"],
            ),
            tool(
                "demo_script",
                "Write a demo script tailored to the prospect's pains: narrative arc, which "
                "capability to show when, talk tracks, and questions to keep it interactive.",
                {
                    "prospect": {"type": "string"},
                    "pains": {"type": "string", "description": "Their known pains/priorities"},
                    "duration_minutes": {"type": "string", "description": "e.g. 20, 30, 45"},
                },
                ["prospect", "pains"],
            ),
            tool(
                "write_proposal",
                "Write a full proposal document: situation summary, proposed solution, "
                "scope, pricing options (from company memory only), timeline, terms. "
                "Publishes a polished .md.",
                {
                    "client": {"type": "string"},
                    "problem": {"type": "string", "description": "The problem we're solving for them"},
                    "solution_outline": {"type": "string", "description": "What we'll deliver"},
                    "pricing_hint": {"type": "string", "description": "Known pricing/budget context (optional)"},
                    "word_count": {"type": "string",
                                   "description": "Optional length, e.g. 800, 1200. Pass it whenever the "
                                                  "user asks for a specific length - it is enforced and "
                                                  "verified, not a hint."},
                },
                ["client", "problem", "solution_outline"],
            ),
            tool(
                "negotiation_prep",
                "Prepare for a negotiation: their likely asks, our concession ladder, "
                "walk-away point, trades (give X get Y), and tone guidance. Exports CSV/xlsx.",
                {
                    "deal": {"type": "string", "description": "Deal context: who, size, stage, tension points"},
                    "constraints": {"type": "string", "description": "Our hard limits (optional)"},
                },
                ["deal"],
            ),
            tool(
                "close_plan",
                "Build a mutual action plan to signature: milestones, owner per side, dates, "
                "risks with mitigations. Exports CSV/xlsx.",
                {
                    "deal": {"type": "string"},
                    "target_close_date": {"type": "string"},
                },
                ["deal"],
            ),
            tool(
                "request_discount_approval",
                "Ask a human to approve a discount / non-standard terms BEFORE offering them. "
                "Does not execute anything.",
                {
                    "deal": {"type": "string"},
                    "requested_terms": {"type": "string", "description": "e.g. 15% off annual, net-60"},
                    "justification": {"type": "string"},
                },
                ["deal", "requested_terms", "justification"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "discovery_call_plan":
            return self._discovery_call_plan(args)
        if name == "demo_script":
            return self._demo_script(args)
        if name == "write_proposal":
            return self._write_proposal(args)
        if name == "negotiation_prep":
            return self._negotiation_prep(args)
        if name == "close_plan":
            return self._close_plan(args)
        if name == "request_discount_approval":
            return self._request_discount_approval(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _discovery_call_plan(self, args: dict):
        prospect = (args.get("prospect") or "").strip()
        if not prospect:
            return self._err("discovery_call_plan", "prospect required")
        goal = args.get("call_goal") or "qualify the opportunity"

        data = self._llm_json_ctx(
            f"Build a discovery call plan.\nProspect: {prospect}\nCall goal: {goal}\n"
            "Questions must be SPECIFIC to this prospect's context - no generic checklists.\n"
            "Return JSON: {\"agenda\": [str], \"questions\": [{\"theme\": str, "
            "\"question\": str, \"listening_for\": str}], \"red_flags\": [str], "
            "\"closing_ask\": str}",
            recall_query=f"discovery call {prospect[:60]}",
            max_tokens=2000,
        )
        questions = data.get("questions") or []
        if not questions:
            return self._empty_llm("discovery_call_plan")

        rows = [[q.get("theme"), q.get("question"), q.get("listening_for")] for q in questions]
        self._publish_table(f"Discovery plan - {prospect[:40]}",
                            ["theme", "question", "listening_for"], rows)
        self._primary_deliverable = (
            f"# Discovery call plan - {prospect[:60]}\n\n"
            "## Agenda\n" + "\n".join(f"- {a}" for a in data.get("agenda") or []) +
            "\n\n## Questions\n" + "\n".join(
                f"- **{q.get('theme')}**: {q.get('question')} _(listen for: {q.get('listening_for')})_"
                for q in questions) +
            "\n\n## Red flags\n" + "\n".join(f"- {r}" for r in data.get("red_flags") or []) +
            f"\n\n## Close-of-call ask\n{data.get('closing_ask') or ''}"
        )
        self._auto_save(f"Discovery plan for '{prospect[:60]}', goal: {goal[:60]}")
        return (
            {"success": True, "questions_count": len(questions),
             "content": self._primary_deliverable,
             "instruction": "Show this full discovery plan to the user."},
            {"type": "discovery_planned", "prospect": prospect[:60], "agent": self.ROLE},
        )

    def _demo_script(self, args: dict):
        prospect = (args.get("prospect") or "").strip()
        pains = (args.get("pains") or "").strip()
        if not prospect or not pains:
            return self._err("demo_script", "prospect and pains required")
        duration = args.get("duration_minutes") or "30"

        data = self._llm_json_ctx(
            f"Write a {duration}-minute demo script.\nProspect: {prospect}\nTheir pains: {pains}\n"
            "Structure the demo around THEIR pains (problem → show → payoff), not a feature "
            "tour. Keep it interactive - questions between segments.\n"
            "Return JSON: {\"segments\": [{\"minutes\": str, \"pain_addressed\": str, "
            "\"what_to_show\": str, \"talk_track\": str, \"check_in_question\": str}]}",
            recall_query=f"demo script {prospect[:50]} what resonated",
            max_tokens=2400,
        )
        segments = data.get("segments") or []
        if not segments:
            return self._empty_llm("demo_script")

        rows = [[s.get("minutes"), s.get("pain_addressed"), s.get("what_to_show"),
                 s.get("talk_track"), s.get("check_in_question")] for s in segments]
        self._publish_table(f"Demo script - {prospect[:40]}",
                            ["minutes", "pain_addressed", "what_to_show", "talk_track",
                             "check_in_question"], rows)
        self._auto_save(f"Demo script for '{prospect[:60]}': {len(segments)} segments, {duration}min")
        return (
            {"success": True, "segments_count": len(segments), "segments": self._sample(segments)},
            {"type": "demo_scripted", "prospect": prospect[:60], "agent": self.ROLE},
        )

    def _write_proposal(self, args: dict):
        client = (args.get("client") or "").strip()
        problem = (args.get("problem") or "").strip()
        solution = (args.get("solution_outline") or "").strip()
        if not client or not problem or not solution:
            return self._err("write_proposal", "client, problem and solution_outline required")
        pricing_hint = args.get("pricing_hint") or ""

        data = self._llm_json_ctx(
            f"Write a client proposal.\nClient: {client}\nProblem: {problem}\n"
            f"Solution outline: {solution}{self._opt('pricing context', pricing_hint)}\n"
            "PRICING RULE: quote only pricing present in the context/memory above. If none, "
            "write '[TO CONFIRM]' in the price fields - never invent numbers.\n"
            "Return JSON: {\"sections\": [{\"heading\": str, \"content\": str}], "
            "\"pricing_options\": [{\"option\": str, \"scope\": str, \"price\": str}], "
            "\"assumptions\": [str]}",
            recall_query=f"pricing plans proposal {client}",
            max_tokens=3200,
        )
        sections = data.get("sections") or []
        if not sections:
            return self._empty_llm("write_proposal")

        body = "\n\n".join(f"## {s.get('heading')}\n\n{s.get('content')}" for s in sections)
        pricing = data.get("pricing_options") or []
        if pricing:
            body += "\n\n## Pricing options\n" + "\n".join(
                f"- **{p.get('option')}** - {p.get('scope')}: {p.get('price')}" for p in pricing)
        if data.get("assumptions"):
            body += "\n\n## Assumptions\n" + "\n".join(f"- {a}" for a in data.get("assumptions"))

        report = self._humanize_publish(f"Proposal - {client}", body, destination="website",
                                        target_words=self._target_words(args.get("word_count")))
        final_md = report["final"] if report else body
        self._primary_deliverable = f"# Proposal - {client}\n\n{final_md}"
        self._auto_save(f"Proposal for '{client}': {len(sections)} sections, "
                        f"{len(pricing)} pricing options")
        result = {"success": True, "client": client, "sections": len(sections),
                  "content": self._primary_deliverable,
                  "instruction": "Show this full proposal to the user. Flag any [TO CONFIRM] pricing."}
        if report:
            result["quality"] = {"ai_score_before": report["ai_score_before"],
                                 "ai_score_after": report["ai_score_after"],
                                 "human_touch_passed": report["passed"],
                                 "human_touch_error": report.get("error"),
                                 "fabrication_clean": report.get("fabrication_clean"),
                                 "placeholders": report.get("placeholders")}
            # What the fabrication gate found, said out loud.
            #
            # The gate already ran on this proposal - _humanize_publish strips any hard
            # number the sources do not support and leaves "[PLACEHOLDER - needs a real
            # figure]" in its place. Nothing surfaced the result, and the hand-off asked the
            # agent to "flag any [TO CONFIRM] pricing" - a different marker, written by the
            # model when it knows it has no price, not by the gate when it catches one being
            # invented. So a proposal could reach a client with a stripped price in the
            # pricing table and the covering note saying nothing about it. Marketing already
            # discloses this on every draft; a document that goes to a customer with money in
            # it is not the place to be quieter.
            if report.get("unsourced_claims"):
                result["unsourced_claims"] = report["unsourced_claims"]
            if report.get("placeholders"):
                result["instruction"] += (
                    f" STOP: this proposal carries {report['placeholders']} [PLACEHOLDER - "
                    "needs a real figure] marker(s) where a number was written that nothing "
                    "on file supports. Name every one of them to the user and say the "
                    "proposal cannot go to the client until real figures replace them. Do "
                    "not describe it as ready to send."
                )
            result["word_count"] = report["word_count"]
            result["word_count_target"] = report["word_count_target"]
            result["word_count_met"] = report["word_count_met"]
            result["instruction"] += (
                f" The proposal is EXACTLY {report['word_count']} words - counted programmatically. "
                "State THIS number if you mention length; never estimate or invent one."
            )
            if not report["word_count_met"]:
                result["instruction"] += (
                    f" It is SHORT of the {report['word_count_target']}-word target - say so plainly "
                    "and offer to expand it, rather than claiming the target was hit."
                )
            if report.get("error"):
                result["instruction"] += (
                    " The human-touch gate could NOT run, so this copy is un-humanised - "
                    "tell the user that honestly."
                )
        return (result, {"type": "proposal_written", "client": client, "agent": self.ROLE})

    def _negotiation_prep(self, args: dict):
        deal = (args.get("deal") or "").strip()
        if not deal:
            return self._err("negotiation_prep", "deal required")
        constraints = args.get("constraints") or ""

        data = self._llm_json_ctx(
            f"Prepare a negotiation brief.\nDeal: {deal}{self._opt('our hard limits', constraints)}\n"
            "Return JSON: {\"their_likely_asks\": [str], \"concession_ladder\": "
            "[{\"give\": str, \"get_in_return\": str, \"cost_to_us\": str}], "
            "\"walk_away_point\": str, \"tone_guidance\": str}",
            recall_query=f"negotiation {deal[:60]} past deals terms",
            max_tokens=2000,
        )
        ladder = data.get("concession_ladder") or []
        if not ladder:
            return self._empty_llm("negotiation_prep")

        rows = [[c.get("give"), c.get("get_in_return"), c.get("cost_to_us")] for c in ladder]
        self._publish_table(f"Negotiation prep - {deal[:40]}",
                            ["give", "get_in_return", "cost_to_us"], rows)
        self._auto_save(f"Negotiation prep '{deal[:60]}': {len(ladder)}-step ladder")
        return (
            {"success": True, "their_likely_asks": data.get("their_likely_asks"),
             "walk_away_point": data.get("walk_away_point"),
             "tone_guidance": data.get("tone_guidance"), "ladder_steps": len(ladder),
             "note": "Any concession beyond list terms still needs request_discount_approval."},
            {"type": "negotiation_prepped", "deal": deal[:60], "agent": self.ROLE},
        )

    def _close_plan(self, args: dict):
        deal = (args.get("deal") or "").strip()
        if not deal:
            return self._err("close_plan", "deal required")
        target = args.get("target_close_date") or "TBD"

        data = self._llm_json_ctx(
            f"Build a mutual action plan to signature.\nDeal: {deal}\nTarget close: {target}\n"
            "Return JSON: {\"milestones\": [{\"milestone\": str, \"owner\": str "
            "(us/them/joint), \"due\": str, \"risk\": str, \"mitigation\": str}]}",
            recall_query=f"close plan {deal[:60]}",
            max_tokens=2000,
        )
        milestones = data.get("milestones") or []
        if not milestones:
            return self._empty_llm("close_plan")

        rows = [[m.get("milestone"), m.get("owner"), m.get("due"),
                 m.get("risk"), m.get("mitigation")] for m in milestones]
        self._publish_table(f"Close plan - {deal[:40]}",
                            ["milestone", "owner", "due", "risk", "mitigation"], rows)
        self._auto_save(f"Close plan '{deal[:60]}': {len(milestones)} milestones, target {target}")
        return (
            {"success": True, "milestones_count": len(milestones),
             "milestones": self._sample(milestones)},
            {"type": "close_planned", "deal": deal[:60], "agent": self.ROLE},
        )

    def _request_discount_approval(self, args: dict):
        deal = (args.get("deal") or "").strip()
        terms = (args.get("requested_terms") or "").strip()
        justification = (args.get("justification") or "").strip()
        if not deal or not terms or not justification:
            return self._err("request_discount_approval",
                             "deal, requested_terms and justification required")

        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Discount/terms approval: {terms} - {deal[:60]}",
            type="agent_review",
            payload={"deal": deal, "requested_terms": terms,
                     "justification": justification,
                     "requested_by": self.node.get("name")},
            department_id=self._dept_id,
            risk_level="high",
            created_by=self.node.get("name"),
        )
        if not approval:
            return self._err("request_discount_approval", "could not create approval request")
        return (
            {"success": True, "status": "pending_approval", "approval_id": approval["id"],
             "message": f"Terms '{terms}' queued for human approval - do NOT offer them "
                        "to the client until approved."},
            {"type": "approval_requested", "approval_id": approval["id"],
             "title": approval.get("title"), "risk": "high", "agent": self.ROLE},
        )
