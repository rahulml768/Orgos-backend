"""Blake - Content Writer.

Produces real content assets: blog posts, email sequences, social media posts,
case studies, and ad copy. Tables export as CSV/XLSX; long-form pieces as .md.
Blake does NOT own landing pages / homepages (Sage / demand_gen_specialist),
SEO keyword research (Reese), or brand voice guidelines (Skylar).
Decisions and their history: docs/content-writer-decisions.md.
"""

from __future__ import annotations

import json as _json
import re
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urljoin, urlparse

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent, count_words
from app.core.logger import get_logger
from app.agents.marketing.brand_voice_specialist import (
    BRAND_POSITIONING_MEMORY_TYPE,
    BRAND_VOICE_MEMORY_TYPE,
    MESSAGING_FRAMEWORK_MEMORY_TYPE,
    VOICE_GUIDE_CHARS,
)

log = get_logger(__name__)

_SOCIAL_FORMAT = r"\b(?:linkedin|twitter|tweets?|instagram|facebook|social|x post)\b"
#: SERP study limits: pages read concurrently, each bounded in time and size, and the
#: whole study bounded so a slow result page cannot hold up the article.
_SERP_MAX_BYTES = 2_000_000
_SERP_DEADLINE = 20.0


class ContentWriter(ContentBaseAgent):

    ROLE = "content_writer"
    # Room for the client's own pages (~7.5k chars) and the web research after them.
    _EVIDENCE_CHARS = 18000

    @staticmethod
    def _predictability_enabled() -> bool:
        # Detector-driven paragraph searches are opt-in for the writer. The last
        # editor selects for supported, useful prose, not a lower proxy score.
        import os
        return os.getenv("PREDICTABILITY_PASS", "").strip().lower() in {"1", "true", "on"}

    def _finalize_content(self, report: dict, *, sources: str,
                          target_words: int | None = None, keywords: list | None = None) -> dict:
        from app.services.content.editorial_review import review_copy, constraints
        job = getattr(self, "_job", None)
        request = getattr(job, "request", "") or getattr(self, "_task", "")
        earlier = "\n".join(getattr(job, "earlier_requests", []) or [])
        evidence = f"{earlier}\n{sources}".strip()
        original = report["final"]
        try:
            names = [n for n in self._editor_company_names(sources) if n]
        except Exception:
            names = []
        result = review_copy(original, request=request, sources=evidence,
                             complete=self._editorial_json, target=target_words,
                             keywords=list(keywords or []), names=names)
        final = result.text
        report["final"] = final
        report["editorial_status"] = result.status
        report["editorial_issues"] = list(result.issues)
        report["editorial_rounds"] = result.rounds
        report["repetition"] = result.repetition
        # Editorial issues include readability and format, not just unsupported facts,
        # so only the audit's unsupported blocks bear on fabrication - and an audit that
        # did not run leaves the fabrication gate's own result standing.
        if result.status in ("reviewed", "needs_revision"):
            report["fabrication_clean"] = (bool(report.get("fabrication_clean", True))
                                           and result.unsupported == 0)
        report["keywords_missing"] = self._missing_keywords(final, keywords or [])
        report["placeholders"] = len(re.findall(r"\[PLACEHOLDER[^\]]*\]", final))
        report["word_count"] = len(final.split())
        report["word_count_target"] = target_words
        report["word_count_met"] = not any(i.startswith("Length is") for i in constraints(final, request, target_words))
        if final != original:
            report.update(self._quality.measure_final(final))
            report["grammar_verified"] = False
            report["meaning_verified"] = False
            report["grammar_status"] = report["meaning_status"] = "needs_recheck"
            report["passed"] = False
        if result.status != "reviewed" or report["keywords_missing"] or report["placeholders"]:
            report["passed"] = False
        return report

    def _editorial_json(self, system: str, user: str, *, max_tokens: int = 6000) -> dict:
        from app.services.content.prose_model import EDITOR_PROVIDERS
        return self._prose_json(system, user, max_tokens=max_tokens, providers=EDITOR_PROVIDERS)

    def llm_json(self, instruction: str, evidence: str = "", *, max_tokens: int = 1800) -> dict:
        # Nested writing calls do not inherit the employee's specialty prompt.
        # Apply the same editorial standard to every format and revision.
        instruction += (
            "\nEDITORIAL STANDARD for prose fields: Write for this reader's actual "
            "question. Develop one clear point using supplied facts and explain why it "
            "matters. Prefer concrete nouns and plain verbs. Cut repeated ideas, generic "
            "introductions and empty praise. Let sentence and paragraph length follow "
            "the thought; do not force punchy fragments, slang or contrarian opinions. "
            "Do not invent personal experience or details to "
            "sound human. Preserve the requested language, format, facts and exact CTA. "
            "Keep AI scores and process commentary out of the content itself."
        )
        return super().llm_json(instruction, evidence, max_tokens=max_tokens)

    def _specialty_brief(self) -> str:
        return (
            "You are the Content Writer - PRODUCE finished content, not outlines.\n"
            "DO NOT: landing pages / homepages / lead-capture pages (Sage owns those "
            "end-to-end - refuse and say so if asked), keyword research (Reese), brand "
            "voice rules (Skylar), campaigns (Parker), paid ads (Kai/Logan), live email "
            "sends (Elliot), or live social posts (Quinn).\n"
            "DO: blog posts, email sequences, social post drafts, case studies, ad copy, "
            "content calendars, repurposing.\n"
            "HUMAN-TOUCH WRITING (non-negotiable for ALL content):\n"
            "- Start with the reader's actual situation and the useful point they need. "
            "Let structure follow the explanation, not a repeated hook/problem/solution/CTA "
            "template. Never open a section by restating its heading.\n"
            "- Follow the requested format and word range before any default house style. "
            "A single paragraph stays a single paragraph, including on revisions.\n"
            "- Explain one useful point using the supplied facts and a clear consequence "
            "for this reader. Each sentence should add information or develop the reasoning.\n"
            "- Use conversational language where the audience calls for it. Let sentence "
            "length follow the thought; never force fragments, contractions, rhetorical "
            "questions or a punchy opening into every piece.\n"
            "- Never invent personal experience, customer stories or observations to sound "
            "authentic. If the evidence is thin, be specific about the proposed process.\n"
            "- Take a position or explain a trade-off when the evidence supports it. "
            "Balanced, formal or technical writing is appropriate when the reader needs it.\n"
            "- Cut any phrase that is there for register rather than meaning. The test is "
            "deletion: if it can go and the sentence loses nothing but polish, it was "
            "sounding a note, not saying something. Work from that test, never from a list "
            "of banned words - given a list you write around it and keep the same voice.\n"
            "- Use supplied details and plain verbs. Never add typos, fake anecdotes, "
            "forced slang or random fragments to chase a detector score.\n"
            "- Deliver the finished copy first, then the tool's exact user_note about AI "
            "measurement. Aim for 25%, maximum 30% on a configured independent detector. "
            "Never invent a percentage or claim human authorship. If the user explicitly "
            "requests copy only, keep measurement metadata separate from their copy.\n"
            "- Social posts should sound like a founder sharing something they believe, not a PR team.\n"
            "- LANGUAGE: speak to the founder in their register. Captions and words on "
            "the image are English unless they asked for Hindi or Hinglish copy. Never "
            "upgrade Hinglish chat into देवनागरी captions."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        if self.provider_connected("wordpress"):
            parts.append("WordPress connected")
        if self.provider_connected("canva"):
            parts.append("Canva connected")
        try:
            # search_by_type, not similarity. An unscoped search for these words returns
            # the brand PROFILE when no voice guide exists, so this line reported a guide
            # ON FILE for companies that had never had one written.
            rows = self._memory.search_by_type(
                self.company_id, "brand voice guidelines tone",
                BRAND_VOICE_MEMORY_TYPE, limit=1)
            if rows:
                parts.append("brand voice guide ON FILE - match tone")
            elif not parts:
                return "no brand voice guide yet - recall or ask Skylar"
        except Exception:
            pass
        return ", ".join(parts) if parts else ""

    def _extra_llm_context(self, recall_query: str) -> str:
        # Every write tool gets the company's voice (Skylar) and strategy (Sterling) here.
        parts: list[str] = []
        try:
            rows = self._memory.search_by_type(
                self.company_id, "brand voice guidelines tone",
                BRAND_VOICE_MEMORY_TYPE, limit=2)
            # The guide in full (VOICE_GUIDE_CHARS), not a memory snippet: a rule cut off
            # mid-sentence is a missing rule.
            lines = [(r.get("content") or "").strip()[:VOICE_GUIDE_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                parts.append("BRAND VOICE (follow):\n" + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())

        # Product-level positioning and messaging, recalled by what is being written, so
        # agreed brand work is built on rather than redone.
        for mem_type, label in (
            (BRAND_POSITIONING_MEMORY_TYPE, "POSITIONING already agreed"),
            (MESSAGING_FRAMEWORK_MEMORY_TYPE, "MESSAGING FRAMEWORK already agreed"),
        ):
            try:
                rows = self._memory.search_by_type(
                    self.company_id, recall_query or "positioning messaging",
                    mem_type, limit=1)
            except Exception:
                continue
            found = [(r.get("content") or "").strip()[:VOICE_GUIDE_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if found:
                parts.append(
                    f"{label} (build on it, do not restate it differently):\n"
                    + "\n".join(found))
        return "\n\n".join(parts)

    def _capability_families(self) -> dict:
        """Blake's tools grouped by the job the writing does. A tool that does two jobs
        is listed in both families, so a spanning ask still finds it; the rest are one
        open_toolkit call away."""
        return {
            "LONGFORM": (
                "long-form prose that gets published - articles, blog posts, case "
                "studies, and pushing a finished draft live",
                # write_case_study is also CONVERSION (a case study is proof that sells);
                # repurpose_content lands here too when it spins existing work into an article.
                ("write_blog_post", "write_blog_series", "write_case_study",
                 "publish_blog_post", "repurpose_content"),
            ),
            "CONVERSION": (
                "copy written to make someone act - ads, email sequences and case "
                "studies that sell or nurture. NOT full landing/homepages (Sage).",
                ("write_ad_copy", "write_email_sequence",
                 "write_case_study", "repurpose_content"),
            ),
            "SOCIAL": (
                "short social copy and turning existing work into new formats",
                ("write_social_posts", "repurpose_content", "content_calendar"),
            ),
            "PLANNING": (
                "deciding what gets written and when, rather than writing it - the "
                "calendar and cadence across channels",
                ("content_calendar",),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "request_image",
                "Get the branded image for a post you have written. Goes straight to the "
                "creative designer with your exact words and returns the asset id. A post "
                "that reaches the founder without a picture is half a deliverable, and "
                "they rarely think to ask - they said what they wanted said, and a "
                "picture is part of saying it. Not for a blog, an email or a page: those "
                "carry their own art.",
                {
                    "headline": {"type": "string",
                                 "description": "The exact words for the image - two "
                                                "short lines, separated by a newline. "
                                                "This is NOT the post copy, it is the "
                                                "line on the picture. English, unless "
                                                "the founder asked for Hindi or Hinglish "
                                                "copy."},
                    "subline": {"type": "string",
                                "description": "One supporting line, concrete, in the "
                                               "company's own language."},
                    "platform": {"type": "string",
                                 "description": "linkedin, twitter, instagram - decides "
                                                "the dimensions."},
                    "request": {"type": "string",
                                "description": "The FOUNDER's own words about the "
                                               "PICTURE, if they said any. Leave out "
                                               "when they said nothing about it."},
                },
                ["headline"],
            ),
            tool(
                "write_blog_post",
                "Write ONE full long-form article: SEO-aware, on-brand, with headers, intro, body, CTA. "
                "For more than one article in the same ask, use write_blog_series instead. "
                "Exports the structure as CSV/xlsx AND a humanised .md (passes a human-touch gate: "
                "grammar fixed, de-AI'd, reads human-written - meaning unchanged).",
                {
                    "topic": {"type": "string",
                              "description": "The founder's topic or headline, exactly as "
                                             "they wrote it"},
                    "target_keyword": {"type": "string"},
                    "secondary_keywords": {"type": "array", "items": {"type": "string"},
                                           "description": "EVERY other keyword the founder "
                                                          "listed, copied from their message"},
                    "audience": {"type": "string"},
                    "tone": {"type": "string", "description": "e.g. professional, conversational, bold"},
                    "word_count": {"type": "string", "description": "e.g. 800, 1200, 1500"},
                    "destination": {"type": "string",
                                    "description": "WHERE it will be published - changes the voice: "
                                    "'blog' (own blog, engaging), 'website' (own site page, concise/"
                                    "conversion), 'third_party' (guest post on another site, neutral/"
                                    "authoritative, no salesy tone). Default blog."},
                    "external_research": {"type": "boolean",
                                          "description": "false when the founder said to use "
                                                         "only the information they gave, or "
                                                         "not to browse or research. Default "
                                                         "true."},
                },
                ["topic"],
            ),
            tool(
                "write_blog_series",
                "Write SEVERAL full articles at once - any ask for two or more blogs. Each article "
                "is researched and written on its own in the background and posted into this chat "
                "the moment it is finished, with its .md file. A single researched article takes "
                "two to three minutes, so several are never written inside one reply. Give every "
                "article its own distinct angle; do not write one topic five times. Reply that "
                "they are being written and will arrive here one by one - do not paste articles "
                "yourself and do not claim any is finished.",
                {
                    "articles": {"type": "array", "items": {"type": "object", "properties": {
                        "topic": {"type": "string"},
                        "target_keyword": {"type": "string"},
                        "audience": {"type": "string"}}, "required": ["topic"]},
                        "description": "One entry per article, each a different angle"},
                    "word_count": {"type": "string", "description": "Target per article"},
                    "tone": {"type": "string"},
                    "destination": {"type": "string", "description": "blog | website | third_party"},
                    "external_research": {"type": "boolean",
                                          "description": "false when the founder said to use "
                                                         "only the information they gave."},
                },
                ["articles"],
            ),
            tool(
                "write_email_sequence",
                "Draft an email sequence: welcome, nurture, or conversion flow. "
                "Each email has subject, preview, body, CTA. Exports emails CSV/xlsx.",
                {
                    "purpose": {"type": "string", "description": "e.g. welcome series, lead nurture, re-engagement"},
                    "emails_count": {"type": "string", "description": "Number of emails (e.g. 3, 5)"},
                    "audience": {"type": "string"},
                    "product": {"type": "string"},
                    "tone": {"type": "string"},
                },
                ["purpose"],
            ),
            tool(
                "write_social_posts",
                "Create social media posts for multiple platforms: LinkedIn, Twitter/X, "
                "Instagram, Facebook. Exports posts CSV/xlsx with platform, copy, hashtags, CTA.",
                {
                    "topic": {"type": "string"},
                    "platforms": {"type": "array", "items": {"type": "string"},
                                 "description": "e.g. LinkedIn, Twitter, Instagram"},
                    "posts_per_platform": {"type": "string", "description": "e.g. 2, 3"},
                    "tone": {"type": "string"},
                    "audience": {"type": "string"},
                    "language": {"type": "string",
                                 "description": "Caption language, e.g. Hindi, English. "
                                                "Match the founder's request."},
                },
                ["topic"],
            ),
            tool(
                "write_case_study",
                "Write a case study: problem, solution, results, testimonial structure. "
                "Exports structured case study as CSV/xlsx.",
                {
                    "client_name": {"type": "string"},
                    "problem": {"type": "string"},
                    "solution": {"type": "string"},
                    "results": {"type": "string", "description": "Key metrics/outcomes"},
                    "industry": {"type": "string"},
                },
                ["client_name", "problem", "solution"],
            ),
            tool(
                "write_ad_copy",
                "Write ad copy variants for any channel: headlines, descriptions, CTAs. "
                "Exports variants CSV/xlsx.",
                {
                    "channel": {"type": "string", "description": "e.g. Google Ads, Meta, LinkedIn, email"},
                    "product": {"type": "string"},
                    "audience": {"type": "string"},
                    "angle": {"type": "string", "description": "e.g. urgency, social proof, benefit-led"},
                    "variants": {"type": "string", "description": "How many variants (e.g. 3, 5)"},
                },
                ["channel", "product"],
            ),
            tool(
                "content_calendar",
                "Plan a content calendar: topics, formats, channels, posting schedule. "
                "Exports calendar CSV/xlsx.",
                {
                    "weeks": {"type": "string", "description": "Number of weeks to plan (e.g. 4, 8)"},
                    "channels": {"type": "array", "items": {"type": "string"}},
                    "themes": {"type": "array", "items": {"type": "string"},
                               "description": "Key themes or pillars"},
                    "frequency": {"type": "string", "description": "e.g. 3x/week, daily"},
                },
                ["weeks"],
            ),
            tool(
                "repurpose_content",
                "Repurpose one piece of content into multiple formats: blog -> social, "
                "email, video script, infographic outline. Exports all variants CSV/xlsx.",
                {
                    "source_content": {"type": "string", "description": "The original content or summary"},
                    "source_format": {"type": "string", "description": "e.g. blog post, webinar, case study"},
                    "target_formats": {"type": "array", "items": {"type": "string"},
                                       "description": "e.g. LinkedIn post, email, tweet, video script"},
                },
                ["source_content", "target_formats"],
            ),
            tool(
                "publish_blog_post",
                "Put a written post on the live site. Saves it as a draft and requests "
                "approval - nothing appears publicly until a human says yes. Use after the "
                "post is actually written; pass the full Markdown body, not a summary.",
                {
                    "title": {"type": "string"},
                    "body_markdown": {"type": "string", "description": "The complete post in Markdown"},
                    "excerpt": {"type": "string", "description": "One or two lines for the listing page"},
                    "meta_description": {"type": "string", "description": "Under 160 characters, for search results"},
                    "keywords": {"type": "array", "items": {"type": "string"},
                                 "description": "What this post targets, from the SEO specialist"},
                    "slug": {"type": "string", "description": "URL slug - derived from the title if omitted"},
                    "og_image_path": {"type": "string",
                                      "description": "Path of an image the designer already made, if there is one"},
                    "generate_image": {"type": "boolean",
                                       "description": "Make a header image for this post now. Do this when no "
                                                      "image exists - a post published without one looks bare and "
                                                      "shares as a blank card."},
                    "post_id": {"type": "string",
                                "description": "Retry only: the post_id of a draft already saved "
                                               "whose approval request failed. Asks for approval "
                                               "of that draft instead of saving a new one."},
                },
                ["title", "body_markdown"],
            ),
        ]

    def _wants_paragraph(self, request: str) -> bool:
        if re.search(r"\b(?:each|per)\b", request, re.I) and re.search(
                r"\b(?:emails|posts|variants)\b", request, re.I):
            return False
        value = getattr(getattr(self, "_job", None), "brief_value", lambda key: "")
        return bool(re.search(r"\b(?:one|single)\s+(?:connected\s+)?paragraph\b", request, re.I)
                    or value("format") == "one paragraph")

    #: Each writer's own deliverable, as a founder would name it.
    _OWN_FORMAT = {
        "write_email_sequence": r"\be-?mails?\b|\bnewsletters?\b",
        "write_case_study": r"\bcase[- ]stud(?:y|ies)\b",
        "write_ad_copy": r"\bads?\b|\bad copy\b|\badverts?\b",
        "write_social_posts": _SOCIAL_FORMAT,
        "repurpose_content": _SOCIAL_FORMAT + r"|\be-?mails?\b|\bscripts?\b|\bthreads?\b",
    }

    def _is_paragraph_revision(self, name: str, request: str) -> bool:
        """A one-paragraph request that reached another format's writer without the
        founder naming that format ("isko short kar" about an article, sent to the email
        tool). The paragraph editor takes it. "Write this email as one paragraph" names
        the email, so it stays with the email writer."""
        own = self._OWN_FORMAT.get(name)
        return bool(own and self._wants_paragraph(request)
                    and not re.search(own, request, re.I))

    def _external_research_allowed(self, args: dict) -> bool:
        """Off when the tool call says so (the agent read the founder's words) or when the
        brief recorded "use only my facts" / "don't browse" on this or an earlier turn."""
        flag = args.get("external_research")
        if flag is False or str(flag).strip().lower() in {"false", "no", "0"}:
            return False
        brief = getattr(getattr(self, "_job", None), "brief_value", lambda key: "")
        return brief("research") != "not allowed"

    def _execute_extra(self, name: str, args: dict):
        request = getattr(getattr(self, "_job", None), "request", "") or getattr(self, "_task", "")
        if self._is_paragraph_revision(name, request):
            name = "write_blog_post"
            args = {**args, "topic": args.get("topic") or "Revised introduction"}
        writers = {
            "write_blog_post": self._write_blog_post,
            "write_blog_series": self._write_blog_series,
            "write_email_sequence": self._write_email_sequence,
            "write_social_posts": self._write_social_posts,
            "write_case_study": self._write_case_study,
            "write_ad_copy": self._write_ad_copy,
            "repurpose_content": self._repurpose_content,
        }
        if name in writers:
            result, action = writers[name](args)
            if result.get("success"):
                reports = self._attach_final_measurements(result)
                if reports and isinstance(action, dict):
                    # On the action, not the instance: _result reads this run's actions,
                    # so a report can never reach another turn's result.
                    action["content_quality"] = reports
                    if isinstance(action.get("article"), dict):
                        action["article"]["quality_note"] = reports[0].get("user_note")
            return result, action
        if name == "publish_blog_post":
            return self._publish_blog_post(args)
        if name == "write_landing_page":
            # Kept as a hard refuse if an old plan still calls it — Sage owns pages.
            return self._write_landing_page(args)
        if name == "request_image":
            return self._request_image(args)
        if name == "content_calendar":
            return self._content_calendar(args)
        return None

    def _attach_final_measurements(self, result: dict) -> list[dict]:
        """Score finished deliverables, after all editing, separately for each item.
        Returns the reports (also set on `result`); [] when there was nothing to score."""
        pieces = []
        if result.get("content"):
            pieces.append(("content", result["content"]))
        for key, fields in (
            ("posts", ("copy", "hashtags")),
            ("emails", ("subject_line", "preview_text", "body", "cta_text")),
            ("variants", ("headline", "description", "cta", "hook")),
            ("repurposed", ("title", "content")),
        ):
            for index, item in enumerate(result.get(key) or [], 1):
                text = "\n\n".join(str(item[f]) for f in fields if item.get(f))
                if text.strip():
                    pieces.append((f"{key} {index}", text))
        if not pieces:
            return []
        reports = [{"item": label, **self._quality.measure_final(text)}
                   for label, text in pieces]
        status = (result.get("quality") or {}).get("editorial_status")
        if status and status != "reviewed":
            # A repetitive revision scored 4%: the estimate says nothing about quality.
            for r in reports:
                r["user_note"] += (" A low AI estimate is not a quality pass: the final "
                                   "editorial review has not cleared this copy.")
        result["content_quality"] = reports
        if len(reports) == 1 and isinstance(result.get("quality"), dict):
            result["quality"].update({key: reports[0][key] for key in (
                "ai_score_after", "ai_score_source", "ai_score_verified")})
            result["quality"]["human_touch_passed"] = bool(
                result["quality"].get("human_touch_passed") and reports[0]["ai_target_met"])
        result["instruction"] = (result.get("instruction") or "") + (
            " Show the finished copy verbatim first. Then show each content_quality user_note "
            "with its item label (one note suffices if all are unmeasured). Never turn an "
            "unmeasured result into a percentage, a pass, or a human-written claim. "
            "If ai_maximum_met is false, clearly label the copy as needing revision. "
            "Preserve these notes in the handoff to Alex. If the user explicitly asks for "
            "copy only/no extra notes, keep the notes in metadata instead."
        )
        return reports

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        result = super()._result(output, actions, delegations)
        reports = [r for a in actions or [] if isinstance(a, dict)
                   for r in (a.get("content_quality") or [])]
        if reports:
            result["content_quality"] = reports
            # The base class can replace the employee reply with the exact document.
            # Carry measurement instructions beside it so Alex still receives them.
            result["instruction"] = (
                "Present the finished content verbatim and then content_quality user_note. "
                "Never invent an AI percentage. Respect an explicit copy-only request."
            )
        return result

    # ── Tool implementations ───────────────────────────────────────────────────

    def _serp_structure(self, keyword: str, max_pages: int = 5) -> dict:
        """What ranks for this keyword, measured from the live top results: length,
        headings and question headings. {} when nothing could be read - the article
        still writes, without the competitive shape."""
        try:
            import httpx
            from app.services.analytics.site_reader import get_public
            from app.services.seo.seo_audit_service import _H2, _NONTEXT, _text
        except Exception:
            return {}
        results = self._search_results(keyword, max_results=8)
        urls, hosts = [], set()
        for r in results if isinstance(results, list) else []:
            url = str(r.get("url") or r.get("link") or "").strip()
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme in ("http", "https") and host and host not in hosts:
                hosts.add(host)
                urls.append(url)
        urls = urls[:max_pages + 2]      # a couple spare for pages that fail
        if not urls:
            return {}

        def read(url: str) -> dict | None:
            # get_public refuses private addresses and checks every redirect hop.
            try:
                r = get_public(url, _SERP_MAX_BYTES, timeout=httpx.Timeout(8.0, connect=3.0))
            except Exception:
                return None
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200 or (ctype and "html" not in ctype):
                return None
            h2s = [_text(h)[:80] for h in _H2.findall(r.text)[:14]]
            return {"url": url, "word_count": len(_text(_NONTEXT.sub(" ", r.text)).split()),
                    "headings": h2s}

        pool = ThreadPoolExecutor(max_workers=min(5, len(urls)))
        futures = [pool.submit(read, u) for u in urls]
        done, _ = wait(futures, timeout=_SERP_DEADLINE)
        # Not a `with` block: that would wait for a stalled page past the deadline.
        pool.shutdown(wait=False, cancel_futures=True)
        pages = [f.result() for f in futures if f in done and f.result()][:max_pages]
        if not pages:
            return {}
        all_h2 = [h for p in pages for h in p["headings"]]
        faqs = [h for h in all_h2 if h.strip().endswith("?")]
        wcs = sorted(p["word_count"] for p in pages)
        return {
            "pages_measured": len(pages),
            "median_words": wcs[len(wcs) // 2],
            "range_words": [wcs[0], wcs[-1]],
            "competitor_headings": all_h2[:24],
            "questions_they_answer": list(dict.fromkeys(faqs))[:10],
        }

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
        data = self._llm_json_ctx(instruction, sources, max_tokens=1600,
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
        final_report = self._finalize_content({"final": draft, "passed": False}, sources=sources)
        draft = final_report["final"]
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

    def _client_site_brief(self) -> str:
        """The client's own site - the only source for what a client offers and where.
        "" when the job is for us or the site cannot be read."""
        url = self._foreign_site_url() if hasattr(self, "_foreign_site_url") else ""
        if not url:
            return ""
        try:
            from app.services.analytics.site_reader import read_site
            site = read_site(url)
        except Exception as e:
            log.info(f"client site not read: {e}")
            return ""
        if not site.get("success"):
            return ""
        heads = [str(h.get("text") if isinstance(h, dict) else h).strip()
                 for h in (site.get("headings") or [])]
        blocks = [str(b.get("text") if isinstance(b, dict) else b).strip()
                  for b in (site.get("text_blocks") or [])]
        body = " ".join(b for b in blocks if b)[:2600]
        extra = "".join(f"\n{label} ({href}): {text}"
                        for label, href, text in self._client_subpages(site, read_site))
        return ("CLIENT - the company this article is written for, from its own site "
                f"({site.get('url')}). This is the only source for what it offers and where:\n"
                f"Title: {site.get('title') or ''}\n"
                f"Description: {site.get('description') or ''}\n"
                f"Headings: {' | '.join(h for h in heads if h)[:900]}\n"
                f"Page text: {body}" + extra)

    @staticmethod
    def _site_host(url: str) -> str:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")

    def _client_subpages(self, site: dict, read_site) -> list[tuple[str, str, str]]:
        """The client's About page (who runs it) and the two pages closest to what was
        asked for (what it actually does). Links are resolved against the homepage and
        kept only when they are on the client's own host; read_site refuses private
        addresses."""
        home = str(site.get("url") or "").strip()
        home_host = self._site_host(home)
        if not home_host:
            return []
        job = getattr(self, "_job", None)
        asked = f"{getattr(job, 'request', '') or ''} {getattr(self, '_task', '') or ''}"
        want = {w for w in re.findall(r"[a-z]{4,}", asked.lower())}
        about, scored, seen = "", [], {home.rstrip("/")}
        for link in site.get("links") or []:
            raw = str(link.get("url") if isinstance(link, dict) else link).strip()
            label = str(link.get("text") if isinstance(link, dict) else "")
            href = urljoin(home, raw).split("#", 1)[0].rstrip("/")
            parsed = urlparse(href)
            if (parsed.scheme not in ("http", "https") or self._site_host(href) != home_host
                    or href in seen):
                continue
            seen.add(href)
            words = set(re.findall(r"[a-z]{4,}", f"{parsed.path} {label}".lower()))
            if not about and "about" in words:
                about = href
                continue
            if words & want:
                scored.append((len(words & want), href))
        closest = [h for _, h in sorted(scored, key=lambda x: -x[0])[:2]]
        out = []
        for label, href, cap in ([("About page", about, 1600)]
                                 + [("Service page", h, 1500) for h in closest]):
            if not href:
                continue
            try:
                page = read_site(href)
            except Exception:
                continue
            if page.get("success"):
                text = " ".join(str(b.get("text") if isinstance(b, dict) else b).strip()
                                for b in (page.get("text_blocks") or []))[:cap]
                if text:
                    out.append((label, href, text))
        return out

    @staticmethod
    def _drop_repeated_title(md: str, title: str) -> str:
        """Remove a line that repeats the headline right under it (an H1 followed by
        the same title in bold)."""
        def norm(line: str) -> str:
            return re.sub(r"[^a-z0-9]+", " ", line.lower()).strip()
        lines = (md or "").split("\n")
        firsts = [i for i, ln in enumerate(lines) if ln.strip()][:2]
        if len(firsts) == 2:
            a, b = (norm(lines[i]) for i in firsts)
            if b and (b == a or b == norm(title)):
                del lines[firsts[1]]
        return "\n".join(lines)

    # ── Long-form drafting ─────────────────────────────────────────────────────
    # A plan grounded in the research, then the article as plain markdown, both on the
    # prose model. Why: docs/content-writer-decisions.md.

    #: Length when nobody asked for one: the ranking median, held to a sensible range.
    _BLOG_WORDS = {"website": (700, 1000, 1400)}
    _BLOG_WORDS_DEFAULT = (1200, 1500, 2200)

    _DEST_BRIEF = {
        "website": "This is for OUR OWN website page - concise, benefit-led, scannable, "
                   "conversion-focused.",
        "third_party": "This is a GUEST POST for a third-party publication - neutral, "
                       "authoritative, value-first journalism tone. NO salesy promotion; earn "
                       "the reader's trust. At most one subtle, natural mention of us.",
        "blog": "This is for OUR OWN blog - engaging, conversational, a clear point of view.",
    }

    def _default_blog_words(self, serp: dict, destination: str) -> int:
        low, default, high = self._BLOG_WORDS.get(destination, self._BLOG_WORDS_DEFAULT)
        median = (serp or {}).get("median_words")
        return min(max(int(median), low), high) if median else default

    def _blog_brief(self, topic: str, kw: str, secondary: list, audience: str, tone: str,
                    dest_brief: str, target: int) -> str:
        """What the article is and the rules it keeps - read by the planner and the writer."""
        return (
            f"THE ASSIGNMENT: a full article titled or about '{topic}', target keyword "
            f"'{kw}'{self._opt_list('secondary keywords', secondary)}"
            f"{self._opt('audience', audience)}, tone: {tone}, about {target} words.\n"
            f"{dest_brief}\n"
            "THE TITLE: when the founder gave the topic as a headline, that headline is the "
            "H1 exactly as they wrote it - nothing added to it, not even the keyword.\n"
            "KEYWORDS: the target keyword belongs in the opening paragraph, at least one "
            "subheading and the close, and in the H1 when the H1 is yours to write. Every "
            "secondary keyword appears at least once, worked into a sentence where it "
            "genuinely fits - never listed, never bold, never stuffed. A keyword the founder "
            "named and the article leaves out is a brief not met.\n"
            "A CLIENT'S ARTICLE: when a CLIENT block is in the material, everything said about "
            "that company - what it offers, where it works, how its crew works, what it uses - "
            "comes from that block alone, in the FAQ as much as anywhere. 'We' speaks only for "
            "what the block says the company does; anything else is advice to the reader "
            "('a good crew will...'), never a practice claimed as the company's. A service it "
            "does not list is not one it offers; say nothing rather than add one. Where it "
            "serves a named place, speak to readers there.\n"
            "THE BRAND NAME is copied character for character from the material every time.\n"
            "FACTS: an agency, a regulation, a code, a fee, a lead time or a figure appears only "
            "when the research names it. Without that, tell the reader what to ask their local "
            "office instead. No testimonials, customer quotes, named customers, ratings, "
            "results or certifications unless that exact proof is in the material. Never "
            "invent a statistic, price, duration ('a day or two') or dimension to sound "
            "concrete; say what it depends on instead.\n"
            "The founder's own requested format, paragraph count or word range overrides any "
            "default here."
        )

    def _prose_json(self, system: str, user: str, *, max_tokens: int = 6000,
                    providers: list[str] | None = None) -> dict:
        """A JSON answer from the prose model; {} when none parses."""
        from app.services.content.prose_model import prose_complete
        raw = prose_complete([{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                             temperature=0.4, max_tokens=max_tokens, providers=providers)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw or "").strip()
        i, j = raw.find("{"), raw.rfind("}")
        try:
            data = _json.loads(raw[i:j + 1]) if i >= 0 and j > i else {}
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _founder_words(self) -> str:
        job = getattr(self, "_job", None)
        try:
            return job.render(viewer=(getattr(self, "node", None) or {}).get("name") or "") \
                if job is not None else ""
        except Exception:
            return ""

    def _blog_evidence(self, topic: str, kw: str, request: str, destination: str,
                       research: bool) -> tuple[str, dict]:
        """(evidence, serp). With research allowed: the web, the client's own site and the
        SERP study. Without it: the founder's own words and nothing else."""
        if not research:
            log.info(f"blog research: founder's material only for '{topic[:60]}'")
            return request, {}
        evidence = self._search_web(f"{topic} {kw}", max_results=6)
        client = self._client_site_brief()
        if client:
            evidence = f"{client}\n\n{evidence}".strip()
        if evidence:
            log.info(f"blog research: {len(evidence)} chars of evidence for '{topic[:60]}'")
        else:
            log.warning(f"blog research returned nothing for '{topic[:60]}'")
        # A guest post is judged by its host, not the SERP.
        serp = self._serp_structure(kw) if destination in ("blog", "website") else {}
        if serp:
            log.info(f"blog SERP study: {serp['pages_measured']} ranking pages, "
                     f"median {serp['median_words']}w")
        return evidence, serp

    @staticmethod
    def _serp_brief(serp: dict) -> str:
        if not serp:
            return ""
        return ("\n\nWHAT RANKS FOR THIS KEYWORD (measured from the live top results - shape "
                "the outline to compete with it, do not copy it):\n"
                + _json.dumps(serp, indent=1)[:2200]
                + "\n\nA piece far thinner than everything that ranks will not compete. COVER "
                  "the subtopics in competitor_headings that genuinely belong, and ANSWER the "
                  "questions_they_answer that fit inside the sections, not by piling them into "
                  "the FAQ. Do not add a heading only because a competitor has it.")

    def _blog_outline(self, brief: str, grounding: str, target: int) -> dict:
        """The plan: the reader, the one thing the piece argues, and sections each carrying
        the specific material they will explain."""
        founder = self._founder_words()
        return self._prose_json(
            "You plan web articles for an experienced editor. Return JSON only.",
            (f"{founder}\n\n" if founder else "") + brief
            + f"\n\nMATERIAL (research, the client's own site, context):\n{grounding}\n\n"
            "Plan this article. The founder's requested section count and prose format "
            "override defaults. For short articles use two or three body sections; only "
            "use six to nine when the word budget supports them. Headings are what this reader "
            "would ask or search, in their words - a mix of questions and plain statements, "
            "not all one form. Each section lists what it will actually explain: specific "
            "checks, decisions, costs to plan for, mistakes, the order things happen in - "
            "drawn from the material wherever it has them. Mark a section 'list' or 'steps' "
            "only when its content really is a set or a sequence; at most a third of them. "
            "Give each section a word budget. Keep the introduction under 15% of the "
            f"{target}-word total. Include a FAQ only if requested or the budget allows it; "
            "omit it for short articles or an explicitly requested section count. "
            "The introduction, body and close together must fit the total word budget.\n"
            "Return JSON: {\"title\": str, \"meta_description\": str (under 155 characters), "
            "\"reader\": str (who is searching this and what worries them - one sentence), "
            "\"angle\": str (the one thing this article argues - one sentence), "
            "\"sections\": [{\"heading\": str, \"covers\": [str], \"format\": "
            "\"prose\"|\"list\"|\"steps\", \"words\": int}], \"faq\": [str] (four or five "
            "questions the sections do not already answer)}",
            # A reasoning model spends part of this before answering; at 8000 the plan
            # came back cut off mid-JSON.
            max_tokens=16000)

    _WRITER_SYSTEM = (
        "The founder's explicit length, section count, format and exact ending override "
        "ALL defaults below, including FAQs, author bios and lists. Never place AI status, "
        "word-count claims or quality notes inside the article: software adds these separately. "
        "Do not turn plausible practices into company facts: a written estimate does not "
        "establish approval policies, scheduling, inspection methods or guarantees.\n"
        "You are a senior writer who writes web articles for local service businesses. "
        "You write the way an experienced tradesperson explains a job to a customer across "
        "the kitchen table: direct, warm, specific, and sure of what they know.\n"
        "VOICE\n"
        "- Talk to the reader as 'you'. Where the article is for a company and the material "
        "supports it, the company may speak as 'we'.\n"
        "- Vary the rhythm the way people do. Some sentences are four words. Others run to "
        "twenty-five or thirty because they carry a reason with them. Never three in a row "
        "of the same length or opening.\n"
        "- Contractions where a person would use them.\n"
        "- The words people in this trade actually use for their equipment, materials and "
        "steps, where the material supports them. Specific beats safe: generic, "
        "polished phrasing is what a detector flags and what a reader skims past.\n"
        "- Paragraphs of one to four sentences, and not all the same. A one-line paragraph "
        "now and then, where a point deserves to stand alone.\n"
        "- Explain, don't just instruct: say why a step matters and what goes wrong - the "
        "delay, the fine, the rework, the damaged line - when it is skipped.\n"
        "- Make points land with clearly hypothetical illustrations ('Say your lot slopes "
        "toward the street...'). Never present one as something that happened to a real "
        "customer, and never give it invented figures.\n"
        "- Hold a view where the material supports one, and say it plainly.\n"
        "- Plain, everyday words. Cut any phrase that is there to sound a certain way rather "
        "than to say something: if deleting it loses nothing but polish, delete it.\n"
        "SHAPE\n"
        "- H1 title. Then an opening of two or three short paragraphs, no heading, that "
        "starts from the reader's actual situation and what getting it wrong costs them. "
        "Never open with a definition, 'In today's...', 'When it comes to...', or "
        "'Whether you're...', and never restate the title.\n"
        "- The planned sections as ## headings, each near its word budget and built on its "
        "planned material. Never open a section by restating its heading.\n"
        "- Mostly prose. A list only where the plan marks one; its items are full sentences, "
        "each with its own short bold lead or none. Never the same label on every item "
        "('Action:', 'Tip:', 'Mistake:', 'Service:', 'Questions:').\n"
        "- For a company's article, one natural sentence mid-way inviting the reader to "
        "talk to the company about what it actually does, and a short close with one call "
        "to action. Never a labelled 'CTA', never a heading naming one.\n"
        "- '## Frequently Asked Questions' near the end: the planned questions as ### "
        "headings, each answered in two to four sentences.\n"
        "- When the material says who runs the company, end with a two-sentence author bio "
        "from those facts alone; never name a person the material does not name.\n"
        "- No horizontal rules, no emoji, no em dashes, no bold keywords.\n"
        "Output ONLY the article in markdown - no preamble, no notes, no code fence."
    )

    def _draft_article(self, brief: str, grounding: str, outline: dict, target: int,
                       extra: str = "") -> str:
        """One article in markdown. `extra` is an improved instruction for this attempt
        (see draft_loop); it overrides the defaults where they conflict."""
        from app.services.content.prose_model import prose_complete
        founder = self._founder_words()
        plan = _json.dumps(outline, indent=1, ensure_ascii=False) if outline else (
            "(no plan - plan the sections yourself, then follow the founder's format and "
            "total word budget)")
        out = prose_complete(
            [{"role": "system", "content": self._WRITER_SYSTEM},
             {"role": "user", "content":
                 (f"{founder}\n\n" if founder else "") + brief
                 + f"\n\nMATERIAL (the only source of facts):\n{grounding}"
                 + f"\n\nTHE PLAN:\n{plan}"
                 + (f"\n\nINSTRUCTIONS FOR THIS ATTEMPT (they win where they conflict with "
                    f"the defaults above):\n{extra}" if extra else "")
                 + f"\n\nWrite the finished article now, about {target} words."}],
            temperature=0.75, max_tokens=16000)
        return self._unfence(out)

    @staticmethod
    def _unfence(text: str) -> str:
        return re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", text or "").strip()

    @staticmethod
    def _headline_locked(topic: str, request: str) -> bool:
        """The founder wrote this topic as a headline: word for word in their request."""
        norm = lambda s: " ".join((s or "").lower().split())
        return len(topic.split()) >= 4 and norm(topic) in norm(request)

    def _normalize_draft(self, body: str, topic: str, outline: dict,
                         locked: bool = False) -> tuple[str, str]:
        """(body, title): rule lines out, and the founder's headline as the H1 exactly as
        they wrote it - when the writer extended it, or always when it is `locked`."""
        body = self._strip_rule_lines(body).lstrip()
        first = body.split("\n", 1)[0].strip()
        heading = first[2:].strip() if first.startswith("# ") else ""
        if heading and heading != topic and (locked or heading.lower().startswith(topic.lower())):
            first = f"# {topic}"
            body = first + body[body.find("\n"):] if "\n" in body else first
        elif locked and not heading:
            first = f"# {topic}"
            body = f"{first}\n\n{body}"
        title = (first.lstrip("#").strip() if first.startswith("# ")
                 else str(outline.get("title") or topic).strip())
        return body, title

    def _finish_article(self, markdown: str, title: str) -> str:
        """Exactly one H1 at the top: restored when a rewrite dropped its "# ", added when
        the draft had none, never printed twice."""
        md = self._drop_repeated_title(markdown, title)
        first = md.lstrip().split("\n", 1)[0].strip()
        if not first.startswith("#") and first.strip("*").rstrip(":").strip() == title.strip():
            md = f"# {title}" + md.lstrip()[len(first):]
            first = f"# {title}"
        if not first.startswith("#"):
            md = f"# {title}\n\n{md}"
        return self._drop_repeated_title(md, title)

    @staticmethod
    def _keyword_list(raw) -> list[str]:
        if isinstance(raw, str):
            raw = re.split(r"[,;\n]", raw)
        return [str(k).strip() for k in (raw or []) if str(k).strip()][:12]

    def _write_blog_series(self, args: dict):
        """Several articles, each on its own writer, delivered into the chat as each is done
        - see blog_series_service for why they cannot be written inside one reply."""
        from app.services.content.blog_series_service import start
        items = [a for a in (args.get("articles") or []) if isinstance(a, dict)]
        if len(items) < 2:
            if items:
                return self._write_blog_post({**args, **items[0]})
            return self._err("write_blog_series", "list the articles, one entry per topic")
        job = getattr(self, "_job", None)
        base = (getattr(job, "request", "") or getattr(self, "_task", "") or "").strip()
        shared = {k: args.get(k) for k in ("word_count", "tone", "destination")}
        shared["external_research"] = self._external_research_allowed(args)
        out = start(self.company_id, self.node, getattr(self, "_chat_session_id", None),
                    items, shared, base_task=base[:2000])
        if not out.get("success"):
            return self._err("write_blog_series", out.get("error") or "could not start")
        where = ("posted into this chat one by one as each finishes"
                 if out.get("delivered_to_chat") else
                 "saved to Documents as each finishes (this chat could not be reached)")
        return (
            {"success": True, "queued": out["queued"], "topics": out["topics"],
             "instruction": (
                 f"{out['queued']} articles are being written now, about two to three minutes "
                 f"each, two at a time. They will be {where}. List the {out['queued']} topics "
                 "and say that. Do not paste any article and do not say any is finished.")},
            {"type": "blog_series_started", "count": out["queued"], "agent": self.ROLE})

    # ── Simple pipeline: write, check, and let the model improve its own prompt ──
    # One call writes; code and one audit call check; only a failing draft costs more
    # (see draft_loop). CONTENT_PIPELINE=full keeps the older multi-pass gate.

    _LESSON_TYPE = "writing_lessons"

    @staticmethod
    def _pipeline() -> str:
        import os
        return os.getenv("CONTENT_PIPELINE", "simple").strip().lower()

    _AUDIT_ARTICLE = (
        "You check a web article before a client publishes it. Report ONLY:\n"
        "1. client_claim - anything said about the client company (what it offers, where "
        "it works, how its crew works, who runs it, prices, timelines, guarantees) that the "
        "CLIENT block in the material does not support.\n"
        "2. invented_specific - a figure, price, duration, percentage, or a named law, "
        "agency, programme or person that appears in no source.\n"
        "3. brief - a requirement of the brief the article breaks (title, keywords, format, "
        "ending).\n"
        "Do NOT flag general practical advice an experienced professional would give "
        "(checking permits, marking utilities, planning drainage) - giving it is the "
        "article's job. Do not flag style. Quote the exact words from the article.\n"
        "Return JSON {\"issues\": [{\"type\": str, \"quote\": str, \"why\": str}]} - an "
        "empty list when there is nothing to report."
    )

    _COACH = (
        "You improve prompts. A writer produced the article below from the brief, and checks "
        "found the listed problems. Write the instruction the writer should get for its "
        "next attempt so that none of them recurs. Choose mode \"edit\" when the article is "
        "mostly right and the problems are local (a claim, a keyword, a repeated phrase); "
        "choose \"redraft\" when its structure, length or angle is wrong. Be specific: name "
        "each problem with its quote, say exactly what to do instead, and restate the rules "
        "that must be kept. Never ask for facts that are not in the material. Then give one "
        "general lesson for future articles, with no client names or facts in it.\n"
        "Return JSON {\"diagnosis\": str, \"mode\": \"edit\"|\"redraft\", \"prompt\": str, "
        "\"lesson\": str}."
    )

    _REVISE = (
        "You are the writer, revising your own article. Follow the INSTRUCTIONS exactly: "
        "change what they ask and keep everything else - headings, facts, voice, length. "
        "Never add a fact, figure, name or claim that is not in the MATERIAL. Output ONLY "
        "the full revised article in markdown."
    )

    def _writing_lessons(self, hint: str) -> list[str]:
        """Lessons earlier failed drafts taught, recalled for this company."""
        try:
            rows = self._memory.search_by_type(self.company_id, hint, self._LESSON_TYPE, limit=3)
        except Exception:
            return []
        return [str(r.get("content") or "").strip()[:240] for r in rows or []
                if str(r.get("content") or "").strip()]

    def _save_writing_lesson(self, lesson: str) -> None:
        lesson = " ".join((lesson or "").split())[:240]
        if not lesson:
            return
        try:
            self._memory.save(company_id=self.company_id, memory_type=self._LESSON_TYPE,
                              title="Writing lesson", content=lesson,
                              source=f"agent:{self.ROLE}", department_id=self._dept_id)
        except Exception as e:
            log.debug(f"writing lesson not saved: {e}")

    def _audit_article(self, text: str, request: str, sources: str) -> tuple[str, list[str]]:
        """(status, issues) from one focused audit call. A quote that is not in the
        article is the auditor's own invention and is dropped."""
        data = self._editorial_json(
            self._AUDIT_ARTICLE,
            f"BRIEF:\n{request}\n\nMATERIAL:\n{sources[:30000]}\n\nARTICLE:\n{text}",
            max_tokens=6000)
        found = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(found, list):
            return "unavailable", []

        def plain(s: str) -> str:
            return " ".join(re.sub(r"[*_#`>]", "", s or "").split()).lower()

        body, issues = plain(text), []
        for item in found:
            if not isinstance(item, dict):
                continue
            quote = " ".join(str(item.get("quote") or "").split())
            kind = str(item.get("type") or "issue").replace("_", " ")
            if kind != "brief" and (not quote or plain(quote) not in body):
                continue
            issues.append(f'{kind}: "{quote[:160]}" - {str(item.get("why") or "")[:200]}')
        return ("needs_revision" if issues else "reviewed"), issues

    def _check_article(self, text: str, *, request: str, sources: str, keywords: list,
                       floor: int | None):
        """Everything code can decide, plus one audit call."""
        from app.agents.marketing.content_base import fabricated_proof, unsourced_claims
        from app.services.content import editorial, invariants
        from app.services.content.draft_loop import Check
        from app.services.content.editorial_review import constraints
        blocking = list(constraints(text, request, floor))
        missing = self._missing_keywords(text, keywords)
        blocking += [f'Keyword missing: "{k}" - use it once, in a sentence where it fits.'
                     for k in missing]
        try:
            names = [n for n in self._editor_company_names(sources) if n]
        except Exception:
            names = []
        repetition = editorial.review(text, keywords=keywords, names=names)
        repeats, advisory = editorial.issues(repetition)
        blocking += repeats
        invented = unsourced_claims(text, sources) + fabricated_proof(text, sources)
        blocking += [f"Not in any source - remove it or make it general: {c}" for c in invented]
        unknown = invariants.unknown_names(text, sources)
        blocking += [f'Name found in no source: "{n}" - remove it or make the sentence '
                     "general." for n in unknown[:6]]
        if not re.search(r"(?mi)^#{2,3}\s+(?:frequently asked questions|faqs?)\b", text):
            advisory.append("There is no FAQ section; the brief asks for one.")
        audit, audit_issues = self._audit_article(text, request, sources)
        return Check(tuple(blocking + audit_issues), tuple(advisory), audit,
                     {"repetition": repetition.as_dict(), "keywords_missing": missing,
                      "unsourced": invented, "unknown_names": unknown})

    def _coach_prompt(self, brief: str, text: str, check) -> dict:
        return self._prose_json(
            self._COACH,
            f"BRIEF THE WRITER HAD:\n{brief}\n\nPROBLEMS (all must be fixed):\n"
            + "\n".join(f"- {b}" for b in check.blocking)
            + ("\nALSO IMPROVE WHERE NATURAL:\n" + "\n".join(f"- {a}" for a in check.advisory)
               if check.advisory else "")
            + f"\n\nTHE ARTICLE ({len(text.split())} words):\n{text}",
            max_tokens=8000)

    def _revise_article(self, prompt: str, draft: str, brief: str, grounding: str,
                        keywords: list) -> str:
        """The draft edited to `prompt`; "" when the edit adds a fact, drops a keyword or
        comes back cut off."""
        from app.services.content.editorial_review import refuse_edit
        from app.services.content.prose_model import prose_complete
        out = self._unfence(prose_complete(
            [{"role": "system", "content": self._REVISE},
             {"role": "user", "content":
                 f"{brief}\n\nMATERIAL (the only source of facts):\n{grounding}"
                 f"\n\nINSTRUCTIONS:\n{prompt}\n\nTHE ARTICLE TO REVISE:\n{draft}"}],
            temperature=0.5, max_tokens=16000))
        refused = refuse_edit(draft, out, keywords) if out else "empty reply"
        if refused:
            log.info(f"revision not used: {refused}")
            return ""
        return out

    @staticmethod
    def _meta_description(markdown: str) -> str:
        """The opening paragraph, cut at a word to fit a search result."""
        for block in re.split(r"\n\s*\n", markdown or ""):
            text = " ".join(block.replace("**", "").split())
            if text and not text.startswith(("#", "-", "*", "|")):
                return text if len(text) <= 155 else text[:152].rsplit(" ", 1)[0] + "..."
        return ""

    def _simple_article(self, topic: str, brief: str, grounding: str, target: int,
                        keywords: list, floor: int | None, request: str):
        """(article, title, report), or None when nothing was written."""
        from app.services.content import draft_loop
        from app.services.content.content_quality import craft_signals
        from app.services.content.editorial_review import constraints
        lessons = self._writing_lessons(f"blog article {topic}")
        if lessons:
            brief += "\nLESSONS FROM EARLIER DRAFTS (follow them):\n" + "\n".join(
                f"- {lesson}" for lesson in lessons)
        known = f"{grounding}\n{request}\n{getattr(self, '_task', '') or ''}\n{brief}"
        # Set in code, so no attempt is spent on a headline the model rewrote.
        locked = self._headline_locked(topic, f"{request}\n{getattr(self, '_task', '') or ''}")

        def normalize(md: str) -> str:
            return self._normalize_draft(md, topic, {}, locked)[0] if md else ""

        loop = draft_loop.run(
            write=lambda extra: normalize(self._draft_article(brief, grounding, {}, target,
                                                              extra=extra)),
            check=lambda md: self._check_article(md, request=request, sources=known,
                                                 keywords=keywords, floor=floor),
            improve=lambda md, check: self._coach_prompt(brief, md, check),
            revise=lambda prompt, md: normalize(
                self._revise_article(prompt, md, brief, grounding, keywords)))
        if not loop.text:
            return None
        if loop.rounds and loop.lesson:
            self._save_writing_lesson(loop.lesson)

        body, title = self._normalize_draft(loop.text, topic, {}, locked)
        final = self._finish_article(self._strip_rule_lines(self._strip_em_dashes(body)), title)
        if self._predictability_enabled():
            final = self._predictability_pass(final, keywords, known)
        grammar = self._quality.grammar_check(final)
        if grammar.get("status") == "verified":
            final = grammar.get("corrected") or final
        measurement = self._quality.measure_final(final)
        check = loop.check
        missing = self._missing_keywords(final, keywords)
        placeholders = len(re.findall(r"\[PLACEHOLDER[^\]]*\]", final))
        word_count_met = not any(i.startswith("Length is")
                                 for i in constraints(final, request, floor))
        status = ("unavailable" if check.audit == "unavailable"
                  else "needs_revision" if check.blocking else "reviewed")
        report = {
            **measurement,
            "final": final,
            "ai_score_before": measurement.get("ai_score_after"),
            "detector_verified": measurement.get("ai_score_verified"),
            "grammar_status": grammar.get("status"),
            "grammar_verified": grammar.get("status") == "verified",
            "grammar_issues_fixed": grammar.get("issues"),
            "humanise_rounds": 0, "error": None,
            "meaning_verified": None, "rewrite_complete": None, "invariant_violations": [],
            "unsourced_claims": check.details.get("unsourced") or [],
            "fabrication_clean": not check.details.get("unsourced"),
            "placeholders": placeholders, "keywords_missing": missing,
            "craft": craft_signals(final),
            "editorial_status": status, "editorial_issues": list(check.blocking),
            "repetition": check.details.get("repetition"),
            "word_count": count_words(final), "word_count_target": floor,
            "word_count_met": word_count_met,
            "prompt_rounds": loop.rounds, "improved_prompts": list(loop.prompts),
            "lesson": loop.lesson,
        }
        # The AI estimate is reported, never part of the pass: a low score is not quality.
        report["passed"] = bool(status == "reviewed" and report["grammar_verified"]
                                and not missing and not placeholders and word_count_met)
        self._keep(self._files.write_doc(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=title, markdown=final))
        return final, title, report

    def _write_blog_post(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return self._err("write_blog_post", "topic required")
        job = getattr(self, "_job", None)
        request = getattr(job, "request", "") or self._task or ""
        if self._wants_paragraph(request):
            return self._write_paragraph(topic, request)

        kw = args.get("target_keyword") or topic
        secondary = self._keyword_list(args.get("secondary_keywords"))
        destination = (args.get("destination") or "blog").lower()
        tone = args.get("tone") or "professional"
        evidence, serp = self._blog_evidence(topic, kw, request, destination,
                                             self._external_research_allowed(args))

        # An asked-for length is enforced exactly; without one the article is sized to
        # what ranks, and only a draft well short of that is topped up.
        asked_words = self._target_words(args.get("word_count"))
        target = asked_words or self._default_blog_words(serp, destination)
        brief = self._blog_brief(topic, kw, secondary, args.get("audience") or "", tone,
                                 self._DEST_BRIEF.get(destination, self._DEST_BRIEF["blog"]),
                                 target)
        if not self._external_research_allowed(args):
            grounding = evidence
        else:
            grounding = self._grounded_context(
                brief, evidence + self._serp_brief(serp)
                + self._guidance_block(f"{topic} {self._task}"),
                recall_query=f"blog post {topic} brand voice")
        keywords = [k for k in [kw, *secondary] if k and k != topic]
        floor = asked_words or int(target * 0.8)
        if self._pipeline() == "full":
            outline = self._blog_outline(brief, grounding, target)
            body = self._draft_article(brief, grounding, outline, target)
            if not body:
                return self._empty_llm("write_blog_post")
            body, title = self._normalize_draft(body, topic, outline)
            report = self._humanize_publish(title, body, destination=destination,
                                            target_words=floor, sources=grounding,
                                            keywords=keywords)
            article_md = self._finish_article(report["final"] if report else body, title)
        else:
            done = self._simple_article(topic, brief, grounding, target, keywords, floor,
                                        request)
            if done is None:
                return self._empty_llm("write_blog_post")
            article_md, title, report = done
            outline = {"meta_description": self._meta_description(article_md)}
        self._primary_deliverable = article_md
        sections = len(re.findall(r"(?m)^#{1,6}\s+\S", article_md))
        self._auto_save(f"Blog post '{title}' ({destination}): {sections} sections, "
                        f"keyword='{kw}', tone={tone}")
        return self._blog_result(article_md, title, topic, destination, outline, serp,
                                 target, sections, report)

    def _blog_result(self, article_md: str, title: str, topic: str, destination: str,
                     outline: dict, serp: dict, target: int, sections: int,
                     report: dict | None):
        """The tool result for Alex, and the action carrying the exact article."""
        result = {"success": True, "title": title, "sections": sections,
                  "destination": destination,
                  "meta_description": outline.get("meta_description"),
                  "content": article_md,
                  "instruction": "Show this FULL article content to the user verbatim in your "
                                 "reply. Do NOT just say you saved it - display the actual blog "
                                 "text."}
        if serp:
            result["serp_informed"] = {"ranking_pages_studied": serp["pages_measured"],
                                       "ranking_median_words": serp["median_words"],
                                       "target_length": target}
        notes: list[str] = []
        if report:
            result["quality"] = {
                "ai_score_before": report["ai_score_before"],
                "ai_score_after": report["ai_score_after"],
                "ai_score_source": report.get("ai_score_source"),
                "ai_score_verified": report.get("ai_score_verified"),
                "grammar_issues_fixed": report["grammar_issues_fixed"],
                "humanised": report["humanise_rounds"] > 0,
                "human_touch_passed": report["passed"],
                "human_touch_error": report.get("error"),
                # Which checks ran and verified - False means "not checked".
                "grammar_verified": report.get("grammar_verified"),
                "meaning_verified": report.get("meaning_verified"),
                "rewrite_complete": report.get("rewrite_complete"),
                "detector_verified": report.get("detector_verified"),
                "invariant_violations": report.get("invariant_violations") or [],
                "fabrication_clean": report.get("fabrication_clean"),
                "placeholders": report.get("placeholders"),
                "craft": report.get("craft"),
                "keywords_missing": report.get("keywords_missing") or [],
                "editorial_status": report.get("editorial_status"),
                "editorial_issues": report.get("editorial_issues", []),
                "repetition": report.get("repetition"),
                "prompt_rounds": report.get("prompt_rounds", 0),
                "lesson": report.get("lesson") or None,
            }
            for key in ("keywords_missing", "unsourced_claims"):
                if report.get(key):
                    result[key] = report[key]
            # Counted, never estimated.
            result.update(word_count=report["word_count"],
                          word_count_target=report["word_count_target"],
                          word_count_met=report["word_count_met"])
            result["instruction"] = self._blog_instruction(report)
            if report.get("editorial_status") in {"unavailable", "needs_revision"}:
                notes.append("Final editorial review still needs revision; this draft is not cleared for publication.")
                notes += [f"Still open: {i}" for i in report.get("editorial_issues", [])[:3]]
            if not report.get("word_count_met"):
                notes.append(f"It came in at {report['word_count']} words, short of the "
                             f"{report['word_count_target']}-word target.")
            if report.get("placeholders"):
                notes.append(f"{report['placeholders']} [PLACEHOLDER] marker(s) need a real "
                             "figure before this goes live.")
            if report.get("unsourced_claims"):
                notes.append("Check these before publishing - they are not in any source we "
                             "read: " + "; ".join(map(str, report["unsourced_claims"][:5])))
        else:
            result["quality"] = {"human_touch_passed": False,
                                 "human_touch_error": "quality_gate_not_run"}
            notes.append("The quality checks did not run on this draft.")
        # The article travels on the action so the chat shows these exact words
        # (delegation_result._article_card_from_actions).
        article = {"markdown": article_md, "title": title,
                   "writer": (getattr(self, "node", None) or {}).get("name") or "",
                   "word_count": report["word_count"] if report else len(article_md.split()),
                   "notes": notes}
        return (result, {"type": "write_blog_post", "topic": topic, "destination": destination,
                         "agent": self.ROLE, "article": article})

    @staticmethod
    def _blog_instruction(report: dict) -> str:
        parts = [
            "Final .md saved. Show the FULL article verbatim. "
            f"The article is EXACTLY {report['word_count']} words - this was counted "
            "programmatically. State THIS number if you mention length; never estimate "
            "or invent a word count."]
        if report.get("placeholders"):
            parts.append(
                f"NOTE: the draft contains {report['placeholders']} [PLACEHOLDER - needs a real "
                "figure] marker(s). Tell the user where they are and that a real figure must go "
                "in before publishing.")
        if not report.get("word_count_met"):
            parts.append(
                f"It is SHORT of the {report['word_count_target']}-word target - say so plainly "
                "and offer to expand it.")
        if report.get("error") == "humaniser_unavailable":
            parts.append("The human-touch gate could NOT run, so this copy is un-humanised - "
                         "tell the user that honestly.")
        elif report.get("error"):
            parts.append("The quality gate could not complete; do not claim the AI target "
                         "passed.")
        if not report.get("ai_score_verified"):
            parts.append(
                "The independent AI score is not measured. Never quote the internal heuristic "
                "as a percentage or claim this draft is human-written.")
        if report.get("unsourced_claims"):
            parts.append(
                "WARNING - these specifics are NOT in any research we did: "
                f"{report['unsourced_claims'][:8]}. Tell the user plainly they are unverified "
                "and must be replaced with real ones or deleted before publishing.")
        return " ".join(parts)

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
            max_tokens=3200,
        )
        emails = data.get("emails") or []
        if not emails:
            return self._empty_llm("write_email_sequence")

        # The bodies are the part a human reads - run them through the batch gate so the
        # sequence doesn't land sounding generated. Subject lines are too short to gate.
        bodies = self._humanize_items([e.get("body") or "" for e in emails],
                                      destination="cold_email")
        for e, b in zip(emails, bodies):
            e["body"] = b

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
            max_tokens=2800,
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
        unsourced = self.strip_unsourced(posts)
        if unsourced:
            log.info(f"unsourced claims in {len(unsourced)} post(s) for '{topic}'")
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
            "include meta lines like 'Social posts -' or 'Your report is ready'.\n"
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
            max_tokens=2800,
        )
        if retry.get("posts"):
            posts = self.merge_rewrite(posts, retry["posts"], [o["platform"] for o in over])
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
                           "on file backs them, and quote them: "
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
               "numbers and not in words like 'grew noticeably' or 'improved substantially', "
               "which read as findings while saying nothing. Write the sections you can "
               "support and put a single line where the results belong saying the figures "
               "are still needed.\n" if not str(results).strip() else
               "Use only the results given, exactly as given - never round them up, extend "
               "the timeframe, or add a metric that was not provided.\n")
            + "Write to the length the supplied facts support, and no further.\n"
            "Return JSON: {\"sections\": [{\"section\": str (overview/challenge/solution/results/"
            "testimonial/cta), \"heading\": str, \"content\": str}], "
            "\"headline\": str, \"summary\": str}",
            recall_query=f"case study {client} brand voice",
            max_tokens=3000,
        )
        sections = data.get("sections") or []
        if not sections:
            return self._empty_llm("write_case_study")

        rows = [[s.get("section"), s.get("heading"), s.get("content")] for s in sections]
        self._publish_table(f"Case study - {client}", ["section", "heading", "content"], rows)

        # Prose a prospect reads: the quality gate and a real .md, like any long-form piece.
        title = f"Case study - {client}"
        body = "\n\n".join(f"## {s.get('heading')}\n\n{s.get('content')}" for s in sections)
        report = self._humanize_publish(title, body, destination="website",
                                        target_words=self._target_words())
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
        if report:
            result["quality"] = {"ai_score_before": report["ai_score_before"],
                                 "ai_score_after": report["ai_score_after"],
                                 "ai_score_verified": report.get("ai_score_verified"),
                                 "human_touch_passed": report["passed"],
                                 "human_touch_error": report.get("error"),
                                 "grammar_verified": report.get("grammar_verified"),
                                 "meaning_verified": report.get("meaning_verified"),
                                 "fabrication_clean": report.get("fabrication_clean"),
                                 "craft": report.get("craft")}
            if report.get("unsourced_claims"):
                result["unsourced_claims"] = report["unsourced_claims"]
        else:
            result["quality"] = {"human_touch_passed": False,
                                 "human_touch_error": "quality_gate_not_run"}
            result["instruction"] += (" The quality checks did not run on it, so do not "
                                      "describe it as checked or humanised.")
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
            recall_query=f"ad copy {channel} {product} brand voice",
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
            max_tokens=3200,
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

    def _publish_blog_post(self, args: dict):
        """Save the post as a draft and ask a human before it goes live. The approval
        carries the real title and slug, so whoever approves knows the address. With
        `post_id`, only the approval is asked for again, for a draft already saved."""
        from app.repositories.blog_repository import BlogRepository
        title = (args.get("title") or "").strip()
        body = (args.get("body_markdown") or "").strip()
        post_id = str(args.get("post_id") or "").strip()
        image_path = (args.get("og_image_path") or "").strip() or None
        if post_id:
            post = BlogRepository().get_by_id(post_id, self.company_id)
            if not post:
                return self._err("publish_blog_post", f"no saved draft with post_id {post_id}")
            title = title or str(post.get("title") or "")
            body = body or str(post.get("body_markdown") or "")
            image_path = image_path or post.get("og_image_path")
        else:
            if not title or not body:
                return self._err("publish_blog_post", "title and body_markdown are both required")
            if len(body) < 200:
                return self._err(
                    "publish_blog_post",
                    "that body is too short to be the finished post - pass the full Markdown, "
                    "not a summary or an outline",
                )
            if not image_path and args.get("generate_image"):
                image_path = self._blog_header_image(title, args.get("excerpt") or "")
            post = BlogRepository().create_draft(self.company_id, {
                "title": title,
                "body_markdown": body,
                "excerpt": args.get("excerpt"),
                "meta_description": args.get("meta_description"),
                "keywords": args.get("keywords"),
                "slug": args.get("slug"),
                "og_image_path": image_path,
                "author": self.node.get("name"),
            })
            if not post:
                return self._err("publish_blog_post", "could not save the draft")

        approval = self._request_publish_approval(post, title, body)
        if not approval:
            # The draft exists; say so, with what is needed to finish the job.
            return (
                {"success": False, "partial_success": True, "draft_saved": True,
                 "approval_created": False, "post_id": post["id"], "slug": post["slug"],
                 "url_path": f"/blog/{post['slug']}",
                 "error": "The draft is saved, but the approval request could not be created.",
                 "instruction": "Tell the user the draft IS saved (give the post_id and the "
                                "address it will take) but it is not awaiting approval, so it "
                                "cannot go live yet. Offer to retry by calling "
                                "publish_blog_post again with this post_id."},
                {"type": "blog_draft_saved", "post_id": post["id"], "slug": post["slug"],
                 "approval_created": False, "agent": self.ROLE},
            )
        return (
            {"success": True, "status": "pending_approval", "draft_saved": True,
             "approval_created": True, "post_id": post["id"],
             "slug": post["slug"], "url_path": f"/blog/{post['slug']}",
             "approval_id": approval["id"], "has_image": bool(image_path),
             "message": f"Draft saved. It will be live at /blog/{post['slug']} once approved - "
                        "it is NOT public yet.",
             "instruction": "Say clearly that it is saved as a draft awaiting approval and is not "
                            "live. Give the URL it will take, so they know the address before "
                            "agreeing to it."},
            {"type": "approval_requested", "approval_id": approval["id"],
             "title": approval.get("title"), "risk": "medium", "agent": self.ROLE},
        )

    def _request_publish_approval(self, post: dict, title: str, body: str) -> dict | None:
        """The approval for publishing `post`, or None when it could not be created."""
        try:
            from app.services.workflow.approval_service import ApprovalService
            return ApprovalService().request_approval(
                company_id=self.company_id,
                title=f"Publish blog post: {title[:70]}",
                type="blog_publish",
                payload={
                    "post_id": post["id"],
                    "slug": post["slug"],
                    "title": title,
                    "excerpt": post.get("excerpt"),
                    "word_count": len(body.split()),
                    "written_by": self.node.get("name"),
                },
                department_id=self._dept_id,
                risk_level="medium",
                created_by=self.node.get("name"),
            ) or None
        except Exception as e:
            log.error(f"publish approval failed for post {post.get('id')}: {e}")
            return None

    def _blog_header_image(self, title: str, excerpt: str) -> str | None:
        """A header image for the post, or None. Never blocks publishing: the words are
        the post."""
        try:
            from app.services.content.asset_generation_service import AssetGenerationService
            result = AssetGenerationService().generate_image(
                self.company_id,
                prompt=f"Header image for an article titled '{title}'. {excerpt[:200]}",
                platform="blog",
                style="corporate",
                dimensions="1200x630",
                aspect_ratio="1.91:1",
                agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["blog", "og_image"],
                context="Blog header / social share image",
            )
        except Exception as e:
            log.warning(f"blog header image failed: {e}")
            return None
        if not result.get("success"):
            log.warning(f"blog header image failed: {result.get('error')}")
            return None
        return result.get("relative_path")
