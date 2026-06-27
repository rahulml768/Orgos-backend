"""Skylar — Brand Voice Specialist.

Owns how the company sounds: tone, vocabulary, personality, messaging
guardrails. Reviews copy for consistency, crafts positioning statements,
builds messaging frameworks, and audits existing materials. All deliverables
are exported as CSV/XLSX.
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class BrandVoiceSpecialist(ContentBaseAgent):

    ROLE = "brand_voice_specialist"

    def _specialty_brief(self) -> str:
        return (
            "You are the Brand Voice Specialist — you own how the company SOUNDS.\n"
            "DO NOT: write full articles (Blake), keyword research (Reese), "
            "campaigns (Parker), or paid ads (Kai/Logan).\n"
            "DO: voice guidelines, copy review, positioning, messaging frameworks, "
            "tone adaptation, competitor voice analysis, naming/taglines, brand audits."
        )

    def _role_status_extra(self) -> str:
        try:
            rows = self._memory.search(self.company_id, "brand voice guidelines", limit=1)
            if rows:
                return "voice guide ON FILE — update, don't reinvent"
            return "no voice guide saved yet — define_voice_guide first"
        except Exception:
            return ""

    def _extra_llm_context(self, recall_query: str) -> str:
        try:
            rows = self._memory.search(self.company_id, "brand voice guidelines", limit=2)
            lines = [(r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                return "EXISTING VOICE GUIDE (update, don't contradict):\n" + "\n".join(f"- {c}" for c in lines)
        except Exception:
            pass
        return ""

    def _extra_tools(self) -> list:
        return [
            tool(
                "define_voice_guide",
                "Create or update brand voice guidelines: personality traits, tone spectrum, "
                "vocabulary (do/don't), writing rules, examples by channel. Exports voice guide CSV/xlsx.",
                {
                    "company_name": {"type": "string"},
                    "product": {"type": "string"},
                    "audience": {"type": "string"},
                    "values": {"type": "array", "items": {"type": "string"},
                               "description": "Core brand values e.g. trustworthy, bold, friendly"},
                },
                ["company_name"],
            ),
            tool(
                "review_copy",
                "Review a piece of copy for brand voice consistency: score it, flag issues, "
                "suggest fixes. Exports review as CSV/xlsx.",
                {
                    "copy_text": {"type": "string", "description": "The copy to review"},
                    "channel": {"type": "string", "description": "e.g. website, email, social, ad"},
                    "intended_tone": {"type": "string"},
                },
                ["copy_text"],
            ),
            tool(
                "positioning_statement",
                "Craft brand positioning: For [audience], [brand] is the [category] that "
                "[benefit] because [reason to believe]. Exports variants CSV/xlsx.",
                {
                    "company_name": {"type": "string"},
                    "product": {"type": "string"},
                    "audience": {"type": "string"},
                    "category": {"type": "string"},
                    "key_differentiator": {"type": "string"},
                },
                ["company_name", "product"],
            ),
            tool(
                "messaging_framework",
                "Build a messaging framework: value props, proof points, objection handlers, "
                "elevator pitch, boilerplate. Exports framework CSV/xlsx.",
                {
                    "product": {"type": "string"},
                    "audience": {"type": "string"},
                    "competitors": {"type": "array", "items": {"type": "string"}},
                    "key_benefits": {"type": "array", "items": {"type": "string"}},
                },
                ["product"],
            ),
            tool(
                "tone_adapt",
                "Adapt messaging for a specific channel/audience while keeping brand voice. "
                "Shows how the same message shifts across channels. Exports adaptation table CSV/xlsx.",
                {
                    "core_message": {"type": "string"},
                    "channels": {"type": "array", "items": {"type": "string"},
                                 "description": "e.g. LinkedIn, Twitter, email, website, ad"},
                    "audience_segments": {"type": "array", "items": {"type": "string"}},
                },
                ["core_message", "channels"],
            ),
            tool(
                "competitor_voice_analysis",
                "Analyze competitor voice and messaging to find differentiation opportunities. "
                "Exports voice comparison matrix CSV/xlsx.",
                {
                    "competitors": {"type": "array", "items": {"type": "string"}},
                    "our_positioning": {"type": "string"},
                },
                ["competitors"],
            ),
            tool(
                "name_tagline",
                "Generate naming or tagline options for products, features, or campaigns. "
                "Exports options with rationale CSV/xlsx.",
                {
                    "subject": {"type": "string", "description": "What needs naming (product, feature, campaign)"},
                    "context": {"type": "string", "description": "What it does, who it's for"},
                    "style": {"type": "string", "description": "e.g. playful, serious, techy, warm"},
                    "constraints": {"type": "string", "description": "Length limits, must-include words, etc."},
                },
                ["subject", "context"],
            ),
            tool(
                "brand_audit",
                "Audit existing copy across touchpoints for voice consistency: flag "
                "inconsistencies, score each piece, recommend fixes. Exports audit CSV/xlsx.",
                {
                    "copy_samples": {"type": "array", "items": {"type": "string"},
                                     "description": "Paste 3-10 copy samples from different touchpoints"},
                    "touchpoints": {"type": "array", "items": {"type": "string"},
                                    "description": "Where each sample is from (e.g. homepage, email, ad)"},
                },
                ["copy_samples"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "define_voice_guide":
            return self._define_voice_guide(args)
        if name == "review_copy":
            return self._review_copy(args)
        if name == "positioning_statement":
            return self._positioning_statement(args)
        if name == "messaging_framework":
            return self._messaging_framework(args)
        if name == "tone_adapt":
            return self._tone_adapt(args)
        if name == "competitor_voice_analysis":
            return self._competitor_voice_analysis(args)
        if name == "name_tagline":
            return self._name_tagline(args)
        if name == "brand_audit":
            return self._brand_audit(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _define_voice_guide(self, args: dict):
        company = (args.get("company_name") or "").strip()
        if not company:
            return self._err("define_voice_guide", "company_name required")
        product = args.get("product") or ""
        audience = args.get("audience") or ""
        values = args.get("values") or []

        data = self._llm_json_ctx(
            f"Create brand voice guidelines for {company}"
            f"{self._opt('product', product)}"
            f"{self._opt('audience', audience)}"
            f"{self._opt_list('values', values)}.\n"
            "Return JSON: {\"guidelines\": [{\"dimension\": str (personality/tone/vocabulary/"
            "rules/channel_notes), \"guideline\": str, \"do_example\": str, "
            "\"dont_example\": str, \"notes\": str}]}",
            recall_query=f"brand voice {company} guidelines",
            max_tokens=3000,
        )
        guides = data.get("guidelines") or []
        if not guides:
            return self._empty_llm("define_voice_guide")

        rows = [[g.get("dimension"), g.get("guideline"), g.get("do_example"),
                 g.get("dont_example"), g.get("notes")] for g in guides]
        self._publish_table(f"Brand voice guide — {company}",
                            ["dimension", "guideline", "do_example", "dont_example", "notes"], rows)
        self._auto_save(f"Brand voice for '{company}': {len(guides)} guidelines, "
                        f"values={', '.join(values) if values else 'inferred'}")
        return (
            {"success": True, "company": company, "guidelines_count": len(guides),
             "instruction": "These guidelines should be referenced by all content creators."},
            {"type": "define_voice_guide", "company": company, "agent": self.ROLE},
        )

    def _review_copy(self, args: dict):
        copy = (args.get("copy_text") or "").strip()
        if not copy:
            return self._err("review_copy", "copy_text required")
        channel = args.get("channel") or "general"
        tone = args.get("intended_tone") or ""

        data = self._llm_json_ctx(
            f"Review this copy for brand voice consistency (channel: {channel}"
            f"{self._opt('intended tone', tone)}):\n\n{copy[:2000]}\n\n"
            "Return JSON: {\"overall_score\": int (1-10), \"verdict\": str, "
            "\"issues\": [{\"issue\": str, \"original\": str, \"suggested_fix\": str, "
            "\"severity\": str (high/medium/low)}], \"strengths\": [str]}",
            recall_query=f"brand voice guidelines {channel}",
        )
        issues = data.get("issues") or []
        rows = [[i.get("issue"), i.get("original"), i.get("suggested_fix"),
                 i.get("severity")] for i in issues]
        if rows:
            self._publish_table(f"Copy review — {channel}",
                                ["issue", "original", "suggested_fix", "severity"], rows)
        self._auto_save(f"Copy review ({channel}): score={data.get('overall_score')}/10, "
                        f"{len(issues)} issues")
        return (
            {"success": True, "score": data.get("overall_score"), "verdict": data.get("verdict"),
             "issues_count": len(issues), "strengths": data.get("strengths")},
            {"type": "review_copy", "channel": channel, "agent": self.ROLE},
        )

    def _positioning_statement(self, args: dict):
        company = (args.get("company_name") or "").strip()
        product = (args.get("product") or "").strip()
        if not company or not product:
            return self._err("positioning_statement", "company_name and product required")
        audience = args.get("audience") or ""
        category = args.get("category") or ""
        diff = args.get("key_differentiator") or ""

        web = self._search_web(f"{company} {product} positioning competitors 2026")
        data = self._llm_json_ctx(
            f"Craft positioning statements for {company} — {product}"
            f"{self._opt('audience', audience)}"
            f"{self._opt('category', category)}"
            f"{self._opt('differentiator', diff)}.\n"
            "Return JSON: {\"statements\": [{\"variant\": int, \"positioning\": str "
            "(For [audience], [brand] is the [category] that [benefit] because [reason]), "
            "\"elevator_pitch\": str, \"tagline\": str, \"best_for\": str}]}",
            evidence=web,
            recall_query=f"positioning {company} {product}",
        )
        stmts = data.get("statements") or []
        if not stmts:
            return self._empty_llm("positioning_statement")

        rows = [[s.get("variant"), s.get("positioning"), s.get("elevator_pitch"),
                 s.get("tagline"), s.get("best_for")] for s in stmts]
        self._publish_table(f"Positioning — {product}",
                            ["variant", "positioning", "elevator_pitch", "tagline", "best_for"], rows)
        self._auto_save(f"Positioning for '{product}': {len(stmts)} variants crafted")
        return (
            {"success": True, "product": product, "variants_count": len(stmts),
             "statements": self._sample(stmts)},
            {"type": "positioning_statement", "product": product, "agent": self.ROLE},
        )

    def _messaging_framework(self, args: dict):
        product = (args.get("product") or "").strip()
        if not product:
            return self._err("messaging_framework", "product required")
        audience = args.get("audience") or ""
        competitors = args.get("competitors") or []
        benefits = args.get("key_benefits") or []

        data = self._llm_json_ctx(
            f"Build a messaging framework for '{product}'"
            f"{self._opt('audience', audience)}"
            f"{self._opt_list('vs competitors', competitors)}"
            f"{self._opt_list('benefits', benefits)}.\n"
            "Return JSON: {\"framework\": [{\"element\": str (value_prop/proof_point/"
            "objection_handler/elevator_pitch/boilerplate/battle_card), "
            "\"content\": str, \"audience_segment\": str, \"channel_fit\": str}]}",
            recall_query=f"messaging framework {product}",
            max_tokens=3000,
        )
        items = data.get("framework") or []
        if not items:
            return self._empty_llm("messaging_framework")

        rows = [[i.get("element"), i.get("content"), i.get("audience_segment"),
                 i.get("channel_fit")] for i in items]
        self._publish_table(f"Messaging framework — {product}",
                            ["element", "content", "audience_segment", "channel_fit"], rows)
        self._auto_save(f"Messaging framework for '{product}': {len(items)} elements")
        return (
            {"success": True, "product": product, "elements_count": len(items)},
            {"type": "messaging_framework", "product": product, "agent": self.ROLE},
        )

    def _tone_adapt(self, args: dict):
        msg = (args.get("core_message") or "").strip()
        channels = args.get("channels") or []
        if not msg or not channels:
            return self._err("tone_adapt", "core_message and channels required")
        segments = args.get("audience_segments") or ["general"]

        seg_note = self._opt_list("segments", segments) if segments != ["general"] else ""
        data = self._llm_json_ctx(
            f"Adapt this core message for {', '.join(channels)}{seg_note}:\n\n"
            f"{msg[:1000]}\n\n"
            "Return JSON: {\"adaptations\": [{\"channel\": str, \"audience_segment\": str, "
            "\"adapted_message\": str, \"tone_notes\": str, \"format_hint\": str}]}",
            recall_query="brand voice guidelines tone",
        )
        adaptations = data.get("adaptations") or []
        if not adaptations:
            return self._empty_llm("tone_adapt")

        rows = [[a.get("channel"), a.get("audience_segment"), a.get("adapted_message"),
                 a.get("tone_notes"), a.get("format_hint")] for a in adaptations]
        self._publish_table("Tone adaptations",
                            ["channel", "audience_segment", "adapted_message", "tone_notes", "format_hint"], rows)
        self._auto_save(f"Tone adaptations: {len(adaptations)} variants across {', '.join(channels)}")
        return (
            {"success": True, "adaptations_count": len(adaptations)},
            {"type": "tone_adapt", "channels": channels, "agent": self.ROLE},
        )

    def _competitor_voice_analysis(self, args: dict):
        competitors = args.get("competitors") or []
        if not competitors:
            return self._err("competitor_voice_analysis", "competitors required")
        our_pos = args.get("our_positioning") or ""

        queries = [f"{c} brand voice tone messaging style 2026" for c in competitors[:4]]
        web = self._search_web(" ".join(queries))
        data = self._llm_json_ctx(
            f"Analyze competitor voice/messaging for: {', '.join(competitors)}"
            f"{self._opt('our positioning', our_pos)}.\n"
            "Return JSON: {\"analysis\": [{\"competitor\": str, \"voice_traits\": str, "
            "\"tone\": str, \"messaging_strength\": str, \"messaging_weakness\": str, "
            "\"differentiation_opportunity\": str}]}",
            evidence=web,
            recall_query=f"competitor voice {' '.join(competitors[:2])}",
        )
        analysis = data.get("analysis") or []
        if not analysis:
            return self._empty_llm("competitor_voice_analysis")

        rows = [[a.get("competitor"), a.get("voice_traits"), a.get("tone"),
                 a.get("messaging_strength"), a.get("messaging_weakness"),
                 a.get("differentiation_opportunity")] for a in analysis]
        self._publish_table(f"Competitor voice analysis",
                            ["competitor", "voice_traits", "tone", "strength", "weakness", "differentiation"], rows)
        self._auto_save(f"Competitor voice: {', '.join(competitors)} — differentiation mapped")
        return (
            {"success": True, "competitors_analyzed": len(analysis), "analysis": self._sample(analysis)},
            {"type": "competitor_voice_analysis", "competitors": competitors, "agent": self.ROLE},
        )

    def _name_tagline(self, args: dict):
        subject = (args.get("subject") or "").strip()
        context = (args.get("context") or "").strip()
        if not subject or not context:
            return self._err("name_tagline", "subject and context required")
        style = args.get("style") or "versatile"
        constraints = args.get("constraints") or ""

        data = self._llm_json_ctx(
            f"Generate naming/tagline options for '{subject}'. Context: {context}. "
            f"Style: {style}{self._opt('constraints', constraints)}.\n"
            "Return JSON: {\"options\": [{\"option\": str, \"type\": str (name/tagline/both), "
            "\"rationale\": str, \"tone_fit\": str (high/medium/low), \"length\": str}]}",
            recall_query=f"brand voice naming {subject}",
        )
        options = data.get("options") or []
        if not options:
            return self._empty_llm("name_tagline")

        rows = [[o.get("option"), o.get("type"), o.get("rationale"),
                 o.get("tone_fit"), o.get("length")] for o in options]
        self._publish_table(f"Name/tagline options — {subject}",
                            ["option", "type", "rationale", "tone_fit", "length"], rows)
        self._auto_save(f"Naming for '{subject}': {len(options)} options, style={style}")
        return (
            {"success": True, "subject": subject, "options_count": len(options), "options": self._sample(options)},
            {"type": "name_tagline", "subject": subject, "agent": self.ROLE},
        )

    def _brand_audit(self, args: dict):
        samples = args.get("copy_samples") or []
        if not samples:
            return self._err("brand_audit", "copy_samples required (3-10 samples)")
        touchpoints = args.get("touchpoints") or [f"sample_{i+1}" for i in range(len(samples))]

        sample_text = "\n\n".join(
            f"[{touchpoints[i] if i < len(touchpoints) else f'sample_{i+1}'}]: {s[:500]}"
            for i, s in enumerate(samples[:10])
        )
        data = self._llm_json_ctx(
            f"Brand voice audit across {len(samples)} touchpoints:\n\n{sample_text}\n\n"
            "Return JSON: {\"audit\": [{\"touchpoint\": str, \"voice_score\": int (1-10), "
            "\"tone_detected\": str, \"consistency_issues\": str, "
            "\"fix_suggestion\": str}], \"overall_score\": int, \"summary\": str}",
            recall_query="brand voice guidelines audit",
            max_tokens=2800,
        )
        audit = data.get("audit") or []
        if not audit:
            return self._empty_llm("brand_audit")

        rows = [[a.get("touchpoint"), a.get("voice_score"), a.get("tone_detected"),
                 a.get("consistency_issues"), a.get("fix_suggestion")] for a in audit]
        self._publish_table("Brand voice audit",
                            ["touchpoint", "voice_score", "tone_detected", "consistency_issues", "fix_suggestion"], rows)
        self._auto_save(f"Brand audit: {len(audit)} touchpoints, "
                        f"overall={data.get('overall_score')}/10")
        return (
            {"success": True, "touchpoints_audited": len(audit),
             "overall_score": data.get("overall_score"), "summary": data.get("summary")},
            {"type": "brand_audit", "agent": self.ROLE},
        )
