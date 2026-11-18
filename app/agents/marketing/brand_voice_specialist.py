"""Skylar - Brand Voice Specialist.

Owns how the company sounds: tone, vocabulary, personality, messaging
guardrails. Reviews copy for consistency, crafts positioning statements,
builds messaging frameworks, and audits existing materials. All deliverables
are exported as CSV/XLSX.
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger
from app.services.company import brand_voice

log = get_logger(__name__)

#: The voice guide's own memory type - kept, read and replaced in app.services.company.brand_voice.
BRAND_VOICE_MEMORY_TYPE = brand_voice.VOICE_TYPE

#: The other two durable brand assets Skylar produces. Each gets its own type for the
#: same reason the voice guide does: a shared bucket cannot be searched for one thing.
BRAND_POSITIONING_MEMORY_TYPE = "brand_positioning"
MESSAGING_FRAMEWORK_MEMORY_TYPE = "messaging_framework"

#: The guide is instruction, not background, so it travels whole wherever it is read.
VOICE_GUIDE_CHARS = brand_voice.GUIDE_CHARS


class BrandVoiceSpecialist(ContentBaseAgent):

    ROLE = "brand_voice_specialist"

    def _specialty_brief(self) -> str:
        return (
            "You are the Brand Voice Specialist - you own how the company SOUNDS.\n"
            "DO NOT: write full articles (Blake), keyword research (Reese), "
            "campaigns (Parker), or paid ads (Kai/Logan).\n"
            "DO: voice guidelines, copy review, positioning, messaging frameworks, "
            "tone adaptation, competitor voice analysis, naming/taglines, brand audits."
        )

    def _role_status_extra(self) -> str:
        if brand_voice.latest(self._memory, self.company_id):
            return "voice guide ON FILE - update, don't reinvent"
        return "no voice guide saved yet - define_voice_guide first"

    def _extra_llm_context(self, recall_query: str) -> str:
        # Voice sits ON TOP of the company strategy - the way we SOUND must serve the
        # category and worldview the strategist set, not reinvent a positioning. So the
        # brand profile comes first, then the existing voice guide to build on - whole: this
        # block says "update, don't contradict", and a rule cut off is a rule nobody can keep.
        parts: list[str] = []
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())
        guide = brand_voice.text(self._memory, self.company_id)
        if guide:
            # Labelled "update, don't contradict" while the guide was being written again, the last
            # guide's offers were copied into the new one over a rule that said to leave them out.
            parts.append(("EXISTING VOICE GUIDE (written before the rules of this request - keep only "
                          "what still fits them):\n" if getattr(self, "_rewriting_guide", False)
                          else "EXISTING VOICE GUIDE (update, don't contradict):\n") + guide)
        return "\n\n".join(parts)

    def _capability_families(self) -> dict:
        """Group the 12 voice tools by the JOB - define the voice, apply it to copy, or
        check copy against it - open the family the task needs, keep the rest one
        open_toolkit call away. rewrite_to_brand both applies the voice and re-checks
        compliance, so it is listed in both those families."""
        return {
            "DEFINE": (
                "setting the brand's voice and messaging system - the voice guide, "
                "positioning, messaging framework, names/taglines, the canonical "
                "dictionary, and reading competitor voice for differentiation",
                ("define_voice_guide", "positioning_statement", "messaging_framework",
                 "name_tagline", "set_brand_dictionary", "competitor_voice_analysis"),
            ),
            "APPLY": (
                "shaping copy to the voice - adapt one message across channels, or "
                "rewrite a piece so it fits the brand and re-checks clean",
                ("tone_adapt", "rewrite_to_brand"),
            ),
            "CHECK": (
                "judging copy against the voice - review one piece, audit many "
                "touchpoints, run the deterministic dictionary check, or the full "
                "voice scorecard",
                ("review_copy", "brand_audit", "check_brand_compliance",
                 "brand_voice_report", "rewrite_to_brand"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "define_voice_guide",
                "Create or update brand voice guidelines: personality traits, tone spectrum, "
                "vocabulary (do/don't), writing rules, examples by channel. Exports voice guide CSV/xlsx.",
                {
                    "company_name": {"type": "string",
                                     "description": "Ignored - our own name is "
                                                    "read from the company record."},
                    "product": {"type": "string"},
                    "audience": {"type": "string"},
                    "values": {"type": "array", "items": {"type": "string"},
                               "description": "Core brand values e.g. trustworthy, bold, friendly"},
                },
                [],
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
                    "company_name": {"type": "string",
                                     "description": "Ignored - our own name is "
                                                    "read from the company record."},
                    "product": {"type": "string"},
                    "audience": {"type": "string"},
                    "category": {"type": "string"},
                    "key_differentiator": {"type": "string"},
                },
                ["product"],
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
            tool(
                "set_brand_dictionary",
                "Store THIS company's canonical vocabulary so it can be ENFORCED, not just "
                "remembered: the exact spellings that are correct (the company's own name and "
                "key terms, however they capitalise them), and the words to avoid with what to "
                "say instead. The values come from the company - never assume a name; use what "
                "they told you. Once set, compliance checks and reviews enforce it.",
                {"canonical_terms": {"type": "array", "items": {"type": "string"},
                                     "description": "The company's exact correct spellings - their brand/product names and preferred terms, as they write them"},
                 "avoid_terms": {"type": "array", "items": {"type": "object"},
                                 "description": "Words this company avoids, each {term, use_instead}"}},
                ["canonical_terms"],
            ),
            tool(
                "check_brand_compliance",
                "Check text against the stored brand dictionary - DETERMINISTIC, not opinion: does "
                "it misspell a canonical term (any casing other than the exact stored spelling)? "
                "Does it use a word the company avoids? Returns each violation with its fix. Use "
                "before publishing anything, or to audit a live page's wording.",
                {"text": {"type": "string", "description": "Copy to check (or a URL to fetch)"}},
                ["text"],
            ),
            tool(
                "brand_voice_report",
                "Full brand-voice scorecard for a piece: deterministic dictionary compliance and "
                "measured craft signals (AI-likeness, passive voice, readability) anchor "
                "it, then voice dimensions (professionalism, confidence, alignment) are judged "
                "against the stored voice guide. Ends with a 'needs improvement' list. The measured "
                "parts are facts; the voice scores are judgement, and it says which is which.",
                {"copy_text": {"type": "string"}, "channel": {"type": "string"}},
                ["copy_text"],
            ),
            tool(
                "rewrite_to_brand",
                "Rewrite copy to fit the brand: fixes dictionary violations (canonical spellings, "
                "swaps avoided words), matches the voice guide and the channel's tone, then "
                "RE-CHECKS compliance so the output is verified clean. Keeps the meaning; changes "
                "how it sounds.",
                {"copy_text": {"type": "string"}, "channel": {"type": "string"},
                 "audience": {"type": "string", "description": "Optional, e.g. developers, founders"}},
                ["copy_text"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "define_voice_guide":
            return self._define_voice_guide(args)
        if name == "set_brand_dictionary":
            return self._set_brand_dictionary(args)
        if name == "check_brand_compliance":
            return self._check_brand_compliance(args)
        if name == "brand_voice_report":
            return self._brand_voice_report(args)
        if name == "rewrite_to_brand":
            return self._rewrite_to_brand(args)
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

    def _store_asset(self, memory_type: str, title: str, lines: list[str]) -> None:
        """Keep a brand asset where a writer can find it, not just where a human can read it.

        Every tool in this file published a table and then called `_auto_save` with a
        single line - "Positioning for 'X': 5 variants crafted". That line is a receipt,
        not the work: it tells a later reader that positioning was written and not one
        word of what it says. The tables go to the founder's deliverables; nothing went
        anywhere the writers actually look, so the same brand question got answered from
        scratch every time it came up.
        """
        body = "\n".join(x for x in lines if x and x.strip())
        if not body.strip():
            return
        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type=memory_type,
                title=title,
                content=body,
                source=self.ROLE,
            )
        except Exception as e:
            log.warning(f"could not store {memory_type}: {e}")

    def _define_voice_guide(self, args: dict):
        # OUR OWN NAME IS A FACT ON FILE, NOT SOMETHING TO TYPE. Left to the model this
        # came back as "Agentr" - the brand's own name misspelt across the guide title,
        # both filenames and the deliverable's heading, in the one document whose whole
        # job is how the brand presents itself. The argument is kept as a fallback for
        # the case where the record has no name at all.
        company = (self._company_name() or args.get("company_name") or "").strip()
        if not company:
            return self._err("define_voice_guide", "company_name required")
        product = args.get("product") or ""
        audience = args.get("audience") or ""
        values = args.get("values") or []
        pick = brand_voice.founder(self._memory, self.company_id).get("pick")
        ask = (
            f"Create brand voice guidelines for {company}"
            f"{self._opt('product', product)}"
            f"{self._opt('audience', audience)}"
            f"{self._opt_list('values', values)}.\n"
            + (f"THE FOUNDER PICKED THIS LINE AS THE ONE THAT SOUNDS LIKE US ({pick.get('label') or 'their pick'}): "
               f"\"{pick['line']}\". Build every rule around how it sounds - its rhythm, register and "
               "plainness.\n" if pick else "")
            # HOW WE SOUND, NOT WHAT WE SAY OR SELL. Read off a homepage, a guide made "free Sunday
            # delivery" and "instant order updates" its vocabulary, and a seasonal shoe's
            # waterproofing the belief every piece must leave; it restated the strategy's objections
            # and proof as well. Its SAY lines ("order now and get instant order updates") were
            # promises a writer could repeat as fact.
            + "A voice guide says how we SOUND. The strategy above owns what we say - the message, "
            "the belief a reader should leave with, the objections and the proof - and every writer "
            "reads it beside this guide, so do not restate any of it. Leave out offers, prices, "
            "discounts, delivery, shipping or returns promises, dates, launches, campaigns and any one "
            "item featured out of a range (a model, a material, a technology): they change by the week, "
            "and a writer reads this guide as standing truth. What the company always is and does may "
            "stay. Vocabulary is the kind of words we use and the kind we avoid, not a list of products "
            "or promotions.\n"
            # A VOICE IS HOW TO SOUND, NOT A SENTENCE TO PASTE. Written without this, the guide's
            # channel_notes came back as "all copy across web, social and docs must start with the
            # primary message" - obeyed exactly, which produced eight social posts opening with the
            # identical line.
            "Never write a rule that requires a particular sentence to appear or to come first: a "
            "guide saying every piece must convey the primary message produced ten posts out of ten "
            "carrying it word for word, which is how a line stops being read at all. Where a rule "
            "genuinely differs by channel, say so per channel: a long-form page can open on the "
            "positioning, a post has one line to spend on the one thing THAT post is about.\n"
            "Every do_example is one sentence in this voice about what the company is and does - no "
            "figure, offer or promise, and no one item out of a range.\n"
            f"Write exactly these dimensions, one rule each: {', '.join(self._DIMENSIONS)}.\n"
            "Also list our own brand and product names exactly as the facts above spell them - "
            "names, not ordinary words.\n"
            "Return JSON: {\"guidelines\": [{\"dimension\": str, \"guideline\": str, "
            "\"do_example\": str, \"dont_example\": str, \"notes\": str}], \"names\": [str]}")

        def draft(extra: str = "") -> tuple[list[dict], list]:
            self._rewriting_guide = True
            try:
                data = self._llm_json_ctx(ask + extra, recall_query=f"brand voice {company} guidelines",
                                          max_tokens=3000)
            finally:
                self._rewriting_guide = False
            return ([g for g in data.get("guidelines") or [] if isinstance(g, dict)
                     and str(g.get("dimension") or "").strip().casefold() in self._DIMENSIONS],
                    data.get("names") or [])

        guides, names = draft()
        if not guides:
            return self._empty_llm("define_voice_guide")
        # Told to leave offers out, a draft written from a homepage still kept them; cut out by code, the
        # rules that held them went with them. So the draft is written once more with the phrases named,
        # and code takes out only what survives that.
        offers = self._offers_in(guides)
        if offers:
            again, again_names = draft(
                "\nYOUR LAST DRAFT HELD THESE, WHICH A VOICE GUIDE MUST NOT: "
                + "; ".join(f'"{p}"' for p in offers)
                + ". Write every dimension again without them, in terms that hold all year.")
            if again:
                guides, names = again, again_names or names
                offers = self._offers_in(guides)
        guides = self._without(guides, offers)
        record = self._company_record()
        facts = "\n".join(str(record.get(k) or "") for k in ("name", "description", "knowledge"))
        self._hold_examples_to_facts(guides, facts)
        if not guides:
            return self._empty_llm("define_voice_guide")

        # One guide: this one replaces the last, with what the founder set kept on top. Stacked, a
        # workspace held five guides written within a day and its writers were handed two of them.
        written = brand_voice.write(
            self._memory, self.company_id,
            [{"dimension": g.get("dimension"), "guideline": g.get("guideline"),
              "say": g.get("do_example"), "never": g.get("dont_example")} for g in guides],
            name=company)
        if not written:
            log.warning(f"could not store brand voice guide for {self.company_id}")
        self._publish_table(f"Brand voice guide - {company}", ["dimension", "guideline", "say", "never"],
                            [[r["dimension"], r["guideline"], r["say"], r["never"]] for r in written])
        from app.services.company import brand_dictionary
        names = [str(n) for n in names if isinstance(n, str)][:12]
        brand_dictionary.seed(self._memory, self.company_id, name=company, proposed=names,
                              record_text=facts)
        return (
            {"success": bool(written), "company": company, "guidelines_count": len(written),
             "instruction": "These guidelines should be referenced by all content creators."},
            {"type": "define_voice_guide", "company": company, "agent": self.ROLE},
        )

    #: What a voice guide is made of. The message, objections and proof are the strategy's.
    _DIMENSIONS = ("personality", "tone", "vocabulary", "rules", "channel_notes")

    # Asked for "the specification of one product", the read struck a software company's own features -
    # its client portal, its reports - and the guide lost every example and its rules with them.
    _OFFERS = (
        "Below are the rules of a brand voice guide. A voice guide says how a company sounds and must "
        "hold nothing that changes by the week. Quote, exactly as written, every phrase in them that is "
        "an offer, a price or discount, a delivery, shipping or returns promise, a date or deadline, a "
        "launch, drop or campaign, or one item out of a range featured for now - one model, one "
        "material, one technology of one product line. What the company always is and does is NOT one "
        "of these: a software product's own features, the service it always provides and the kind of "
        "goods it sells all stay - do not quote them. Quote the shortest phrase that is the offer or "
        "item itself.\n"
        'Return JSON: {"phrases": [str]} - an empty list when there are none.')

    def _offers_in(self, guides: list[dict]) -> list[str]:
        """The offers and product specifications in the rules and their examples, quoted as written -
        one read; a phrase the read quotes that the rules do not hold is its own and is ignored."""
        listing = "\n".join(f"- {g.get('dimension')}: {g.get('guideline')} SAY: {g.get('do_example') or ''}"
                            for g in guides)
        try:
            data = self._llm_json_ctx(self._OFFERS, listing, include_company_context=False,
                                      critique_copy=False, max_tokens=800)
        except Exception as e:
            log.debug(f"offer check unavailable: {e}")
            return []
        body = listing.casefold()
        return [p for p in (" ".join(str(x).split()) for x in data.get("phrases") or [])
                if len(p) >= 3 and p.casefold() in body]

    def _strip_offers(self, guides: list[dict]) -> list[dict]:
        return self._without(guides, self._offers_in(guides))

    @staticmethod
    def _without(guides: list[dict], phrases: list[str]) -> list[dict]:
        """The rules with `phrases` taken out by code: a list item goes, a sentence holding one goes, an
        example holding one is dropped, and a rule left with nothing is dropped."""
        import re
        if not phrases:
            return guides
        log.info(f"voice guide offers taken out: {phrases[:8]}")
        hits = lambda s: any(p.casefold() in s.casefold() for p in phrases)  # noqa: E731
        out = []
        for g in guides:
            rule = str(g.get("guideline") or "")
            for p in phrases:
                item = re.escape(p)
                rule = re.sub(rf"(?i),\s*(?:and\s+)?{item}(?=\s*[,.;]|\s*$)", "", rule)
                rule = re.sub(rf"(?i)(?<=[:;]\s){item}\s*,\s*", "", rule)
            rule = " ".join(s for s in re.split(r"(?<=[.!?])\s+", rule) if s and not hits(s)).strip()
            if not rule:
                continue
            say = str(g.get("do_example") or "")
            out.append({**g, "guideline": rule, "do_example": "" if hits(say) else say})
        return out

    def _company_record(self) -> dict:
        try:
            return self._agents.get_company(self.company_id) or {}
        except Exception as e:
            log.debug(f"company record unavailable: {e}")
            return {}

    @staticmethod
    def _hold_examples_to_facts(guides: list[dict], facts: str) -> None:
        """A SAY example with a figure the facts do not state is dropped: it is a line a writer copies."""
        from app.services.content.figures import unsupported
        for g in guides:
            say = str(g.get("do_example") or "")
            if say and unsupported(say, facts):
                log.info(f"voice example dropped - its figures are not in our facts: {say[:120]}")
                g["do_example"] = ""

    def voice_samples(self) -> list[dict]:
        """One thing we do, said three ways in three clearly different voices, for the founder to pick
        the one that sounds like them. Only what the facts say; a line with a figure they do not
        state is dropped. [] when fewer than two lines survive."""
        record = self._company_record()
        company = (self._company_name() or "").strip()
        facts = "\n".join(str(record.get(k) or "") for k in ("name", "description", "knowledge"))
        if not company or not facts.strip():
            return []
        data = self._llm_json_ctx(
            f"Write ONE sentence a reader would meet on {company}'s homepage - what {company} does "
            "and for whom, from the facts above - three times, each in a clearly different voice, so "
            "the founder can pick the one that sounds like them. Same meaning in all three; only the "
            "voice changes (for example plain and warm, bold and direct, expert and precise - choose "
            "the three that suit this company). Each 12 to 25 words, a complete sentence about the "
            "company as a whole - no one item out of a range (a model, a material, a technology), and "
            "no figure, offer, price or promise the facts do not give. Give each a two-to-four word "
            "label naming the voice.\n"
            'Return JSON: {"samples": [{"label": str, "line": str}]}',
            recall_query=f"brand voice {company}", max_tokens=800, critique_copy=False)
        from app.services.content.figures import unsupported
        out: list[dict] = []
        for s in data.get("samples") or []:
            if not isinstance(s, dict):
                continue
            line = " ".join(str(s.get("line") or "").split())
            label = " ".join(str(s.get("label") or "").split())[:60]
            if 6 <= len(line.split()) <= 40 and not unsupported(line, facts) \
                    and line.casefold() not in {o["line"].casefold() for o in out}:
                out.append({"label": label, "line": line})
        return out[:3] if len(out) >= 2 else []

    # ── Brand dictionary (stored, enforced - not opinion) ───────────────────────

    _DICT_TYPE = "brand_dictionary"

    def _load_dictionary(self) -> dict:
        """The stored dictionary, or empty. One canonical record per company."""
        from app.services.company import brand_dictionary
        return brand_dictionary.load(self._memory, self.company_id)

    def _set_brand_dictionary(self, args: dict):
        import json
        canonical = [str(t).strip() for t in (args.get("canonical_terms") or []) if str(t).strip()]
        if not canonical:
            return self._err("set_brand_dictionary", "canonical_terms required")
        avoid = []
        for a in (args.get("avoid_terms") or []):
            if isinstance(a, dict) and a.get("term"):
                avoid.append({"term": str(a["term"]).strip(),
                              "use_instead": str(a.get("use_instead") or "").strip()})
            elif isinstance(a, str) and a.strip():
                avoid.append({"term": a.strip(), "use_instead": ""})
        dictionary = {"canonical_terms": canonical, "avoid_terms": avoid}

        # Replace the prior dictionary rather than stacking a second one - there is exactly
        # one canonical dictionary, and compliance must read a single source of truth.
        try:
            for r in self._memory.get_by_type(self.company_id, self._DICT_TYPE, limit=10):
                if r.get("id"):
                    self._memory.delete(r["id"]) if hasattr(self._memory, "delete") else None
        except Exception:
            pass
        self._memory.save(self.company_id, self._DICT_TYPE, title="Brand dictionary",
                          content=json.dumps(dictionary), source="brand_voice", permanent=True)
        rows = [["canonical", t, ""] for t in canonical] + \
               [["avoid", a["term"], "use: " + (a["use_instead"] or "(no replacement given)")] for a in avoid]
        self._publish_table("Brand dictionary", ["type", "term", "note"], rows)
        return (
            {"success": True, "canonical_terms": canonical, "avoid_terms": avoid,
             "instruction": "Confirm the dictionary is stored. From now on check_brand_compliance "
                            "and brand_voice_report enforce it. Tell the writers it's live so they "
                            "use the canonical spellings."},
            {"type": "set_brand_dictionary", "terms": len(canonical), "agent": self.ROLE},
        )

    @staticmethod
    def _compliance_violations(text: str, dictionary: dict) -> list[dict]:
        """Deterministic dictionary check - the whole point of a dictionary over a vibe.

        Canonical: any case-insensitive occurrence that is NOT the exact canonical spelling
        is a capitalization/spelling violation ('orgos', 'Org Os' vs 'Agentra'). Avoid: any
        occurrence at all is a banned-term violation. No model judgement, so it cannot drift.
        """
        import re
        from app.services.company.brand_dictionary import respell
        out = []
        # The same reading the finished copy is corrected by: a name inside a link, a name set in
        # capitals, and our name where we write it as an ordinary word are not misspellings.
        for fix in respell(text, dictionary)[1]:
            found, _, term = fix.partition(" -> ")
            out.append({"type": "wrong_spelling", "found": found, "should_be": term,
                        "severity": "high"})
        for a in (dictionary.get("avoid_terms") or []):
            term = a.get("term") or ""
            if not term:
                continue
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.IGNORECASE)
            for m in pat.finditer(text):
                out.append({"type": "avoided_word", "found": m.group(0),
                            "use_instead": a.get("use_instead") or "(rephrase)", "severity": "high"})
        # De-dup identical (found, type) pairs so a word used 10 times is one violation.
        seen, uniq = set(), []
        for v in out:
            k = (v["type"], v["found"].lower(), v.get("should_be") or v.get("use_instead"))
            if k not in seen:
                seen.add(k)
                uniq.append(v)
        return uniq

    def _check_brand_compliance(self, args: dict):
        text = (args.get("text") or "").strip()
        if not text:
            return self._err("check_brand_compliance", "text required")
        if text.lower().startswith(("http://", "https://")):
            from app.services.seo.seo_audit_service import _text as _strip, _NONTEXT
            from app.core.http_client import get_client
            try:
                r = get_client().get(text, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-Brand/1.0)"},
                                     follow_redirects=True)
                text = _strip(_NONTEXT.sub(" ", r.text))[:8000] if r.status_code == 200 else text
            except Exception:
                pass

        dictionary = self._load_dictionary()
        if not dictionary.get("canonical_terms") and not dictionary.get("avoid_terms"):
            return ({"success": False, "no_dictionary": True,
                     "instruction": "No brand dictionary is stored yet, so there is nothing to "
                                    "enforce. Set one with set_brand_dictionary first - the "
                                    "canonical spellings and words to avoid."},
                    {"type": "check_brand_compliance", "no_dictionary": True, "agent": self.ROLE})
        violations = self._compliance_violations(text, dictionary)
        rows = [[v["type"], v["found"], v.get("should_be") or ("use: " + v.get("use_instead", "")), v["severity"]]
                for v in violations]
        if rows:
            self._publish_table("Brand compliance", ["issue", "found", "fix", "severity"], rows)
        return (
            {"success": True, "compliant": not violations, "violations": violations,
             "instruction": ("Every violation here is a DETERMINISTIC match against the stored "
                             "dictionary - state them as facts and give the exact fixes." if violations
                             else "Clean against the brand dictionary - no wrong spellings, no "
                                  "avoided words. Say so plainly.")},
            {"type": "check_brand_compliance", "violations": len(violations), "agent": self.ROLE},
        )

    def _brand_voice_report(self, args: dict):
        """Dimensional scorecard: deterministic compliance + measured craft signals anchor
        it, then voice dimensions are LLM-judged against the stored guide. The report says
        which numbers are measured and which are judgement - so nobody reads a voice score
        as if it were counted."""
        import re
        copy = (args.get("copy_text") or "").strip()
        if not copy:
            return self._err("brand_voice_report", "copy_text required")
        channel = args.get("channel") or "general"

        # Measured layer.
        from app.services.content.content_quality import craft_signals
        q = self._quality
        craft = craft_signals(copy)
        scored = q.score(copy)
        ai_score, verified = scored.score, scored.verified
        passive = len(re.findall(r"\b(is|are|was|were|be|been|being)\b\s+\w+(ed|en)\b", copy, re.I))
        sentences = max(1, len(re.findall(r"[.!?]+", copy)))
        dictionary = self._load_dictionary()
        violations = self._compliance_violations(copy, dictionary) if dictionary else []

        # Judgement layer - voice dimensions against the stored guide.
        data = self._llm_json_ctx(
            f"Score this copy on brand-voice dimensions for channel '{channel}', against our "
            "stored voice guidelines. These are JUDGEMENTS (0-100), not measurements.\n\n"
            f"COPY:\n{copy[:2000]}\n\n"
            "Return JSON: {\"professionalism\": int, \"confidence\": int, \"innovation\": int, "
            "\"brand_alignment\": int, \"too_formal\": bool, \"too_salesy\": bool, "
            "\"generic_intro\": bool, \"notes\": str}",
            recall_query=f"brand voice guidelines {channel}",
        )

        measured = {
            "dictionary_violations": len(violations),
            "ai_likeness": f"{ai_score}/100 ({'detector' if verified else 'heuristic'})",
            "originality": f"{100 - ai_score}/100",
            "passive_constructions": passive,
            "passive_per_sentence": round(passive / sentences, 2),
            "readability_reads": craft.get("burstiness_reads"),
            "contractions_reads": craft.get("contractions_reads"),
        }
        judged = {k: data.get(k) for k in ("professionalism", "confidence", "innovation", "brand_alignment")}

        needs = []
        for v in violations[:6]:
            needs.append(f"Fix '{v['found']}' -> {v.get('should_be') or v.get('use_instead')}")
        if passive / sentences > 0.4:
            needs.append(f"Too many passive sentences ({passive}) - make them active.")
        if data.get("generic_intro"):
            needs.append("Opening reads generic - lead with something only we would say.")
        if verified and ai_score > 60:
            needs.append(f"Reads {ai_score}% AI - rewrite the flattest parts in a real voice.")
        if data.get("too_salesy"):
            needs.append("Tone is too salesy for the brand - dial back the pitch.")
        if dictionary and not dictionary.get("canonical_terms"):
            needs.append("No canonical terms in the dictionary yet - set them so terminology can be enforced.")

        rows = [["MEASURED " + k, str(v)] for k, v in measured.items()]
        rows += [["JUDGED " + k, str(v)] for k, v in judged.items()]
        rows += [["NEEDS IMPROVEMENT", n] for n in needs]
        self._publish_table(f"Brand voice report - {channel}", ["dimension", "value"], rows)
        self._auto_save(f"Brand voice report ({channel}): {len(violations)} dict violations, "
                        f"ai={ai_score}, {len(needs)} improvements")
        return (
            {"success": True, "channel": channel, "measured": measured, "judged": judged,
             "dictionary_violations": violations, "needs_improvement": needs, "notes": data.get("notes"),
             "instruction": "Present the scorecard. Be explicit that MEASURED rows (compliance, "
                            "AI-likeness, passive count) are counted facts, and JUDGED rows "
                            "(professionalism, confidence, alignment) are voice judgement against the "
                            "guide - never blur the two. Close with the 'needs improvement' list."},
            {"type": "brand_voice_report", "channel": channel, "violations": len(violations), "agent": self.ROLE},
        )

    def _rewrite_to_brand(self, args: dict):
        """Rewrite to the brand, then VERIFY: re-run compliance on the output so what we hand
        back is confirmed clean against the dictionary, not just claimed to be."""
        copy = (args.get("copy_text") or "").strip()
        if not copy:
            return self._err("rewrite_to_brand", "copy_text required")
        channel = args.get("channel") or "general"
        audience = args.get("audience") or ""
        dictionary = self._load_dictionary()

        dict_brief = ""
        if dictionary.get("canonical_terms") or dictionary.get("avoid_terms"):
            avoid = "; ".join(f"{a['term']} -> {a.get('use_instead') or 'rephrase'}"
                              for a in dictionary.get("avoid_terms", []))
            dict_brief = ("\n\nBRAND DICTIONARY (enforce exactly):\nCanonical spellings: "
                          + ", ".join(dictionary.get("canonical_terms", []))
                          + (f"\nNever use: {avoid}" if avoid else ""))

        data = self._llm_json_ctx(
            f"Rewrite this copy to fit our brand voice for channel '{channel}'"
            f"{self._opt('audience', audience)}. Keep the MEANING identical; change how it "
            "sounds. Use our canonical spellings exactly, and replace any avoided words. "
            "Match the stored voice guide.\n" + dict_brief + f"\n\nCOPY:\n{copy[:2500]}\n\n"
            "Return JSON: {\"rewritten\": str, \"changes\": [str (what you changed and why)]}",
            recall_query=f"brand voice guidelines {channel}",
            max_tokens=2000,
        )
        rewritten = (data.get("rewritten") or "").strip()
        if not rewritten:
            return self._empty_llm("rewrite_to_brand")

        # Verify the rewrite actually complies - a rewrite that still violates the
        # dictionary is not a brand rewrite, and we should say so rather than pass it.
        remaining = self._compliance_violations(rewritten, dictionary) if dictionary else []
        self._primary_deliverable = rewritten
        return (
            {"success": True, "channel": channel, "rewritten": rewritten,
             "changes": data.get("changes"), "still_violating": remaining,
             "verified_clean": not remaining,
             "instruction": ("Show the rewritten copy in full. It was re-checked against the "
                             "dictionary and is clean." if not remaining else
                             "Show the rewrite, but flag that these dictionary violations SURVIVED "
                             f"and still need a manual fix: {remaining}. Do not call it brand-clean.")},
            {"type": "rewrite_to_brand", "channel": channel, "clean": not remaining, "agent": self.ROLE},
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
            self._publish_table(f"Copy review - {channel}",
                                ["issue", "original", "suggested_fix", "severity"], rows)
        self._auto_save(f"Copy review ({channel}): score={data.get('overall_score')}/10, "
                        f"{len(issues)} issues")
        return (
            {"success": True, "score": data.get("overall_score"), "verdict": data.get("verdict"),
             "issues_count": len(issues), "strengths": data.get("strengths")},
            {"type": "review_copy", "channel": channel, "agent": self.ROLE},
        )

    def _positioning_statement(self, args: dict):
        # Same reason as _define_voice_guide: this is us, and we know who we are.
        company = (self._company_name() or args.get("company_name") or "").strip()
        product = (args.get("product") or "").strip()
        if not company or not product:
            return self._err("positioning_statement", "company_name and product required")
        audience = args.get("audience") or ""
        category = args.get("category") or ""
        diff = args.get("key_differentiator") or ""

        web = self._search_web(f"{company} {product} positioning competitors 2026")
        data = self._llm_json_ctx(
            f"Craft positioning statements for {company} - {product}"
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
        self._publish_table(f"Positioning - {product}",
                            ["variant", "positioning", "elevator_pitch", "tagline", "best_for"], rows)
        self._store_asset(
            BRAND_POSITIONING_MEMORY_TYPE,
            f"Positioning - {product}",
            [f"{str(x.get('positioning') or '').strip()} "
             f"PITCH: {str(x.get('elevator_pitch') or '').strip()} "
             f"TAGLINE: {str(x.get('tagline') or '').strip()} "
             f"BEST FOR: {str(x.get('best_for') or '').strip()}".strip()
             for x in stmts])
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
        self._publish_table(f"Messaging framework - {product}",
                            ["element", "content", "audience_segment", "channel_fit"], rows)
        self._store_asset(
            MESSAGING_FRAMEWORK_MEMORY_TYPE,
            f"Messaging framework - {product}",
            [f"{str(i.get('element') or 'element').strip()}: "
             f"{str(i.get('content') or '').strip()} "
             f"(for {str(i.get('audience_segment') or 'anyone').strip()}, "
             f"{str(i.get('channel_fit') or 'any channel').strip()})".strip()
             for i in items])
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
        self._auto_save(f"Competitor voice: {', '.join(competitors)} - differentiation mapped")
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
        self._publish_table(f"Name/tagline options - {subject}",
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
