"""Every format the writer produces besides a long article: an edited paragraph, email
sequences, landing pages, social posts, case studies, ad copy, a content calendar and
repurposed content."""

from __future__ import annotations

import json as _json
import re

from app.core.logger import get_logger

log = get_logger(__name__)


class WriterFormatsMixin:
    """Part of ContentWriter: the shorter formats."""

    def _write_paragraph(self, topic: str, request: str):
        """A requested excerpt keeps its format through editing and export."""
        from app.agents.reply_constraints import reply_word_range

        job = getattr(self, "_job", None)
        earlier = "\n".join(getattr(job, "earlier_requests", []) or [])
        sources = f"Earlier founder briefs:\n{earlier}\n\nCurrent brief (overrides earlier):\n{request}"
        span = reply_word_range(request)
        # Founder-supplied facts only: the structured research flag, or an exercise the
        # founder called fictional (company context would be the wrong company's facts).
        supplied_only = (not self._external_research_allowed({})
                         or bool(re.search(r"\bfictional\b", sources, re.I)))
        instruction = (
            "Write the requested finished paragraph. Return JSON with one key: paragraph. "
            "One connected paragraph only, no title, lists, notes or operational instructions. "
            "Use the supplied facts; an earlier generated draft is not factual evidence. "
            "Preserve names, exact requested ending, and word range. Every sentence must add "
            "useful explanation. Develop why the supplied steps matter to the reader without "
            "inventing capabilities, methods, guarantees, customer experiences or results. "
            "Do not turn a written estimate into a promise of no surprises, a fixed final "
            "bill or guaranteed repairability. Describe what it helps the reader decide. "
            "Use plain verbs and address the reader directly where appropriate. Avoid "
            "ceremonial openings and abstract business language. Do not add a slogan or "
            "force fragments, rhetorical questions or contractions. A connected paragraph "
            "contains several complete sentences, not one sentence joined by commas and "
            "semicolons. Split a sentence that carries several separate ideas; keep each "
            "sentence under 40 words. Do not add intermediate service decisions or extra "
            "inspection methods that the brief did not supply."
            " Keep the named subject/company from the earlier brief when revising the same "
            "piece. A photo may show visible damage; never say it confirms joint tightness, "
            "hidden damage or replaces an in-person check. Return article text only: no "
            "AI status, detector claims or quality notes inside the paragraph."
        )
        data = self._llm_json_ctx(instruction, sources, max_tokens=1600, writing="draft",
                                  include_company_context=not supplied_only, critique_copy=False)
        draft = str(data.get("paragraph") or "").strip()
        if not draft:
            return self._empty_llm("write_blog_post")
        # Review against the founder's facts, not a stylistic detector score.
        reviewed = self._llm_json_ctx(
            instruction + " Edit the candidate below. For this review return JSON keys in "
            "this order: unsupported_claims (quotes lacking support in the founder briefs), "
            "style_issues (quotes that are filler, stiff or repetitive), paragraph (the full "
            "corrected text). Do the checks BEFORE rewriting. A plausible business practice "
            "is still unsupported if the brief never established it. Explain implications "
            "of the supplied facts without describing extra inspection steps or services. "
            "Replace formal noun phrases with plain verbs, keep causal explanation and "
            "remove repetition. Count words before returning.",
            sources + f"\n\nCandidate, NOT a factual source:\n{draft}",
            max_tokens=1600, include_company_context=not supplied_only, critique_copy=False)
        revised = str(reviewed.get("paragraph") or "").strip()
        if revised:
            draft = revised
        if span and not span[0] <= len(draft.split()) <= span[1]:
            fitted = self._llm_json_ctx(
                instruction + f" The candidate has {len(draft.split())} words; revise it to "
                f"{span[0]} to {span[1]} words. Add explanation only from the brief when "
                "expanding. Return JSON with paragraph.",
                sources + f"\n\nCandidate, NOT a factual source:\n{draft}",
                max_tokens=1600, include_company_context=not supplied_only, critique_copy=False)
            candidate = str(fitted.get("paragraph") or "").strip()
            if candidate and span[0] <= len(candidate.split()) <= span[1]:
                draft = candidate
        draft = " ".join(draft.split())
        if any(len(sentence.split()) > 45 for sentence in re.split(r"[.!?]+\s+", draft)):
            edited = self._llm_json_ctx(
                instruction + " The candidate contains a run-on sentence. Split it at the "
                "idea boundaries into complete sentences, each under 40 words. Preserve "
                "the existing meaning and final sentence. Return JSON with paragraph.",
                sources + f"\n\nCandidate, NOT a factual source:\n{draft}",
                max_tokens=1600, include_company_context=not supplied_only, critique_copy=False)
            candidate = " ".join(str(edited.get("paragraph") or "").split())
            if (candidate and (not span or span[0] <= len(candidate.split()) <= span[1])
                    and all(len(s.split()) <= 45 for s in re.split(r"[.!?]+\s+", candidate))):
                draft = candidate
        # The same gate as every long-form piece: code checks, one audit, and an
        # auto-prompted fix only when something failed.
        gated = self._quality_gate(draft, brief=instruction, material=sources,
                                   sources=f"{sources}\n{getattr(self, '_task', '') or ''}",
                                   request=request,
                                   normalize=lambda md: " ".join((md or "").split()))
        final_report = gated[1] if gated else {"editorial_status": "unavailable",
                                                "editorial_issues": []}
        draft = gated[0] if gated else draft
        self._primary_deliverable = draft
        self._keep(self._files.write_doc(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=topic, markdown=draft))
        count = len(draft.split())
        return (
            {"success": True, "content": draft, "word_count": count,
             "quality": {"editorial_status": final_report.get("editorial_status"),
                         "editorial_issues": final_report.get("editorial_issues", [])},
             "word_count_met": not span or span[0] <= count <= span[1],
             "instruction": "Return this exact finished paragraph. No title, introduction, "
                            "QA notes or word-count label. It is a draft, not a completed external action."},
            {"type": "write_blog_post", "topic": topic, "agent": self.ROLE,
             "article": {"markdown": draft, "title": topic,
                         "writer": (getattr(self, "node", None) or {}).get("name") or "",
                         "word_count": count, "notes": (
                             [] if final_report.get("editorial_status") == "reviewed" else
                             ["Final editorial review still needs revision; this draft is not cleared for publication."]
                             + [f"Still open: {i}" for i in final_report.get("editorial_issues", [])[:3]])}},
        )

    def _write_email_sequence(self, args: dict):
        purpose = (args.get("purpose") or "").strip()
        if not purpose:
            return self._err("write_email_sequence", "purpose required")
        count = args.get("emails_count") or "3"
        audience = args.get("audience") or ""
        product = args.get("product") or ""
        tone = args.get("tone") or "professional"

        data = self._llm_json_ctx(
            f"Draft a {count}-email {purpose} sequence"
            f"{self._opt('product', product)}"
            f"{self._opt('audience', audience)}, tone: {tone}.\n"
            "Return JSON: {\"emails\": [{\"email_number\": int, \"subject_line\": str, "
            "\"preview_text\": str, \"body\": str (full email copy), "
            "\"cta_text\": str, \"cta_url_placeholder\": str, \"send_day\": str}]}",
            recall_query=f"email sequence {purpose} brand voice",
            max_tokens=3200, writing="draft",
        )
        emails = data.get("emails") or []
        if not emails:
            return self._empty_llm("write_email_sequence")

        # The bodies are the part a human reads - run them through the batch gate so the
        # sequence doesn't land sounding generated. Subject lines are too short to gate.
        bodies = self._humanize_items([e.get("body") or "" for e in emails],
                                      destination="cold_email")
        from app.services.content.claim_checks import ended_offers
        for e, b in zip(emails, bodies):
            # An offer whose date has passed goes, as it does from a post.
            e["body"] = self._drop_sentences(b, ended_offers(b))[0] if ended_offers(b) else b

        rows = [[e.get("email_number"), e.get("subject_line"), e.get("preview_text"),
                 e.get("body"), e.get("cta_text"), e.get("cta_url") or e.get("cta_url_placeholder"),
                 e.get("send_day")] for e in emails]
        self._publish_table(f"Email sequence - {purpose}",
                            ["email_number", "subject_line", "preview_text", "body", "cta_text", "cta_url", "send_day"], rows)
        self._auto_save(f"Email {purpose} sequence: {len(emails)} emails, tone={tone}")
        return (
            {"success": True, "purpose": purpose, "email_count": len(emails), "emails": emails,
             "subjects": [e.get("subject_line") for e in self._sample(emails)]},
            {"type": "write_email_sequence", "purpose": purpose, "agent": self.ROLE},
        )

    def _write_landing_page(self, args: dict):
        """Blake no longer writes pages — Sage owns them. Hard refuse if called."""
        return (
            {
                "error": (
                    "Landing pages / homepages are owned by Sage (demand_gen_specialist) "
                    "end-to-end — not the content writer. Re-route to demand_gen_specialist."
                ),
                "refused": True,
                "correct_role": "demand_gen_specialist",
            },
            {
                "type": "error",
                "tool": "write_landing_page",
                "message": "landing pages belong to demand_gen_specialist",
            },
        )

    def _write_social_posts(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return self._err("write_social_posts", "topic required")
        platforms = args.get("platforms") or ["LinkedIn", "Twitter"]
        audience = args.get("audience") or ""
        language = (args.get("language") or "").strip()
        # Publishing language from the explicit arg or the brief - Hinglish chat is not
        # a request for Hinglish posts.
        from app.agents.language_pref import publish_register
        pub = publish_register(f"{language} {topic} {audience}")

        data = self._llm_json_ctx(
            self._social_instruction(topic, platforms, args.get("posts_per_platform") or "2",
                                     args.get("tone") or "engaging", audience, language, pub),
            recall_query=f"social posts {topic} brand voice",
            max_tokens=2800, writing="draft", critique_copy=False,
        )
        posts = data.get("posts") or []
        if not posts:
            return self._empty_llm("write_social_posts")

        # Every requested channel, and no invented link, before anything else reads them.
        source = f"{getattr(self, '_task', '')}\n{topic}"
        posts = self.ensure_social_platforms(posts, platforms, topic=topic)
        posts = self.ground_social_urls(posts, source)
        # Grown one at a time, then humanised - every stage that writes prose puts the
        # tells back - and only then checked for links, language and length.
        posts = self.grow_thin(posts, self.post_targets(), topic)
        posts = self.humanize_social(posts)
        posts = self.dedupe_within_platform(posts)
        # Read as a set once it is all written - see edit_social_set.
        # The critic reads each post once, finished - not the draft and then the grown copy again -
        # and before the set's editor and judge, so the last word is the stronger reader's.
        if not self._task_targets_foreign_site():   # judged against who WE are, so not for another brand
            posts = self._improve_copy_fields(posts, topic=topic, claims=False)
        posts = self.edit_social_set(posts, topic)
        posts = self.ground_social_urls(posts, source)
        posts = self.ensure_publish_language(posts, topic)

        # The platform's limit applies whoever wrote the post (Quinn's path enforces it too).
        over = self.enforce_post_limits(posts, self.account_post_limits())
        trimmed: list = []
        if over:
            posts, over, trimmed = self._fit_social_limits(posts, over, topic)

        # Figures and waitlists we hold nothing for are cut and reported; claims about us
        # that our sources do not support are reported for the founder to decide.
        removed_claims = self.drop_invented_specifics(posts)
        unsourced = self.ensure_sourced(posts, topic)
        if unsourced:
            log.info(f"unsourced claims in {len(unsourced)} post(s) for '{topic}'")
        self.fill_post_fields(posts)
        return self._social_result(topic, platforms, posts, over, trimmed, unsourced,
                                   removed_claims)

    def _social_instruction(self, topic: str, platforms: list, per_platform: str, tone: str,
                            audience: str, language: str, pub: str) -> str:
        """The writing brief for a set of posts: brand voice, the shared social shape,
        language rules for the publishing register, and the JSON contract."""
        brand_ctx = self._extra_llm_context(f"social posts {topic} brand voice")
        brand = (f"\n\n{brand_ctx}\nFollow the brand voice EXACTLY - match the tone, "
                 "vocabulary, personality above.\n") if brand_ctx else ""
        # The same shape brief Quinn writes to: platform-appropriate length, no tagline
        # on every post.
        brand += "\n\n" + self.social_shape_brief(recent=self.recent_post_openings()) + "\n"
        if self._research_handoff_from_task():
            brand += ("\nGround every claim in the RESEARCH HANDOFF in the evidence. Prefer "
                      "its angles. Do NOT invent metrics or case studies that are not there.\n")
        profile = (self._company_profile_line() or "").strip()
        product_line = f"\nCompany grounding: {profile}\n" if profile else ""
        return (
            f"Create {per_platform} social media posts per platform for topic '{topic}' "
            f"on {', '.join(platforms)}{f', audience: {audience}' if audience else ''}, "
            f"tone: {tone}.\n"
            f"{product_line}"
            "CRITICAL WRITING RULES:\n"
            "- Write like a REAL human founder/marketer, NOT like AI. No corporate fluff.\n"
            "- Match the audience's register. Contractions and informal language are "
            "optional. Connect sentences naturally without forcing fragments. Open with "
            "one plain, strong sentence that says the point - not a gimmick hook.\n"
            "- No em dashes or en dashes.\n"
            "- Cut anything that is there to sound a certain way rather than to say "
            "something. If a phrase can be deleted and only polish is lost, delete it.\n"
            "- Sound like a person sharing genuine insight, not a press release.\n"
            "- Use specific supplied details; explain their consequence for this reader.\n"
            "- The 'copy' field is the caption ONLY - never wrap it as a report, never "
            "include meta lines about the task or its delivery.\n"
            f"{self._social_language_rules(pub, language, topic)}"
            f"{brand}"
            "Return JSON: {\"posts\": [{\"platform\": str, \"post_number\": int, "
            "\"copy\": str, \"hashtags\": str, \"cta\": str, \"format_hint\": str "
            "(e.g. carousel, single image, text-only, video)}]}"
        )

    @staticmethod
    def _social_language_rules(pub: str, language: str, topic: str) -> str:
        from app.agents.language_pref import publish_language_instruction
        if pub == "hi":
            return (
                "\nLANGUAGE (non-negotiable):\n"
                "- Write EVERY caption in natural native Hindi (Devanagari script).\n"
                "- Sound like a real Indian founder on Instagram - short, spoken, punchy.\n"
                "- FORBIDDEN: textbook explainers, English paragraphs with Hindi words "
                "sprinkled, spreadsheet/export tone.\n"
                "- One clear hook. Specific product truth from the company profile. "
                "Personality. No fluff.\n"
                "- Hashtags can mix; the body must be Devanagari Hindi.\n"
            )
        if pub == "hinglish":
            return (
                "\nLANGUAGE (non-negotiable):\n"
                "- Write EVERY caption in Hinglish (Hindi in Roman / Latin letters) - "
                "they asked for that.\n"
                "- FORBIDDEN: switching into देवनागरी; English corporate brochure tone.\n"
                "- Short, spoken, punchy. One clear hook. Product truth from the "
                "company profile only.\n"
            )
        if language:
            return (f"\nLANGUAGE: write the post copy in {language}. Match native register "
                    "for that language - not a stiff translation from English.\n")
        return "\n" + publish_language_instruction(topic) + "\n"

    def _fit_social_limits(self, posts: list, over: list, topic: str):
        """(posts, still_over, trimmed): one rewrite of the posts over their platform's
        limit, then a hard trim for any still over - a post one character over the cap is
        a rejection, not a draft."""
        detail = "; ".join(
            f"{o['platform']} is {o['actual']} characters against a {o['limit']} limit "
            f"- rewrite it to land under {int(o['limit'] * 0.9)}" for o in over)
        retry = self._llm_json_ctx(
            f"These posts cannot be published as written: {detail}.\n"
            "Rewrite ONLY those, same point and same voice, short enough WITH their "
            "hashtags. Cut the sentence, not the hashtags.\n"
            f"The posts: {_json.dumps(posts)[:2500]}\n"
            'Return JSON: {"posts": [{"platform": str, "post_number": str, '
            '"copy": str, "hashtags": str, "cta": str, "format_hint": str}]}',
            recall_query=f"social posts {topic}",
            max_tokens=2800, critique_copy=False,
        )
        if retry.get("posts"):
            posts = self.merge_rewrite(posts, retry["posts"], [o["platform"] for o in over],
                                       [i for i, p in enumerate(posts) if isinstance(p, dict) and p.get("over_limit_by")])
            posts = self.strip_social_dashes(posts)
        limits = self.account_post_limits()
        over = self.enforce_post_limits(posts, limits)
        trimmed: list = []
        if over:
            trimmed = self.fit_to_limit(posts, limits)
            over = self.enforce_post_limits(posts, limits)
        return posts, over, trimmed

    def _social_result(self, topic: str, platforms: list, posts: list, over: list,
                       trimmed: list, unsourced: list, removed_claims: list):
        rows = [[p.get("platform"), p.get("post_number"), p.get("copy"),
                 p.get("hashtags"), p.get("cta"), p.get("format_hint")] for p in posts]
        self._publish_table(f"Social posts - {topic}",
                            ["platform", "post_number", "copy", "hashtags", "cta", "format_hint"],
                            rows)
        self._auto_save(f"Social posts for '{topic}': {len(posts)} posts across "
                        f"{', '.join(platforms)}")
        if unsourced:
            instruction = ("Present the posts. Then, because unsourced_claims is set: name the "
                           "post and quote the exact words. Those are claims about US that our "
                           "own site and notes do not support, and only the founder can "
                           "confirm or cut them. Do not call them minor.")
        elif removed_claims:
            instruction = ("Before the posts, say that these sentences were cut because nothing "
                           "on file backs them or the offer they name has ended, and quote them: "
                           + "; ".join(" | ".join(r["removed"][:3])
                                       for r in removed_claims)[:600])
        else:
            instruction = None
        return (
            {"success": True, "topic": topic, "posts_count": len(posts), "posts": posts,
             "over_limit": over or None,
             "trimmed_to_fit": trimmed or None,
             "unsourced_claims": unsourced or None,
             "removed_claims": removed_claims or None,
             "status": "DRAFT - needs user approval before publishing",
             "instruction": instruction},
            {"type": "write_social_posts", "topic": topic, "agent": self.ROLE},
        )

    def _write_case_study(self, args: dict):
        client = (args.get("client_name") or "").strip()
        problem = (args.get("problem") or "").strip()
        solution = (args.get("solution") or "").strip()
        # A placeholder is a missing fact, not a value: without the real client, problem
        # and solution a case study can only be invented.
        missing = [n for n, v in (("client_name", client), ("problem", problem),
                                  ("solution", solution)) if self._is_placeholder(v)]
        if missing:
            return self._err(
                "write_case_study",
                f"{', '.join(missing)} came through as a placeholder, not a real value. A "
                "case study is customer-facing proof, so ask the founder for the actual "
                "client, what they came in with, and what we did - and do not write it "
                "until they answer.")
        results = args.get("results") or ""
        industry = args.get("industry") or ""

        data = self._llm_json_ctx(
            f"Write a case study for {client}{f' ({industry})' if industry else ''}.\n"
            f"Problem: {problem}\nSolution: {solution}\n"
            f"Results: {results or '(none supplied)'}\n"
            # Only the supplied facts, at the length they support: filling space here
            # means inventing customer-facing proof.
            "\nEverything about this client comes from the four lines above. Do not invent "
            "their history, their founding story, their dealer network, their "
            "certifications, their delivery times or their product specifications: a case "
            "study is customer-facing proof, and a prospect can check it. Where a detail "
            "was not supplied, leave it out rather than filling the space.\n"
            + ("The results were NOT supplied. Do not describe outcomes at all - not in "
               "numbers and not in vague words that read as findings while saying nothing. "
               "Write the sections you can "
               "support and put a single line where the results belong saying the figures "
               "are still needed.\n" if not str(results).strip() else
               "Use only the results given, exactly as given - never round them up, extend "
               "the timeframe, or add a metric that was not provided.\n")
            + "Write to the length the supplied facts support, and no further.\n"
            "Return JSON: {\"sections\": [{\"section\": str (overview/challenge/solution/results/"
            "testimonial/cta), \"heading\": str, \"content\": str}], "
            "\"headline\": str, \"summary\": str}",
            recall_query=f"case study {client} brand voice",
            max_tokens=3000, writing="draft",
        )
        sections = data.get("sections") or []
        if not sections:
            return self._empty_llm("write_case_study")

        rows = [[s.get("section"), s.get("heading"), s.get("content")] for s in sections]
        self._publish_table(f"Case study - {client}", ["section", "heading", "content"], rows)

        # Prose a prospect reads: the quality gate and a real .md, like any long-form piece.
        title = f"Case study - {client}"
        body = "\n\n".join(f"## {s.get('heading')}\n\n{s.get('content')}" for s in sections)
        report = self._check_and_publish(title, body, target_words=self._target_words())
        content = f"# {data.get('headline') or client}\n\n{report['final'] if report else body}"
        if not report:
            # The gate saves the .md when it runs; without it the piece is still saved.
            self._keep(self._files.write_doc(
                self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
                title=title, markdown=content))
        self._primary_deliverable = content

        self._auto_save(f"Case study for '{client}': {len(sections)} sections")
        result = {"success": True, "client": client, "headline": data.get("headline"),
                  "sections_count": len(sections), "content": content,
                  "instruction": "Show this full case study to the user verbatim."}
        result["quality"] = self._quality_summary(report)
        if report and report.get("unsourced_claims"):
            result["unsourced_claims"] = report["unsourced_claims"]
        if not report:
            result["instruction"] += (" The quality checks did not run on it, so do not "
                                      "describe it as checked.")
        return (result, {"type": "write_case_study", "client": client, "agent": self.ROLE})

    def _write_ad_copy(self, args: dict):
        channel = (args.get("channel") or "").strip()
        product = (args.get("product") or "").strip()
        if not channel or not product:
            return self._err("write_ad_copy", "channel and product required")
        audience = args.get("audience") or ""
        angle = args.get("angle") or "benefit-led"
        variants = args.get("variants") or "3"

        data = self._llm_json_ctx(
            f"Write {variants} ad copy variants for {channel}, product: '{product}'"
            f"{self._opt('audience', audience)}, angle: {angle}.\n"
            "Return JSON: {\"variants\": [{\"variant\": int, \"headline\": str, "
            "\"description\": str, \"cta\": str, \"hook\": str}]}",
            recall_query=f"ad copy {channel} {product} brand voice", writing="draft",
        )
        vs = data.get("variants") or []
        if not vs:
            return self._empty_llm("write_ad_copy")

        rows = [[v.get("variant"), v.get("headline"), v.get("description"),
                 v.get("cta"), v.get("hook")] for v in vs]
        self._publish_table(f"Ad copy - {product} ({channel})",
                            ["variant", "headline", "description", "cta", "hook"], rows)
        self._auto_save(f"Ad copy for '{product}' on {channel}: {len(vs)} variants, angle={angle}")
        return (
            {"success": True, "channel": channel, "variants_count": len(vs), "variants": vs},
            {"type": "write_ad_copy", "channel": channel, "product": product, "agent": self.ROLE},
        )

    def _content_calendar(self, args: dict):
        weeks = args.get("weeks") or "4"
        channels = args.get("channels") or ["blog", "LinkedIn", "email"]
        themes = args.get("themes") or []
        frequency = args.get("frequency") or "3x/week"

        data = self._llm_json_ctx(
            f"Create a {weeks}-week content calendar, posting {frequency} "
            f"across {', '.join(channels)}"
            f"{self._opt_list('themes', themes)}.\n"
            "Return JSON: {\"entries\": [{\"week\": int, \"day\": str, \"channel\": str, "
            "\"content_type\": str, \"topic\": str, \"headline\": str, \"status\": str, "
            "\"notes\": str}]}",
            recall_query="content calendar themes",
            max_tokens=3200,
        )
        entries = data.get("entries") or []
        if not entries:
            return self._empty_llm("content_calendar")

        rows = [[e.get("week"), e.get("day"), e.get("channel"), e.get("content_type"),
                 e.get("topic"), e.get("headline"), e.get("status"), e.get("notes")] for e in entries]
        self._publish_table(f"Content calendar - {weeks} weeks",
                            ["week", "day", "channel", "content_type", "topic", "headline", "status", "notes"], rows)
        self._auto_save(f"Content calendar: {weeks} weeks, {len(entries)} entries, freq={frequency}")
        saved = self._push_to_product_calendar(entries, default_status="draft")
        return (
            {"success": True, "weeks": weeks, "entries_count": len(entries),
             "calendar_items_saved": len(saved),
             "instruction": "Draft slots are on the Marketing Calendar (Planner). Quinn can schedule them."},
            {"type": "content_calendar", "weeks": weeks, "agent": self.ROLE,
             "calendar_items_saved": len(saved)},
        )

    def _repurpose_content(self, args: dict):
        source = (args.get("source_content") or "").strip()
        targets = args.get("target_formats") or []
        if not source or not targets:
            return self._err("repurpose_content", "source_content and target_formats required")
        # A one-paragraph revision that names no other format was already sent to the
        # paragraph editor by _execute_extra; whatever reaches here keeps its own format.
        source_fmt = args.get("source_format") or "content"

        data = self._llm_json_ctx(
            f"Repurpose this {source_fmt} into {', '.join(targets)}:\n\n{source}\n\n"
            "Return JSON: {\"repurposed\": [{\"format\": str, \"title\": str, "
            "\"content\": str (full text), \"platform_notes\": str}]}",
            recall_query=f"repurpose {source_fmt} brand voice",
            max_tokens=3200, writing="draft",
        )
        items = data.get("repurposed") or []
        if not items:
            return self._empty_llm("repurpose_content")

        rows = [[i.get("format"), i.get("title"), i.get("content"),
                 i.get("platform_notes")] for i in items]
        self._publish_table(f"Repurposed content - {source_fmt}",
                            ["format", "title", "content", "platform_notes"], rows)
        self._auto_save(f"Repurposed {source_fmt} into {len(items)} formats: {', '.join(targets)}")
        return (
            {"success": True, "source_format": source_fmt, "repurposed_count": len(items),
             "repurposed": items,
             "instruction": "Show the full repurposed copy, not only the number of pieces."},
            {"type": "repurpose_content", "source_format": source_fmt, "agent": self.ROLE},
        )
