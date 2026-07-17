"""Casey — Outreach Specialist.

Turns qualified leads into conversations: cold email sequences, LinkedIn
outreach, multi-channel cadences, and objection-response playbooks. All copy
is DRAFT until a human approves — nothing sends itself. Casey does NOT find
leads (Jordan) or run deals (Morgan).

Built on ContentBaseAgent — the shared executor base (memory-aware LLM calls,
auto-saved learnings, CSV/xlsx exports, human-touch quality gate).
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class OutreachSpecialist(ContentBaseAgent):

    ROLE = "outreach_specialist"

    def _specialty_brief(self) -> str:
        return (
            "You are the Outreach Specialist — write outreach that gets REPLIES, not opens.\n"
            "DO NOT: build lead lists (SDR), run demos/proposals (account executive), or "
            "marketing newsletters (marketing team).\n"
            "DO: cold email sequences, LinkedIn outreach, follow-up cadences, "
            "objection-response playbooks, re-engagement of gone-quiet threads.\n"
            "OUTREACH WRITING RULES (non-negotiable):\n"
            "- Sound like one busy human writing to another. Short. Specific. Zero fluff.\n"
            "- Personalisation must reference something REAL about the prospect (from the "
            "context/lead data) — never 'I came across your profile'.\n"
            "- One clear ask per message. No feature dumps.\n"
            "- BANNED: 'I hope this email finds you well', 'quick question' as a subject, "
            "'touching base', 'circling back', 'synergy', 'solution' as a noun crutch, "
            "'revolutionary', 'game-changer'.\n"
            "- Every sequence is a DRAFT — sending needs human approval. Say so."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        for p in ("gmail", "linkedin", "hubspot", "salesforce"):
            if self.provider_connected(p):
                parts.append(f"{p} connected")
        return ", ".join(parts)

    def _extra_llm_context(self, recall_query: str) -> str:
        # Honour brand voice when the company has one on file.
        try:
            rows = self._memory.search(self.company_id, "brand voice guidelines tone", limit=1)
            lines = [(r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                return "BRAND VOICE (honour):\n" + "\n".join(f"- {c}" for c in lines)
        except Exception:
            pass
        return ""

    def _extra_tools(self) -> list:
        return [
            tool(
                "write_cold_email_sequence",
                "Write a multi-touch cold email sequence (subject, body, send-day, goal per "
                "touch) for a segment or a specific prospect. DRAFT only — human approves "
                "before send. Exports CSV/xlsx.",
                {
                    "target": {"type": "string", "description": "Segment or specific prospect + what we know about them"},
                    "offer": {"type": "string", "description": "What we're selling / the value hook"},
                    "touches": {"type": "string", "description": "Number of emails (e.g. 3, 5)"},
                    "angle": {"type": "string", "description": "e.g. pain-led, proof-led, trigger-event"},
                },
                ["target", "offer"],
            ),
            tool(
                "write_linkedin_outreach",
                "Write LinkedIn outreach: connection note + follow-up messages, under "
                "platform character limits, personalised to the prospect. Exports CSV/xlsx.",
                {
                    "prospect": {"type": "string", "description": "Who + what we know about them"},
                    "goal": {"type": "string", "description": "e.g. book intro call, event invite"},
                },
                ["prospect", "goal"],
            ),
            tool(
                "design_cadence",
                "Design a multi-channel follow-up cadence (email/LinkedIn/call) with timing, "
                "channel, message goal and give-up/recycle criteria. Exports CSV/xlsx.",
                {
                    "segment": {"type": "string"},
                    "duration_days": {"type": "string", "description": "e.g. 14, 21, 30"},
                    "channels": {"type": "array", "items": {"type": "string"}},
                },
                ["segment"],
            ),
            tool(
                "objection_playbook",
                "Build an objection-response playbook: common objections for our offer and "
                "segment, the reframe, proof to cite, and a follow-up question. Exports CSV/xlsx.",
                {
                    "offer": {"type": "string"},
                    "segment": {"type": "string"},
                    "known_objections": {"type": "array", "items": {"type": "string"},
                                         "description": "Objections already heard (optional)"},
                },
                ["offer"],
            ),
            tool(
                "write_followup_reply",
                "A prospect REPLIED — draft the response. Paste their reply (and thread "
                "context); get back a reply that moves the conversation forward: answers "
                "honestly, handles any objection, and ends with one clear next step. "
                "DRAFT only — human approves before send.",
                {
                    "their_reply": {"type": "string", "description": "What the prospect wrote back"},
                    "thread_context": {"type": "string", "description": "What we sent / deal context (optional)"},
                    "goal": {"type": "string", "description": "What we want next, e.g. book the call (optional)"},
                },
                ["their_reply"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "write_cold_email_sequence":
            return self._write_cold_email_sequence(args)
        if name == "write_linkedin_outreach":
            return self._write_linkedin_outreach(args)
        if name == "design_cadence":
            return self._design_cadence(args)
        if name == "objection_playbook":
            return self._objection_playbook(args)
        if name == "write_followup_reply":
            return self._write_followup_reply(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _write_cold_email_sequence(self, args: dict):
        target = (args.get("target") or "").strip()
        offer = (args.get("offer") or "").strip()
        if not target or not offer:
            return self._err("write_cold_email_sequence", "target and offer required")
        touches = args.get("touches") or "3"
        angle = args.get("angle") or "pain-led"

        data = self._llm_json_ctx(
            f"Write a {touches}-touch cold email sequence.\nTarget: {target}\nOffer: {offer}\n"
            f"Angle: {angle}.\n"
            "WRITING RULES:\n"
            "- Each email under 120 words. Subject under 6 words, no clickbait.\n"
            "- Sound like one busy human writing to another — contractions, plain words.\n"
            "- Personalisation slots in [brackets] where prospect-specific detail goes.\n"
            "- One ask per email. Later touches change the angle, never guilt-trip.\n"
            "- BANNED: 'I hope this finds you well', 'touching base', 'circling back', "
            "'quick question' subjects, feature dumps.\n"
            "Return JSON: {\"emails\": [{\"touch\": int, \"send_day\": str, \"subject\": str, "
            "\"body\": str, \"goal\": str}]}",
            recall_query=f"cold email {target} {offer} what worked",
            max_tokens=2800,
        )
        emails = data.get("emails") or []
        if not emails:
            return self._empty_llm("write_cold_email_sequence")

        # Cold email is where an AI voice costs the most — a generated-sounding note gets
        # deleted, not replied to. Gate the bodies before they ship.
        _bodies = self._humanize_items([e.get("body") or "" for e in emails],
                                       destination="cold_email")
        for _e, _b in zip(emails, _bodies):
            _e["body"] = _b

        rows = [[e.get("touch"), e.get("send_day"), e.get("subject"),
                 e.get("body"), e.get("goal")] for e in emails]
        self._publish_table(f"Cold email sequence — {target[:40]}",
                            ["touch", "send_day", "subject", "body", "goal"], rows)
        self._auto_save(f"Cold sequence for '{target[:60]}': {len(emails)} touches, angle={angle}")
        return (
            {"success": True, "target": target[:80], "touches": len(emails),
             "emails": self._sample(emails),
             "status": "DRAFT — needs human approval before any send"},
            {"type": "cold_sequence_written", "target": target[:60], "agent": self.ROLE},
        )

    def _write_linkedin_outreach(self, args: dict):
        prospect = (args.get("prospect") or "").strip()
        goal = (args.get("goal") or "").strip()
        if not prospect or not goal:
            return self._err("write_linkedin_outreach", "prospect and goal required")

        data = self._llm_json_ctx(
            f"Write LinkedIn outreach.\nProspect: {prospect}\nGoal: {goal}\n"
            "Connection note MAX 280 chars. Follow-ups MAX 500 chars each (2 follow-ups).\n"
            "Reference something real from the prospect info — no generic flattery.\n"
            "Return JSON: {\"messages\": [{\"step\": str (connection_note/follow_up_1/"
            "follow_up_2), \"wait_days\": str, \"text\": str}]}",
            recall_query=f"linkedin outreach {goal}",
            max_tokens=1600,
        )
        msgs = data.get("messages") or []
        if not msgs:
            return self._empty_llm("write_linkedin_outreach")

        _texts = self._humanize_items([m.get("text") or "" for m in msgs], destination="linkedin")
        for _m, _t in zip(msgs, _texts):
            _m["text"] = _t

        rows = [[m.get("step"), m.get("wait_days"), m.get("text")] for m in msgs]
        self._publish_table(f"LinkedIn outreach — {prospect[:40]}",
                            ["step", "wait_days", "text"], rows)
        self._auto_save(f"LinkedIn outreach for '{prospect[:60]}', goal: {goal[:60]}")
        return (
            {"success": True, "prospect": prospect[:80], "steps": len(msgs),
             "messages": msgs, "status": "DRAFT — needs human approval before send"},
            {"type": "linkedin_outreach_written", "goal": goal[:60], "agent": self.ROLE},
        )

    def _design_cadence(self, args: dict):
        segment = (args.get("segment") or "").strip()
        if not segment:
            return self._err("design_cadence", "segment required")
        duration = args.get("duration_days") or "21"
        channels = args.get("channels") or ["email", "linkedin", "call"]

        data = self._llm_json_ctx(
            f"Design a {duration}-day multi-channel outreach cadence for '{segment}' "
            f"across {', '.join(channels)}.\n"
            "Balance persistence with respect — realistic spacing, each touch has a distinct "
            "goal, and clear recycle/give-up criteria at the end.\n"
            "Return JSON: {\"steps\": [{\"day\": int, \"channel\": str, \"action\": str, "
            "\"message_goal\": str}], \"exit_criteria\": str}",
            recall_query=f"outreach cadence {segment} reply rates",
            max_tokens=2000,
        )
        steps = data.get("steps") or []
        if not steps:
            return self._empty_llm("design_cadence")

        rows = [[s.get("day"), s.get("channel"), s.get("action"), s.get("message_goal")]
                for s in steps]
        self._publish_table(f"Cadence — {segment} ({duration} days)",
                            ["day", "channel", "action", "message_goal"], rows)
        self._auto_save(f"Cadence for '{segment}': {len(steps)} touches over {duration} days")
        return (
            {"success": True, "segment": segment, "steps_count": len(steps),
             "exit_criteria": data.get("exit_criteria"), "steps": self._sample(steps)},
            {"type": "cadence_designed", "segment": segment, "agent": self.ROLE},
        )

    def _write_followup_reply(self, args: dict):
        their_reply = (args.get("their_reply") or "").strip()
        if not their_reply:
            return self._err("write_followup_reply", "their_reply required")
        thread = args.get("thread_context") or ""
        goal = args.get("goal") or "move the conversation to a concrete next step"

        data = self._llm_json_ctx(
            f"A prospect replied to our outreach. Draft OUR response.\n"
            f"THEIR REPLY:\n{their_reply[:1500]}\n"
            f"THREAD CONTEXT:\n{thread[:1000] or '(none provided)'}\n"
            f"OUR GOAL: {goal}\n"
            "RESPONSE RULES:\n"
            "- Match their energy and length — a two-line reply gets a short answer, "
            "a detailed question gets substance.\n"
            "- Answer what they actually asked FIRST, honestly — including anything "
            "we can't do (say so plainly).\n"
            "- Handle any objection with a reframe + proof, never dodge or pressure.\n"
            "- End with ONE clear, low-friction next step.\n"
            "- Same banned phrases as always ('hope this finds you well', 'circling "
            "back', 'touching base').\n"
            "Return JSON: {\"reply\": str, \"read_on_their_reply\": str (what their "
            "message signals: interest level, concerns), \"if_no_response_next\": str "
            "(what to do if they go quiet again)}",
            recall_query=f"prospect reply objection {goal}",
            max_tokens=1600,
        )
        reply = (data.get("reply") or "").strip()
        if not reply:
            return self._empty_llm("write_followup_reply")

        self._primary_deliverable = (
            f"# Reply draft\n\n{reply}\n\n"
            f"## Read on their reply\n{data.get('read_on_their_reply') or ''}\n\n"
            f"## If they go quiet\n{data.get('if_no_response_next') or ''}"
        )
        self._auto_save(f"Follow-up reply drafted (goal: {goal[:60]}): {reply[:120]}")
        return (
            {"success": True, "reply": reply,
             "read_on_their_reply": data.get("read_on_their_reply"),
             "if_no_response_next": data.get("if_no_response_next"),
             "status": "DRAFT — needs human approval before send"},
            {"type": "followup_reply_written", "agent": self.ROLE},
        )

    def _objection_playbook(self, args: dict):
        offer = (args.get("offer") or "").strip()
        if not offer:
            return self._err("objection_playbook", "offer required")
        segment = args.get("segment") or ""
        known = args.get("known_objections") or []

        data = self._llm_json_ctx(
            f"Build an objection-response playbook for '{offer}'"
            f"{self._opt('segment', segment)}"
            f"{self._opt_list('objections already heard', known)}.\n"
            "For each objection: the honest reframe (no dodging), proof/example to cite, and "
            "a follow-up question that reopens the conversation.\n"
            "Return JSON: {\"objections\": [{\"objection\": str, \"category\": str "
            "(price/timing/trust/competitor/status_quo), \"reframe\": str, \"proof\": str, "
            "\"follow_up_question\": str}]}",
            recall_query=f"objections {offer} {segment} lost deals",
            max_tokens=2400,
        )
        objs = data.get("objections") or []
        if not objs:
            return self._empty_llm("objection_playbook")

        rows = [[o.get("objection"), o.get("category"), o.get("reframe"),
                 o.get("proof"), o.get("follow_up_question")] for o in objs]
        self._publish_table(f"Objection playbook — {offer[:40]}",
                            ["objection", "category", "reframe", "proof", "follow_up_question"], rows)
        self._auto_save(f"Objection playbook for '{offer[:60]}': {len(objs)} objections covered")
        return (
            {"success": True, "offer": offer[:80], "objections_count": len(objs),
             "sample": self._sample(objs)},
            {"type": "objection_playbook_built", "offer": offer[:60], "agent": self.ROLE},
        )
