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
from app.services.workflow.approval_service import ApprovalService
from app.core.logger import get_logger

log = get_logger(__name__)


class AccountExecutive(ContentBaseAgent):

    ROLE = "account_executive"
    _READ_ONLY_TOOLS = (
        "discovery_call_plan", "demo_script", "negotiation_prep", "close_plan",
    )
    # Their work names people to reach - see EmployeeAgent._NAMES_PEOPLE.
    _NAMES_PEOPLE = True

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
                "book_meeting",
                "Book a meeting with a lead - moves them to the meeting stage AND creates "
                "the real calendar invite when Google Calendar is connected, with the lead "
                "as a guest. Without a calendar connected it still records the meeting so "
                "the pipeline counts it, and says the invite was not sent.",
                {
                    "lead_id": {"type": "string", "description": "Who the meeting is with"},
                    "when": {"type": "string", "description": "ISO datetime, e.g. 2026-08-14T15:00:00Z"},
                    "duration_minutes": {"type": "integer", "description": "Default 30"},
                    "title": {"type": "string", "description": "What the invite says (optional)"},
                    "notes": {"type": "string", "description": "What it is for (optional)"},
                },
                ["lead_id"],
            ),
            tool(
                "close_deal",
                "Mark a deal won or lost. A lost deal REQUIRES a reason - it is the only "
                "thing win/loss analysis can learn from.",
                {
                    "deal_id": {"type": "string"},
                    "won": {"type": "boolean", "description": "true = won, false = lost"},
                    "reason": {"type": "string", "description": "Required when lost"},
                },
                ["deal_id", "won"],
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
        if name == "book_meeting":
            return self._book_meeting(args)
        if name == "close_deal":
            return self._close_deal(args)
        if name == "request_discount_approval":
            return self._request_discount_approval(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _discovery_call_plan(self, args: dict):
        prospect = (args.get("prospect") or "").strip()
        if not prospect:
            return self._err("discovery_call_plan", "prospect required")
        goal = args.get("call_goal") or "qualify the opportunity"
        # `prospect` is who they are plus everything known about them; its first line is
        # the name. Cut at sixty characters it titled a plan "Orbit Dental Company: Orbit
        # Dental | site orbitdental.examp".
        who = prospect.split("\n", 1)[0].strip()[:60]

        data = self._llm_json_ctx(
            f"Build a discovery call plan.\nProspect: {prospect}\nCall goal: {goal}\n"
            "Questions must be SPECIFIC to this prospect's context - no generic checklists.\n"
            "The agenda and the closing ask may not assume something about our product that "
            "is not on file. What we do not know we can do is a thing to find out or to "
            "confirm before the call - not a thing to demonstrate or to offer.\n"
            "OBJECTIONS: only ones that follow from what this prospect has said, or from "
            "what is known about them above - not a stock list. For each, the answer comes "
            "only from what is on file about us; where that does not answer it, the answer "
            "is 'Needs your input' - never a price, a feature or a result nobody recorded.\n"
            "Return JSON: {\"agenda\": [str], \"questions\": [{\"theme\": str, "
            "\"question\": str, \"listening_for\": str}], \"objections\": [{\"objection\": "
            "str, \"why_likely\": str, \"answer\": str}], \"red_flags\": [str], "
            "\"closing_ask\": str}",
            recall_query=f"discovery call {who}",
            max_tokens=2000,
        )
        questions = data.get("questions") or []
        if not questions:
            return self._empty_llm("discovery_call_plan")

        rows = [[q.get("theme"), q.get("question"), q.get("listening_for")] for q in questions]
        self._publish_table(f"Discovery plan - {who[:40]}",
                            ["theme", "question", "listening_for"], rows)
        objections = [o for o in (data.get("objections") or []) if isinstance(o, dict)
                      and str(o.get("objection") or "").strip()]
        piece = self._add_deliverable(
            f"# Discovery call plan - {who}\n\n"
            "## Agenda\n" + "\n".join(f"- {a}" for a in data.get("agenda") or []) +
            "\n\n## Questions\n" + "\n".join(
                f"- **{q.get('theme')}**: {q.get('question')} _(listen for: {q.get('listening_for')})_"
                for q in questions) +
            ("\n\n## Objections to expect\n" + "\n".join(
                f"- **{o.get('objection')}** _(why: {o.get('why_likely') or 'not stated'})_ - "
                f"{o.get('answer') or 'Needs your input'}" for o in objections)
             if objections else "") +
            "\n\n## Red flags\n" + "\n".join(f"- {r}" for r in data.get("red_flags") or []) +
            f"\n\n## Close-of-call ask\n{data.get('closing_ask') or ''}"
        )
        self._auto_save(f"Discovery plan for '{who}', goal: {goal[:60]}")
        return (
            {"success": True, "questions_count": len(questions),
             "content": piece,
             "instruction": "Show this full discovery plan to the user."},
            {"type": "discovery_planned", "prospect": who, "agent": self.ROLE},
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
            # Not put through the copy critic. That critic is for posts under our own
            # brand: it names what a post is "missing" and fetches it from the web. On a
            # proposal the missing thing is the client's price, and the web's answer was
            # another company's - measured, a draft for one client came back with
            # "a starting estimate of $3,000" written into its summary. What a proposal
            # does not know stays [TO CONFIRM]; the fabrication gate below still runs.
            critique_copy=False,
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

        report = self._check_and_publish(f"Proposal - {client}", body,
                                         target_words=self._target_words(args.get("word_count")))
        final_md = report["final"] if report else body
        piece = self._add_deliverable(f"# Proposal - {client}\n\n{final_md}")
        self._auto_save(f"Proposal for '{client}': {len(sections)} sections, "
                        f"{len(pricing)} pricing options")
        # A proposal that is not attached to anything is a document. Attached, it is the
        # moment a lead becomes a deal - which is what makes "what is in the proposal stage"
        # a question with an answer.
        deal = self._open_deal_for(args.get("lead_id"), client)

        result = {"success": True, "client": client, "sections": len(sections),
                  "content": piece,
                  "instruction": "Show this full proposal to the user. Flag any [TO CONFIRM] pricing."}
        if deal:
            result["deal_id"] = deal.get("id")
            result["instruction"] += (
                " A deal was opened for this proposal and the lead moved to the proposal "
                "stage. Its value is deliberately unset until somebody states one."
            )
        result["quality"] = self._quality_summary(report)
        if report:
            # What the fabrication gate found, said out loud.
            #
            # The gate already ran on this proposal - a hard number the sources do not
            # support is flagged, and "[PLACEHOLDER - needs a real figure]" marks where
            # one is missing. Nothing surfaced the result, and the hand-off asked the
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

    # ── Pipeline: meetings and deals ─────────────────────────────────────────

    def _lead(self, lead_id: str | None) -> dict | None:
        if not lead_id:
            return None
        try:
            from app.repositories.lead_repository import LeadRepository

            rows = LeadRepository().list_for_company(self.company_id, limit=500)
            return next((r for r in rows if str(r.get("id")) == str(lead_id)), None)
        except Exception as e:
            log.warning(f"lead lookup failed: {e}")
            return None

    def _open_deal_for(self, lead_id: str | None, client: str) -> dict | None:
        """Open a deal against the lead this proposal is for, and move the stage.

        Value is left unset. A deal worth "probably about 20k" is worth nothing yet, and a
        guessed figure is the one number that makes a forecast confidently wrong.
        """
        lead = self._lead(lead_id)
        if not lead:
            return None
        try:
            from app.repositories.deal_repository import DealRepository
            from app.repositories.lead_repository import LeadRepository

            deal = DealRepository().open(self.company_id, lead_id=lead["id"],
                                         name=f"{client} proposal")
            LeadRepository().advance_stage(lead["id"], self.company_id, "proposal",
                                           by=self.ROLE, note=f"proposal sent to {client}")
            return deal
        except Exception as e:
            log.warning(f"deal not opened for {client}: {e}")
            return None

    def _book_meeting(self, args: dict):
        lead = self._lead((args.get("lead_id") or "").strip())
        if not lead:
            return self._err("book_meeting",
                             "No such lead. A meeting has to belong to somebody in the "
                             "pipeline, or nothing can count it.")
        from app.repositories.conversation_repository import ConversationRepository
        from app.repositories.deal_repository import MeetingRepository
        from app.repositories.lead_repository import LeadRepository

        convo = ConversationRepository().for_lead(self.company_id, lead["id"], create=False)
        when = (args.get("when") or "").strip() or None

        # The invite, where a calendar is connected. Recording that a meeting exists and
        # never sending one leaves the pipeline saying a call is booked while nothing is in
        # anybody's calendar - the funnel and the day would disagree, and the funnel would
        # be the one that looks right.
        invite = self._create_calendar_invite(lead, when, args)

        meeting = MeetingRepository().book(
            self.company_id, lead_id=lead["id"],
            scheduled_for=when,
            conversation_id=(convo or {}).get("id"),
            provider="google_calendar" if invite.get("created") else "manual",
            provider_event_ref=invite.get("event_id"),
            notes=(args.get("notes") or "").strip() or None)
        if not meeting:
            return self._err("book_meeting", "the meeting could not be recorded")

        moved = LeadRepository().advance_stage(lead["id"], self.company_id, "meeting",
                                               by=self.ROLE,
                                               note=(args.get("notes") or "")[:120])
        result = {"success": True, "meeting_id": meeting.get("id"),
                  "lead": lead.get("company_name") or lead.get("target_domain"),
                  "when": meeting.get("scheduled_for"),
                  "stage_moved": moved.get("ok"),
                  "invite_sent": invite.get("created", False)}
        if not invite.get("created"):
            result["invite_note"] = invite.get("reason")
            result["instruction"] = (
                f"Say the meeting is recorded but NO calendar invite went out: "
                f"{invite.get('reason')}. Somebody still has to send it, or the prospect "
                "will not know."
            )
        # A meeting recorded against a lead the pipeline will not move is worth saying out
        # loud - it means the funnel and the calendar are about to disagree.
        if not moved.get("ok"):
            result["stage_not_moved"] = moved.get("reason")
            result["instruction"] = (
                f"Say that the meeting was recorded but the lead did NOT move to the "
                f"meeting stage: {moved.get('reason')}. The funnel will not count it until "
                "that is sorted."
            )
        return (result, {"type": "meeting_booked", "agent": self.ROLE})

    def _close_deal(self, args: dict):
        deal_id = (args.get("deal_id") or "").strip()
        won = bool(args.get("won"))
        reason = (args.get("reason") or "").strip()
        if not deal_id:
            return self._err("close_deal", "deal_id required")
        if not won and not reason:
            return self._err(
                "close_deal",
                "A lost deal needs a reason. It is the only thing win/loss analysis can "
                "learn from - without it, 'we lose on price' gets repeated whether or not "
                "it is true.",
            )
        from app.repositories.deal_repository import DealRepository
        from app.repositories.lead_repository import LeadRepository

        out = DealRepository().close(deal_id, self.company_id, won=won, reason=reason or None)
        if not out.get("ok"):
            return self._err("close_deal", out.get("reason") or "could not close the deal")

        deal = out.get("deal") or {}
        moved = {}
        offline = None
        if deal.get("lead_id"):
            moved = LeadRepository().advance_stage(
                deal["lead_id"], self.company_id, "won" if won else "lost",
                by=self.ROLE, note=reason[:120] or "closed won")
            # Phase 2: gclid lead → upload won value to Google Ads. Never blocks close.
            if won:
                try:
                    lead = LeadRepository().find_one(id=deal["lead_id"]) or {}
                    from app.services.analytics.google_ads_offline_conversions import (
                        upload_won_deal_conversion,
                    )
                    offline = upload_won_deal_conversion(
                        self.company_id, lead=lead, deal=deal,
                    )
                except Exception as e:
                    log.warning(f"offline conversion after close skipped: {e}")
                    offline = {"success": False, "error": str(e)[:120]}

        instruction = (
            "Confirm plainly whether it was won or lost, and repeat the reason back "
            "if it was lost."
        )
        if isinstance(offline, dict):
            if offline.get("success"):
                instruction += " Offline conversion uploaded to Google Ads (gclid)."
            elif offline.get("skipped"):
                instruction += f" Offline conversion skipped: {offline.get('reason')}."
            elif offline.get("error") or offline.get("reason"):
                instruction += (
                    " Deal is closed; Google offline upload failed "
                    f"({offline.get('error') or offline.get('reason')})."
                )

        return (
            {"success": True, "deal_id": deal_id, "won": won,
             "reason": reason or None, "lead_stage_moved": moved.get("ok"),
             "offline_conversion": offline,
             "instruction": instruction},
            {"type": "deal_closed", "won": won, "agent": self.ROLE,
             "offline_conversion": bool(isinstance(offline, dict) and offline.get("success"))},
        )

    def _create_calendar_invite(self, lead: dict, when: str | None, args: dict) -> dict:
        """The real invite, when a calendar is connected and we know when and who.

        Every reason it might not happen is returned rather than swallowed: an invite that
        silently failed leaves the pipeline saying a call is booked while the prospect has
        no idea, and nothing about the funnel would look wrong.
        """
        if not when:
            return {"created": False, "reason": "no date and time were given"}
        email = (lead.get("email") or "").strip()
        if not email:
            return {"created": False,
                    "reason": "we have no email address for this lead to invite"}
        try:
            if not self.provider_connected("google_calendar"):
                return {"created": False, "reason": "Google Calendar is not connected"}
        except Exception as e:
            log.warning(f"calendar connection check failed: {e}")
            return {"created": False, "reason": "the calendar connection could not be checked"}

        import asyncio

        from app.services.integrations.integration_action_service import IntegrationActionService

        minutes = int(args.get("duration_minutes") or 30)
        try:
            from datetime import datetime, timedelta

            start = datetime.fromisoformat(when.replace("Z", "+00:00"))
            end = (start + timedelta(minutes=minutes)).isoformat()
        except Exception:
            return {"created": False, "reason": f"'{when}' is not a date and time we can read"}

        title = (args.get("title") or "").strip() or (
            f"{lead.get('company_name') or 'Intro'} - intro call")
        try:
            res = asyncio.run(IntegrationActionService().execute(
                self.company_id, "google_calendar", "google_calendar-create-event",
                {"summary": title, "start": when, "end": end, "attendees": [email],
                 "description": (args.get("notes") or "").strip()}))
        except Exception as e:
            log.warning(f"calendar invite failed: {e}")
            return {"created": False, "reason": f"the calendar rejected it: {str(e)[:100]}"}
        if not res.get("success"):
            return {"created": False,
                    "reason": f"the calendar rejected it: {str(res.get('error'))[:100]}"}
        data = res.get("data") or {}
        event_id = str((data.get("id") if isinstance(data, dict) else "") or "") or None
        return {"created": True, "event_id": event_id}
