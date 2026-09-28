"""Blake - Content Writer.

Produces real content assets: blog posts, email sequences, social media posts,
case studies, and ad copy. All deliverables are exported as CSV/XLSX files.
Blake does NOT own landing pages / homepages (Sage / demand_gen_specialist),
SEO keyword research (Reese), or brand voice guidelines (Skylar).
"""

from __future__ import annotations

import json as _json
import re

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger
from app.agents.marketing.brand_voice_specialist import (
    BRAND_POSITIONING_MEMORY_TYPE,
    BRAND_VOICE_MEMORY_TYPE,
    MESSAGING_FRAMEWORK_MEMORY_TYPE,
    VOICE_GUIDE_CHARS,
)

log = get_logger(__name__)


class ContentWriter(ContentBaseAgent):

    ROLE = "content_writer"
    # A client article carries the client's home, About and service pages (~7.5k chars)
    # ahead of the web research; at the default the research was cut off entirely.
    _EVIDENCE_CHARS = 18000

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
        # Injected into EVERY write tool (blog, landing, email, social, ad, case study),
        # so all of Blake's copy carries the company's voice AND its strategy - one place,
        # not per-tool. The strategy (Sterling's brand profile) is what stops the copy being
        # generic; the voice (Skylar's guide) is how it sounds.
        parts: list[str] = []
        try:
            rows = self._memory.search_by_type(
                self.company_id, "brand voice guidelines tone",
                BRAND_VOICE_MEMORY_TYPE, limit=2)
            # NOT the 160-character memory snippet. That cap is right for background
            # facts a writer may glance at; this is the document they are being told to
            # follow, and at 160 characters they received the first third of the first
            # dimension and nothing about tone, vocabulary or what never to say. A rule
            # cut off mid-sentence is not a weaker rule, it is a missing one.
            lines = [(r.get("content") or "").strip()[:VOICE_GUIDE_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                parts.append("BRAND VOICE (follow):\n" + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())

        # PRODUCT-LEVEL BRAND WORK, recalled by what is being written. The profile
        # above is company-level - one positioning, one messaging hierarchy - while
        # Skylar's positioning variants and messaging framework are written per
        # product, so a request naming a product should reach that product's own.
        # Both used to be published to the founder's deliverables and recorded for
        # agents as a single line saying they existed ("5 variants crafted"), which
        # is why the same brand question got answered from scratch every time.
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
        """Blake's tools grouped by the JOB the writing does, not by tool name - so the
        match is made on what the founder asked for. Fewer tools than Reese, so the win is
        mostly the leaner turn; but the same rules hold: the rest are one open_toolkit call
        away, never gone, AND a tool that genuinely does two jobs sits in BOTH families.
        A single-bucket map hides the right writer on a spanning ask - 'turn this landing
        page into an email sequence' reads as SOCIAL (repurpose) yet needs write_email_
        sequence, which would live only in CONVERSION - so those tools are cross-listed the
        same way Reese cross-lists topical_authority_map."""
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

    def _execute_extra(self, name: str, args: dict):
        request = getattr(getattr(self, "_job", None), "request", "") or getattr(self, "_task", "")
        if (name in {"write_social_posts", "write_email_sequence", "write_ad_copy",
                     "write_case_study", "repurpose_content"}
                and self._wants_paragraph(request)
                and not re.search(r"\b(?:linkedin|twitter|instagram|facebook|social)\b", request, re.I)):
            # Shortening an article does not turn it into social copy. Keep the
            # paragraph editor and its factual/format review on follow-up turns.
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
                self._attach_final_measurements(result)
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

    def _attach_final_measurements(self, result: dict) -> None:
        """Score finished deliverables, after all editing, separately for each item."""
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
            return
        reports = [{"item": label, **self._quality.measure_final(text)}
                   for label, text in pieces]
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
        self._content_quality_reports = reports

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        result = super()._result(output, actions, delegations)
        reports = getattr(self, "_content_quality_reports", None)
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
        """What currently ranks for this keyword, MEASURED - so the article is written to
        compete with real pages, not from a blank page. Fetches the top results and reads
        their length, their headings (the subtopics a strong piece covers), and any
        question-style headings (the FAQs readers actually ask). A senior writer studies
        the SERP before outlining; this is that step, grounded.

        Returns {} on failure - the blog still writes, just without the competitive shape.
        """
        try:
            from app.services.seo.seo_audit_service import SeoAuditService, _H2, _text, _NONTEXT
            from app.core.http_client import get_client
        except Exception:
            return {}
        web = self._search_web(keyword, max_results=6)
        pages, seen, all_h2, faqs = [], set(), [], []
        for m in re.finditer(r"https?://[^\s\)\]\"'>]+", web or ""):
            u = m.group(0).rstrip(".,);")
            host = u.split("/")[2] if "://" in u else u
            if host in seen:
                continue
            seen.add(host)
            try:
                r = get_client().get(u, timeout=15,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                     follow_redirects=True)
                if r.status_code != 200:
                    continue
            except Exception:
                continue
            h2s = [_text(h)[:80] for h in _H2.findall(r.text)[:14]]
            wc = len(_text(_NONTEXT.sub(" ", r.text)).split())
            pages.append({"url": u, "word_count": wc, "headings": h2s})
            all_h2 += h2s
            faqs += [h for h in h2s if h.strip().endswith("?")]
            if len(pages) >= max_pages:
                break
        if not pages:
            return {}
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
        supplied_only = bool(re.search(r"\bfictional\b|\buse only\b", sources, re.I))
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
        self._primary_deliverable = draft
        self._keep(self._files.write_doc(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=topic, markdown=draft))
        count = len(draft.split())
        return (
            {"success": True, "content": draft, "word_count": count,
             "word_count_met": not span or span[0] <= count <= span[1],
             "instruction": "Return this exact finished paragraph. No title, introduction, "
                            "QA notes or word-count label. It is a draft, not a completed external action."},
            {"type": "write_blog_post", "topic": topic, "agent": self.ROLE},
        )

    def _client_site_brief(self) -> str:
        """What the company this article is FOR says about itself, when it is not us.

        Its own site, read now: name, what it offers, where it works. The article may say
        about the client only what this holds - see the CLIENT rule in the brief. "" when
        the job is for us, or the site cannot be read (then the writer says nothing about
        the client's services rather than guessing them)."""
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

    def _client_subpages(self, site: dict, read_site) -> list[tuple[str, str, str]]:
        """The client's About page and its own page closest to what was asked for.

        The homepage alone was too thin to write from. Asked for an author bio, the
        writer invented an author by name - who runs a company lives on its About page.
        And a demolition article described demolition work the client never mentions,
        while the client's demolition page said exactly what it does (small structures:
        sheds, garages). The closest page is the one sharing the most words with the
        founder's request. Word overlap is a rough measure - for a demolition brief it
        ranked the site-preparation page above the demolition one - so the two closest
        are read; a page sharing no word with the request is never read."""
        home = str(site.get("url") or "").rstrip("/")
        host = re.sub(r"^https?://(www\.)?", "", home).split("/")[0]
        job = getattr(self, "_job", None)
        asked = f"{getattr(job, 'request', '') or ''} {getattr(self, '_task', '') or ''}"
        want = {w for w in re.findall(r"[a-z]{4,}", asked.lower())}
        about, scored, seen = "", [], set()
        for link in site.get("links") or []:
            href = str(link.get("url") if isinstance(link, dict) else link).rstrip("/")
            label = str(link.get("text") if isinstance(link, dict) else "")
            if host not in href or href == home or href in seen:
                continue
            seen.add(href)
            words = set(re.findall(r"[a-z]{4,}", f"{href.split(host, 1)[-1]} {label}".lower()))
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
        """Remove a line that repeats the headline right under it.

        Measured: an article opened "# Why Small Businesses..." and the next line was the
        same sentence in bold - the model writing its own H1 and then a title card. A person
        would never leave the headline printed twice at the top of their piece.
        """
        def norm(line: str) -> str:
            return re.sub(r"[^a-z0-9]+", " ", line.lower()).strip()
        lines = (md or "").split("\n")
        firsts = [i for i, ln in enumerate(lines) if ln.strip()][:2]
        if len(firsts) == 2:
            a, b = (norm(lines[i]) for i in firsts)
            if b and (b == a or b == norm(title)):
                del lines[firsts[1]]
        return "\n".join(lines)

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
        out = start(self.company_id, self.node, getattr(self, "_chat_session_id", None),
                    items, {k: args.get(k) for k in ("word_count", "tone", "destination")},
                    base_task=base[:2000])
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

    def _write_blog_post(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return self._err("write_blog_post", "topic required")
        kw = args.get("target_keyword") or topic
        raw_secondary = args.get("secondary_keywords") or []
        if isinstance(raw_secondary, str):
            raw_secondary = re.split(r"[,;\n]", raw_secondary)
        secondary = [str(k).strip() for k in raw_secondary if str(k).strip()][:12]
        audience = args.get("audience") or ""
        tone = args.get("tone") or "professional"
        # A teammate's target (Reese's length for this page) wins over the 1000-word default
        # when the founder gave no number - so the writer honours the SEO brief.
        wc = args.get("word_count") or self._target_words(None) or "1000"
        destination = (args.get("destination") or "blog").lower()
        job = getattr(self, "_job", None)
        request = (getattr(job, "request", "") or self._task or "")
        paragraph_only = self._wants_paragraph(request)
        supplied_only = bool(re.search(
            r"\buse only (?:these )?(?:supplied|provided|following|exercise) facts\b",
            request, re.I))
        if paragraph_only:
            return self._write_paragraph(topic, request)

        # Research BEFORE writing. Without this the article is generated from its own
        # title: nothing real to say, so the model pads with scaffolding (an opener, an
        # objection, a summary - every section, identically), and that template is what
        # reads like a bot. Evidence is what a writer turns into a specific sentence.
        evidence = request if supplied_only else self._search_web(f"{topic} {kw}", max_results=6)
        # WRITTEN FOR A CLIENT, GROUNDED IN THE CLIENT. With nothing about the company the
        # article was for, the closing pitch said NCA Excavating "handles permits, utility
        # coordination, hazardous-material abatement, structural shoring, soil testing" -
        # none of it on their site, and abatement is licensed work. Their own site is read
        # and becomes the only source for what they offer and where.
        client = self._client_site_brief()
        if client:
            evidence = f"{client}\n\n{evidence}".strip()
        if evidence:
            log.info(f"blog research: {len(evidence)} chars of evidence for '{topic[:60]}'")
        else:
            log.warning(f"blog research returned nothing for '{topic[:60]}' - "
                        "the draft will be generic; say so rather than inventing detail")

        # Study the SERP before outlining: what ranks, how long it runs, which subtopics
        # and questions it covers. Blog/website pieces are written to rank, so this shapes
        # the outline to compete; a guest post is judged by the host, not the SERP, so it
        # is skipped there. Best-effort - the piece still writes if the fetch fails.
        serp = {}
        serp_brief = ""
        if destination in ("blog", "website") and not supplied_only and not paragraph_only:
            serp = self._serp_structure(kw)
            if serp:
                import json as _json
                log.info(f"blog SERP study: {serp['pages_measured']} ranking pages, "
                         f"median {serp['median_words']}w")
                serp_brief = (
                    "\n\nWHAT RANKS FOR THIS KEYWORD (measured from the live top results - shape the "
                    "outline to compete with it, do not copy it):\n" + _json.dumps(serp, indent=1)[:2200]
                    + f"\n\nAim for depth near the ranking median ({serp['median_words']} words) unless "
                      "the topic genuinely needs less - a piece far thinner than everything that ranks "
                      "will not compete. COVER the subtopics in competitor_headings that are genuinely "
                      "relevant (those are the sections readers and Google expect), and ANSWER the items "
                      "in questions_they_answer that fit this article inside its sections - not by "
                      "piling them into the FAQ, which keeps to its four to six. Do not invent a heading just "
                      "because a competitor has it; include it only if it truly belongs.")

        # Destination shapes the writing brief (own blog vs site page vs guest post).
        dest_brief = {
            "website": "This is for OUR OWN website page - concise, benefit-led, scannable, conversion-focused.",
            "third_party": "This is a GUEST POST for a third-party publication - neutral, authoritative, "
                           "value-first journalism tone. NO salesy promotion; earn the reader's trust. "
                           "At most one subtle, natural mention of us.",
        }.get(destination, "This is for OUR OWN blog - engaging, conversational, a clear point of view.")

        data = self._llm_json_ctx(
            f"Write a full article about '{topic}', targeting keyword '{kw}'"
            f"{self._opt_list('secondary keywords', secondary)}"
            f"{self._opt('audience', audience)}, tone: {tone}, "
            f"target length: ~{wc} words.\n{dest_brief}\n"
            "KEYWORDS: the target keyword belongs in the H1, the opening paragraph, at least "
            "one subheading and the close. Every secondary keyword appears at least once, "
            "worked into a sentence where it genuinely fits - never listed or stuffed. A "
            "keyword the founder named and the article leaves out is a brief not met.\n"
            "THE TITLE: when the founder gave the topic as a headline, that headline is the "
            "H1 exactly as they wrote it. Write the H1 once; no title line repeated under it.\n"
            "A CLIENT'S ARTICLE: when a CLIENT block is above, everything said about that "
            "company - what it offers, where it works, how - comes from that block alone. A "
            "service it does not list is not one it offers; say nothing rather than add one. "
            "Where it serves a named place, the article speaks to readers there.\n"
            # A WEB ARTICLE IS SKIMMED, NOT READ THROUGH. Written as long, evenly polished
            # paragraphs, the NCA article scored 98.6% AI on ZeroGPT; the human-written
            # article on the same topic from the client's own blog - question headings,
            # two-sentence paragraphs, "Label: one plain line" lists, a mid-article call to
            # action and an FAQ - scored low. Uniform, fluent, formal prose is what reads
            # as machine-made; the shape people actually publish for the web is not.
            "STRUCTURE - an article people skim on a phone:\n"
            "- Subheadings are the questions this reader is actually asking, in their words "
            "(the questions the ranking pages answer above are a good source).\n"
            "- Paragraphs of two or three sentences. One idea per sentence.\n"
            "- Where the content is a set - steps, costs, materials, checks, signs - use a "
            "list, each item 'Label: one plain sentence'. Keep prose for reasoning.\n"
            "- Each section answers its question fully: why it matters in a short "
            "paragraph, then the specific things to check or do, as a list drawn from the "
            "research. A section of two general sentences has not answered it.\n"
            "- Begin with the reader's specific problem. No generic scene-setting, no "
            "invented anecdotes, never open a section by restating its heading.\n"
            "- When the article is for a company (a CLIENT above, or us), one short call to "
            "action sits after a section mid-way and one at the end, offering only what the "
            "company actually does.\n"
            "- Close with an FAQ section: four to six questions a reader would still have "
            "after the article, never more, each answered in three to five plain sentences. "
            "The FAQ is where secondary "
            "keywords sit most naturally. For a client, an answer may speak as the company "
            "('we at <name>') only about what the CLIENT block supports.\n"
            "- When the CLIENT block says who runs the company, where and what it does, end "
            "with a two-sentence author bio built from those facts alone. Never name a "
            "person the CLIENT block does not name; without one, the bio is about the "
            "company.\n"
            "- A call to action is a sentence to the reader, never labelled as one: no "
            "'CTA:' or 'Action:', and no heading that names the device ('Call to Action'). "
            "Headings are always the reader's questions. No horizontal rules between "
            "sections.\n"
            "- Name an authority (an agency, a regulation, a code), or a local office's "
            "process, lead time or fee, only when the research above names it. Without "
            "that, tell the reader what to ask their local office instead.\n"
            "VOICE:\n"
            "- Plain, everyday words for this reader - a customer, not an editor. The "
            "shorter common word beats the longer formal one.\n"
            "- One point per sentence: most sentences under 15 words, none over 25. Where a "
            "sentence joins two points, it is two sentences.\n"
            "- More, shorter sections beat a few long ones: a question heading for each "
            "thing the reader needs to decide or check.\n"
            "- Match the audience's register and the supplied brand voice. No corporate "
            "fluff or filler.\n"
            "- The founder's requested paragraph count, format and word range override "
            "these default article conventions. Do not add headings to a requested paragraph.\n"
            "- Explain a position or trade-off only when it is supported by the evidence.\n"
            "- Avoid repeating the same rhetorical template in every section. Each section "
            "should answer a different reader question or develop the preceding idea. "
            "Do not vary structure merely to appear less uniform.\n"
            "- DO IT, DON'T ANNOUNCE IT. Never label or telegraph the move you're making. No "
            "'Opinion:', 'Objection you'll hear:', 'Deeper look:', 'Why it matters:', 'A common "
            "objection is…', 'The reason for X is that…'. A writer with a view just states it; a "
            "bot narrates its own rhetorical structure. If a line exists only to introduce the "
            "next line, cut it.\n"
            "- Cut any phrase carrying register instead of meaning: connectives announcing a "
            "turn the sentence already makes, intensifiers upgrading a claim without evidence, "
            "an abstract noun where a concrete one belongs. Judge by deletion, not against a "
            "banned list - a list just teaches you to route around it in the same voice.\n"
            "- Specific examples and numbers ONLY where they are real - from the research/context/"
            "memory above. Never invent a client, a case study, a percentage, a price or a timeline "
            "to sound concrete. If you have no real figure, make the point without one.\n"
            "- THE BRAND NAME: our company's exact name is in the CONTEXT above. Copy it "
            "character-for-character every time. Do NOT respell, shorten, or 'improve' it (writing "
            "'Argos' for 'OrgOs' is the kind of error that makes the whole page wrong). If you are "
            "not certain of the exact spelling, use it exactly as the context gives it and nothing else.\n"
            "- NO FABRICATED SOCIAL PROOF. Do not write testimonials, customer quotes, named "
            "customers, logos, star ratings, or attributed results ('doubled registrations', "
            "'six-day close') unless that exact proof appears in the context/memory above. Inventing "
            "a person, a company, or a metric to build trust is the worst thing you can do here - it "
            "is a lie the founder would have to stand behind. If there is no real proof, sell the "
            "capability itself and OMIT the testimonial/results section entirely. Do the same for "
            "compliance and integration claims (certifications, 'works with 150+ tools'): state only "
            "what the context supports, otherwise leave it out.\n"
            "USE THE RESEARCH ABOVE. It is the only thing that makes this piece worth "
            "reading rather than a template. Build paragraphs around what it actually says "
            "- the specific constraint, the real number, the thing practitioners argue "
            "about. A section grounded in one real fact beats three sections of 'here's an "
            "objection, here's the answer'. If the research is thin, write a SHORTER honest "
            "piece rather than padding to length with scaffolding.\n"
            "Return JSON: {\"title\": str, \"meta_description\": str, "
            "\"markdown\": str (THE ENTIRE ARTICLE as markdown - your own headings, your own "
            "structure, escaped newlines. Not an outline, not sections, the finished piece)}",
            evidence + serp_brief + self._guidance_block(f"{topic} {self._task}"),
            recall_query=f"blog post {topic} brand voice",
            max_tokens=6000,   # 3600 truncated 1500-word articles mid-sentence
        )
        body = (data.get("markdown") or "").strip()
        if not body:
            return self._empty_llm("write_blog_post")
        body = self._strip_rule_lines(body)

        title = data.get("title", topic)
        # Heading count is only for reporting now - the writer owns the structure.
        sections = re.findall(r"^#{1,6}\s+\S", body, re.MULTILINE)
        report = self._humanize_publish(title, body, destination=destination,
                                        target_words=self._target_words(wc),
                                        keywords=[k for k in [kw, *secondary]
                                                  if k and k != topic])

        # Surface the FULL article so the user reads it in chat (not just a summary).
        final_md = self._drop_repeated_title(report["final"] if report else body, title)
        # The writer owns the structure now, so the markdown usually opens with its own
        # H1. Prepending the title regardless printed the headline twice at the top of
        # every article - an artefact no human would leave in.
        _first = final_md.lstrip().split("\n", 1)[0].strip()
        _has_own_title = _first.startswith("#") or _first.rstrip(":") == title.strip()
        # Checked again after the H1 goes on: an article that opened with its title in BOLD
        # rather than as a heading got "# Title" added above "**Title**" - twice again.
        self._primary_deliverable = self._drop_repeated_title(
            final_md if _has_own_title or paragraph_only else f"# {title}\n\n{final_md}",
            title)

        self._auto_save(f"Blog post '{title}' ({destination}): {len(sections)} sections, "
                        f"keyword='{kw}', tone={tone}")
        result = {"success": True, "title": title, "sections": len(sections),
                  "destination": destination, "meta_description": data.get("meta_description"),
                  "content": self._primary_deliverable,
                  "instruction": "Show this FULL article content to the user verbatim in your reply. "
                                 "Do NOT just say you saved it - display the actual blog text."}
        if serp:
            # Report that the piece was written against the real SERP, and how it compares
            # on the one dimension that is measurable - length vs what ranks.
            result["serp_informed"] = {
                "ranking_pages_studied": serp["pages_measured"],
                "ranking_median_words": serp["median_words"],
                "target_length": wc,
            }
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
                "fabrication_clean": report.get("fabrication_clean"),
                "placeholders": report.get("placeholders"),
                # The honest half - specific and free. Report THIS, not the score.
                "craft": report.get("craft"),
                "keywords_missing": report.get("keywords_missing") or [],
            }
            if report.get("keywords_missing"):
                result["keywords_missing"] = report["keywords_missing"]
            if report.get("unsourced_claims"):
                result["unsourced_claims"] = report["unsourced_claims"]
            # MEASURED, not estimated - the agent must never invent a word count.
            result["word_count"] = report["word_count"]
            result["word_count_target"] = report["word_count_target"]
            result["word_count_met"] = report["word_count_met"]
            result["instruction"] = (
                "Humanised .md published. Show the FULL article verbatim. "
                f"The article is EXACTLY {report['word_count']} words - this was counted "
                "programmatically. State THIS number if you mention length; never estimate "
                "or invent a word count."
            )
            if report.get("placeholders"):
                result["instruction"] += (
                    f" NOTE: the draft contains {report['placeholders']} [PLACEHOLDER - needs a "
                    "real figure] marker(s). The writer tried to state a number it could not "
                    "source, so the gate pulled it. Tell the user exactly where they are and that "
                    "a real figure must go in before publishing - never let a placeholder ship "
                    "silently."
                )
            if not report["word_count_met"]:
                result["instruction"] += (
                    f" It is SHORT of the {report['word_count_target']}-word target - say so "
                    "plainly and offer to expand it, rather than claiming the target was hit."
                )
            if report.get("error") == "humaniser_unavailable":
                result["instruction"] += (
                    " The human-touch gate could NOT run (humaniser unavailable), so this copy "
                    "is un-humanised - tell the user that honestly."
                )
            elif report.get("error"):
                result["instruction"] += (
                    " The quality gate could not complete; do not claim the AI target passed."
                )
            if not report.get("ai_score_verified"):
                result["instruction"] += (
                    " The independent AI score is not measured. Never quote the internal "
                    "heuristic as a percentage or claim this draft is human-written. "
                    "Keep internal rhythm/contraction metrics out of the user-facing reply."
                )
            if report.get("unsourced_claims"):
                result["instruction"] += (
                    " WARNING - these specifics survived the fabrication gate and are NOT in any "
                    f"research we did: {report['unsourced_claims'][:8]}. They are invented. Tell the "
                    "user plainly that these figures/credentials are unverified and must be replaced "
                    "with real ones or deleted before publishing. Do NOT describe the draft as "
                    "'specific' or 'concrete' - that is exactly the fabrication talking."
                )
        return (result, {"type": "write_blog_post", "topic": topic, "destination": destination, "agent": self.ROLE})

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
        ppp = args.get("posts_per_platform") or "2"
        tone = args.get("tone") or "engaging"
        audience = args.get("audience") or ""
        language = (args.get("language") or "").strip()

        brand_ctx = self._extra_llm_context(f"social posts {topic} brand voice")
        brand_instruction = ""
        if brand_ctx:
            brand_instruction = (
                f"\n\n{brand_ctx}\n"
                "Follow the brand voice EXACTLY - match the tone, vocabulary, personality above.\n"
            )
        # THE SAME BRIEF QUINN WRITES TO. Ten posts came out of here all carrying the
        # company tagline and all cut to tweet length on a 3000-character platform -
        # the complaint that was fixed next door and never reached this caller.
        brand_instruction += (
            "\n\n" + self.social_shape_brief(recent=self.recent_post_openings())
            + "\n")
        if self._research_handoff_from_task():
            brand_instruction += (
                "\nGround every claim in the RESEARCH HANDOFF in the evidence. Prefer its "
                "angles. Do NOT invent metrics or case studies that are not there.\n"
            )

        # Detect language from explicit arg OR the brief. Hinglish chat ≠ Hinglish posts.
        from app.agents.language_pref import (
            publish_register, publish_language_instruction,
        )
        lang_blob = f"{language} {topic} {audience}"
        pub = publish_register(lang_blob)
        lang_rules = ""
        if pub == "hi":
            lang_rules = (
                "\nLANGUAGE (non-negotiable):\n"
                "- Write EVERY caption in natural native Hindi (Devanagari script).\n"
                "- Sound like a real Indian founder on Instagram - short, spoken, punchy.\n"
                "- FORBIDDEN: textbook explainers, English paragraphs with Hindi words "
                "sprinkled, spreadsheet/export tone.\n"
                "- One clear hook. Specific product truth from the company profile. "
                "Personality. No fluff.\n"
                "- Hashtags can mix; the body must be Devanagari Hindi.\n"
            )
        elif pub == "hinglish":
            lang_rules = (
                "\nLANGUAGE (non-negotiable):\n"
                "- Write EVERY caption in Hinglish (Hindi in Roman / Latin letters) - "
                "they asked for that.\n"
                "- FORBIDDEN: switching into देवनागरी; English corporate brochure tone.\n"
                "- Short, spoken, punchy. One clear hook. Product truth from the "
                "company profile only.\n"
            )
        elif language:
            lang_rules = (
                f"\nLANGUAGE: write the post copy in {language}. Match native "
                f"register for that language - not a stiff translation from English.\n"
            )
        else:
            lang_rules = "\n" + publish_language_instruction(topic) + "\n"

        profile = (self._company_profile_line() or "").strip()
        product_line = f"\nCompany grounding: {profile}\n" if profile else ""

        data = self._llm_json_ctx(
            f"Create {ppp} social media posts per platform for topic '{topic}' "
            f"on {', '.join(platforms)}{f', audience: {audience}' if audience else ''}, tone: {tone}.\n"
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
            f"{lang_rules}"
            f"{brand_instruction}"
            "Return JSON: {\"posts\": [{\"platform\": str, \"post_number\": int, "
            "\"copy\": str, \"hashtags\": str, \"cta\": str, \"format_hint\": str "
            "(e.g. carousel, single image, text-only, video)}]}",
            recall_query=f"social posts {topic} brand voice",
            max_tokens=2800,
        )
        posts = data.get("posts") or []
        if not posts:
            return self._empty_llm("write_social_posts")

        # A multi-channel brief is not satisfied by whichever channel the model
        # happened to return. Recover missing channels one at a time, then remove
        # invented destinations before the copy reaches exports or previews.
        posts = self.ensure_social_platforms(posts, platforms, topic=topic)
        posts = self.ground_social_urls(
            posts, f"{getattr(self, '_task', '')}\n{topic}",
        )

        # SHORT POSTS ARE REWRITTEN ONE AT A TIME - see grow_thin. Sent the batch and
        # told which post was short, the writer grew the wrong one.
        posts = self.grow_thin(posts, self.post_targets(), topic)
        # Humanised AFTER growing - every stage that writes prose puts the tells back -
        # and before the URL, language and limit checks, which then run on what ships.
        posts = self.humanize_social(posts)
        posts = self.dedupe_within_platform(posts)
        posts = self.ground_social_urls(
            posts, f"{getattr(self, '_task', '')}\n{topic}",
        )
        posts = self.ensure_publish_language(posts, topic)

        # THE SAME RULES QUINN'S PATH ENFORCES. This is the other way social copy gets
        # written, and for a while it was the unguarded one: a tweet went out of here at
        # 301 characters with markdown bold in it, after both problems were fixed next
        # door. Whoever writes the post, the platform's limit is the same.
        trimmed: list = []
        over = self.enforce_post_limits(posts, self.account_post_limits())
        if over:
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
                posts = self.merge_rewrite(posts, retry["posts"],
                                           [o["platform"] for o in over])
                posts = self.strip_social_dashes(posts)
            over = self.enforce_post_limits(posts, self.account_post_limits())
            if over:
                # Same floor as Quinn's path - see ContentBase.fit_to_limit. A post one
                # character over the cap is not a draft, it is a rejection.
                trimmed = self.fit_to_limit(posts, self.account_post_limits())
                over = self.enforce_post_limits(posts, self.account_post_limits())

        # Figures and waitlists we hold nothing for are cut, not just reported.
        removed_claims = self.drop_invented_specifics(posts)
        # WHAT THE COPY CLAIMS ABOUT US, CHECKED AGAINST WHAT WE HAVE SAID. Three times a
        # prompt was told not to invent product facts and three times something got
        # through - a roadmap nobody published, a guarantee nobody made, shipped features
        # demoted to "in beta". Reported, never silently cut: the founder gets the quote
        # and decides, because a sentence removed without a word is a post that says less
        # than its author meant.
        unsourced = self.strip_unsourced(posts)
        if unsourced:
            log.info(f"unsourced claims in {len(unsourced)} post(s) for '{topic}'")

        rows = [[p.get("platform"), p.get("post_number"), p.get("copy"),
                 p.get("hashtags"), p.get("cta"), p.get("format_hint")] for p in posts]
        self._publish_table(f"Social posts - {topic}",
                            ["platform", "post_number", "copy", "hashtags", "cta", "format_hint"], rows)
        self._auto_save(f"Social posts for '{topic}': {len(posts)} posts across {', '.join(platforms)}")
        return (
            {"success": True, "topic": topic, "posts_count": len(posts),
             "posts": posts,
             "over_limit": over or None,
             "trimmed_to_fit": trimmed or None,
             "unsourced_claims": unsourced or None,
             "removed_claims": removed_claims or None,
             "status": "DRAFT - needs user approval before publishing",
             "instruction": (
                 "Present the posts. Then, because unsourced_claims is set: name the post "
                 "and quote the exact words. Those are claims about US that our own site "
                 "and notes do not support, and only the founder can confirm or cut them. "
                 "Do not call them minor."
                 if unsourced else None)
                 or ("Before the posts, say that these sentences were cut because nothing "
                     "on file backs them, and quote them: "
                     + "; ".join(" | ".join(r["removed"][:3]) for r in removed_claims)[:600]
                     if removed_claims else None)},
            {"type": "write_social_posts", "topic": topic, "agent": self.ROLE},
        )

    def _write_case_study(self, args: dict):
        client = (args.get("client_name") or "").strip()
        problem = (args.get("problem") or "").strip()
        solution = (args.get("solution") or "").strip()
        # A slot is not a fact. Passing "[PLACEHOLDER - Trailer Manufacturer Name]"
        # satisfied a presence check, so the refusal never ran and three thousand words of
        # invented company history were written instead - a founding story, a dealer
        # network, USDA certifications, 24-hour parts shipping. A placeholder is the model
        # saying it does not know, so it is treated as the missing fact it stands for.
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
            # Length was standing in for substance. With nothing but a client name it
            # produced three thousand words about a founding workshop, teenage children
            # sanding rust, USDA certifications and 24-hour parts shipping - none of it
            # given, all of it stated as fact - and a Results section that said "grew
            # noticeably" and "broadened substantially" because there were no numbers.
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

        # A case study is prose a prospect reads, not a spreadsheet - it gets the gate and
        # a real .md like every other long-form piece.
        body = "\n\n".join(f"## {s.get('heading')}\n\n{s.get('content')}" for s in sections)
        report = self._humanize_publish(f"Case study - {client}", body, destination="website",
                                        target_words=self._target_words())
        if report:
            self._primary_deliverable = f"# {data.get('headline') or client}\n\n{report['final']}"

        self._auto_save(f"Case study for '{client}': {len(sections)} sections")
        result = {"success": True, "client": client, "headline": data.get("headline"),
                  "sections_count": len(sections)}
        if report:
            result["content"] = self._primary_deliverable
            result["instruction"] = "Show this full case study to the user verbatim."
            result["quality"] = {"ai_score_before": report["ai_score_before"],
                                 "ai_score_after": report["ai_score_after"],
                                 "ai_score_verified": report.get("ai_score_verified"),
                                 "human_touch_passed": report["passed"],
                                 "fabrication_clean": report.get("fabrication_clean"),
                                 "craft": report.get("craft")}
            if report.get("unsourced_claims"):
                result["unsourced_claims"] = report["unsourced_claims"]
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
            recall_query=f"content calendar themes",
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
        job = getattr(self, "_job", None)
        request = getattr(job, "request", "") or getattr(self, "_task", "") or ""
        if self._wants_paragraph(request):
            return self._write_paragraph("Revised paragraph", request)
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
        """Save the post as a draft and ask a human before it goes live.

        Publishing is the one content action that cannot be taken back quietly - the
        page is indexed, shared and linked from the moment it exists. So the draft is
        stored (nothing is lost) and the approval carries the real title and slug, so
        whoever approves knows exactly what address is about to appear.
        """
        title = (args.get("title") or "").strip()
        body = (args.get("body_markdown") or "").strip()
        if not title or not body:
            return self._err("publish_blog_post", "title and body_markdown are both required")
        if len(body) < 200:
            return self._err(
                "publish_blog_post",
                "that body is too short to be the finished post - pass the full Markdown, "
                "not a summary or an outline",
            )

        # A post with no image shares as a blank card and reads as unfinished, so one is
        # made here rather than left as a follow-up nobody does. A failure to generate is
        # not a reason to block publishing - the words are the post.
        image_path = (args.get("og_image_path") or "").strip() or None
        if not image_path and args.get("generate_image"):
            try:
                from app.services.content.asset_generation_service import AssetGenerationService
                result = AssetGenerationService().generate_image(
                    self.company_id,
                    prompt=f"Header image for an article titled '{title}'. "
                           f"{(args.get('excerpt') or '')[:200]}",
                    platform="blog",
                    style="corporate",
                    dimensions="1200x630",
                    aspect_ratio="1.91:1",
                    agent_role=self.ROLE,
                    department_id=self._dept_id,
                    tags=["blog", "og_image"],
                    context="Blog header / social share image",
                )
                if result.get("success"):
                    image_path = result.get("relative_path")
                else:
                    log.warning(f"blog header image failed: {result.get('error')}")
            except Exception as e:
                log.warning(f"blog header image failed: {e}")

        from app.repositories.blog_repository import BlogRepository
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

        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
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
        )
        if not approval:
            return self._err("publish_blog_post", "draft saved but the approval could not be created")

        return (
            {"success": True, "status": "pending_approval", "post_id": post["id"],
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
