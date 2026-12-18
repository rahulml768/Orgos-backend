"""Blake - Content Writer.

Produces real content assets: blog posts, email sequences, social media posts,
case studies, and ad copy. Tables export as CSV/XLSX; long-form pieces as .md.
Blake does NOT own landing pages / homepages (Sage / demand_gen_specialist),
SEO keyword research (Reese), or brand voice guidelines (Skylar).
Decisions and their history: docs/content-writer-decisions.md.
"""

from __future__ import annotations

import re

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.writer_enrich import WriterEnrichMixin
from app.agents.marketing.writer_formats import WriterFormatsMixin
from app.agents.marketing.writer_publishing import WriterPublishingMixin
from app.agents.marketing.writer_research import WriterResearchMixin
from app.core.logger import get_logger
from app.agents.marketing.brand_voice_specialist import (
    BRAND_POSITIONING_MEMORY_TYPE,
    MESSAGING_FRAMEWORK_MEMORY_TYPE,
    VOICE_GUIDE_CHARS,
)
from app.services.company import brand_voice

log = get_logger(__name__)

_SOCIAL_FORMAT = r"\b(?:linkedin|twitter|tweets?|instagram|facebook|social|x post)\b"
#: A section that credits who wrote the piece: "Who writes and steers this guide", "About the author".
_CREDIT_HEADING = re.compile(
    r"(?i)\b(?:who\s+(?:writes|wrote|steers|is\s+behind)|authors?|written\s+by|byline|contributors?)\b")


def without_ai_byline(markdown: str, names) -> str:
    """`markdown` without a credits section naming the company's AI staff as its writers. A product
    whose site shows its AI team had its article end on "Blake drafts articles, Sterling drafts the voice"."""
    names = [n for n in names or () if n]
    if not names or not markdown:
        return markdown
    staff = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in names) + r")\b")
    parts = re.split(r"(?m)^(?=#{2,4}\s)", markdown)
    kept = [p for p in parts if not (p.startswith("#") and _CREDIT_HEADING.search(p.split("\n", 1)[0])
                                     and staff.search(p))]
    return markdown if len(kept) == len(parts) else "".join(kept).rstrip() + "\n"


class ContentWriter(WriterResearchMixin, WriterEnrichMixin, WriterFormatsMixin,
                    WriterPublishingMixin, ContentBaseAgent):

    ROLE = "content_writer"
    # Room for the client's own pages (~7.5k chars) and the web research after them.
    _EVIDENCE_CHARS = 18000


    def llm_json(self, instruction: str, evidence: str = "", *, max_tokens: int = 1800,
                 writing: bool | str = False) -> dict:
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
        return super().llm_json(instruction, evidence, max_tokens=max_tokens,
                                **({"writing": writing} if writing else {}))

    def _specialty_brief(self) -> str:
        return (
            "You are the Content Writer - PRODUCE finished content, not outlines.\n"
            "DO NOT: landing pages / homepages / lead-capture pages (Sage owns those "
            "end-to-end - refuse and say so if asked), keyword research (Reese), brand "
            "voice rules (Skylar), campaigns (Parker), paid ads (Kai/Logan), live email "
            "sends (Elliot), or live social posts (Quinn).\n"
            "DO: blog posts, email sequences, social post drafts, case studies, ad copy, "
            "content calendars, repurposing.\n"
            "HOW YOU WRITE (all content):\n"
            "- Start from the reader's situation and the point they need; let the structure "
            "follow the explanation, not a template.\n"
            "- The requested format and word range come before any house style. A single "
            "paragraph stays a single paragraph, on revisions too.\n"
            "- Every sentence adds information from the supplied facts, in plain words. Cut "
            "what is there to sound a certain way rather than to say something.\n"
            "- Never invent experience, customers, stories or figures, and never add typos, "
            "slang or fragments to chase a detector score.\n"
            "- Deliver the finished copy first, then the tool's exact user_note about AI "
            "measurement. Never invent a percentage or claim human authorship.\n"
            "- Social posts sound like a founder sharing something they believe.\n"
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
        # Read by its type, never by similarity: an unscoped search for these words returned the
        # brand PROFILE when no guide existed, and a scoped one returned nothing while the
        # embedding service was refusing calls.
        if brand_voice.latest(self._memory, self.company_id):
            parts.append("brand voice guide ON FILE - match tone")
        elif not parts:
            return "no brand voice guide yet - recall or ask Skylar"
        return ", ".join(parts) if parts else ""

    def _extra_llm_context(self, recall_query: str) -> str:
        # Every write tool gets the company's voice (Skylar) and strategy (Sterling) here: the one
        # guide, whole - a rule cut off mid-sentence is a missing rule.
        parts: list[str] = []
        voice = brand_voice.for_prompt(self._memory, self.company_id)
        if voice:
            parts.append(voice)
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
                "Saves the article as .md after the quality gate (keywords, length, claims "
                "checked against sources, grammar fixed).",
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
    # The brief and the writer's rules, then one draft on the prose model; the quality
    # gate does the rest. Why: docs/content-writer-decisions.md.

    #: Length when nobody asked for one: the ranking median, held to a sensible range.
    _BLOG_WORDS = {"website": (700, 1000, 1400)}
    #: (min, default, max) target. The client's own published posts run ~900 words and its
    #: editor asked for a word limit; ours ran to 1,900.
    _BLOG_WORDS_DEFAULT = (1000, 1200, 1400)
    #: How far past the target a piece may run before it is sent back to be cut.
    _CEILING = 1.15

    def _blog_limits(self, asked: int | None, target: int, kw: str, secondary: list,
                     researched: bool = False):
        """(floor, ceiling, keyword minimums). Keywords the founder named: the main one three
        times, each secondary twice - the client's editor asked for more than the one
        mention each they were getting. Keywords we researched ourselves: the main one
        twice, each secondary once. Four exact uses of "AI marketing automation for small
        businesses" in a 900-word post - in the headings, the second sentence and the
        close - read as an article written around a keyword list, which is what the founder
        called it. A question-length keyword is stuffing at more than two."""
        ceiling = int((asked or target) * (1.1 if asked else self._CEILING))
        keyword_min = {k: 1 if researched else 2 for k in secondary if k}
        if kw:
            keyword_min[kw] = 2 if researched or len(kw.split()) > 6 else 3
        return asked or target, ceiling, keyword_min

    # An article is published to be useful first, wherever it sits. "Benefit-led,
    # conversion-focused" turned a Agentra post into a product page: 19 integrations
    # stated three times, a section built only to make the product the answer.
    _DEST_BRIEF = {
        "website": "This article is published on the company's website: useful to the "
                   "reader first, easy to scan, with the company as one natural answer.",
        "third_party": "This is a GUEST POST for a third-party publication - neutral, "
                       "authoritative, value-first journalism tone. NO salesy promotion; earn "
                       "the reader's trust. At most one subtle, natural mention of us.",
        "blog": "This article is published on the company's blog, with a clear point of view.",
    }

    def _default_blog_words(self, serp: dict, destination: str) -> int:
        low, default, high = self._BLOG_WORDS.get(destination, self._BLOG_WORDS_DEFAULT)
        median = (serp or {}).get("median_words")
        return min(max(int(median), low), high) if median else default

    def _blog_brief(self, topic: str, kw: str, secondary: list, audience: str, tone: str,
                    dest_brief: str, target: int, ceiling: int | None = None,
                    keyword_min: dict | None = None) -> str:
        """What the article is and the rules it keeps - read by the writer and the coach."""
        from app.services.content.enrich import tables
        limit = f", never more than {ceiling}" if ceiling else ""
        uses = "; ".join(f"'{k}' at least {n} times" for k, n in (keyword_min or {}).items())
        # With no keyword named or researched the topic stood in for one, and a fourteen-word
        # headline was worked into the opening as "must evaluate how agencies turn a client brief...".
        keyword = kw if kw and kw.strip().lower() != topic.strip().lower() else ""
        return (
            f"THE ASSIGNMENT: a full article titled or about '{topic}'"
            + (f", target keyword '{keyword}'" if keyword else "")
            + f"{self._opt_list('secondary keywords', secondary)}"
            f"{self._opt('audience', audience)}, tone: {tone}, about {target} words{limit}.\n"
            f"{dest_brief}\n"
            "THE TITLE: when the founder gave the topic as a headline, that headline is the "
            "H1 exactly as they wrote it - nothing added to it, not even the keyword.\n"
            + (f"KEYWORD USE: {uses}.\n" if uses else "")
            + ("KEYWORDS: the target keyword goes in the H1 when the H1 is yours to write, and "
               "once early, inside a sentence that develops the reader's problem - never as a "
               "sentence of its own. Past that, a keyword appears only where it is the wording a "
               "person would use; the same exact phrase repeated reads as written around a "
               "keyword list, so later mentions say it the way people do. A keyword goes in a "
               "subheading only when it is the question a reader would type. Never listed, never "
               "bold. A keyword the founder named and the article leaves out is a brief not met.\n"
               if keyword or secondary else
               "KEYWORDS: none was named. Write about the topic in the words a reader would use; "
               "the headline is not repeated word for word in the body.\n")
            + "HEADINGS promise what their section delivers: a heading that names tools, steps "
            "or costs is followed by those tools, steps or costs; otherwise the heading says "
            "what the section actually covers.\n"
            "WHEN THE ARTICLE IS OURS (no CLIENT block): it is useful to a reader who never "
            "buys from us. Most of it is advice that stands on its own; the company appears "
            "where it is the natural answer. Before the FAQ, paragraphs that mention the company "
            f"or its product stay under {self._ARTICLE_PRODUCT_SHARE:.0%} of the article and name at "
            f"most {self._ARTICLE_FEATURES} product features - this is counted, and a draft past it "
            "is sent back; questions about the product are answered in the FAQ. Each product fact "
            "is stated once. Where the company does appear, show its named roles doing a specific "
            "task rather than describing the concept.\n"
            "A CLIENT'S ARTICLE: when a CLIENT block is in the material, everything said about "
            "that company - what it offers, where it works, how its crew works, what it uses - "
            "comes from that block alone, in the FAQ as much as anywhere. 'We' speaks only for "
            "what the block says the company does; anything else is general advice to the "
            "reader, never a practice claimed as the company's. A service it "
            "does not list is not one it offers; say nothing rather than add one. Where it "
            "serves a named place, speak to readers there.\n"
            + tables.BRIEF
            + "THE BRAND NAME is copied character for character from the material every time.\n"
            "FACTS: an agency, a regulation, a code, a fee, a lead time or a figure appears only "
            "when the research names it. Without that, tell the reader what to ask their local "
            "office instead. No testimonials, customer quotes, named customers, ratings, "
            "results or certifications unless that exact proof is in the material. Never "
            "invent a statistic, price, duration or dimension to sound concrete; say what it "
            "depends on instead.\n"
            "The founder's own requested format, paragraph count or word range overrides any "
            "default here."
        )


    def _founder_words(self) -> str:
        job = getattr(self, "_job", None)
        try:
            return job.render(viewer=(getattr(self, "node", None) or {}).get("name") or "") \
                if job is not None else ""
        except Exception:
            return ""


    # Principles only - no quoted phrases to imitate or avoid. A model copies the
    # examples in its brief; given a list, it writes around it in the same voice.
    #
    # THE REGISTER, MEASURED. Human-written posts (the client's own, and a published
    # agency article) run ~11 words a sentence, a quarter of a comma each, almost no
    # "you", no contractions, and state the work in the third person. Our warm "talk to
    # the reader as you and advise" voice ran 15-19 words, over a comma a sentence, and
    # scored 96.2% AI on ZeroGPT; this register with the company's own writing as a voice
    # sample (writer_research._voice_sample) 70-85%. Under 30% takes the detector pass.
    #
    # SHOW THE WORK. The NCA post read as written by someone who does the job because its
    # material was physical - sewer lines, roots, a test pit. A Agentra post from abstract
    # material came back as concepts (workflow, automation, departments) the founder
    # called "SEO article generated around keywords". Every reader has a week with real
    # tasks in it; that is where the concrete detail comes from when the material has none.
    _WRITER_SYSTEM = (
        "You write web articles for a business. The founder's explicit length, section "
        "count, format and ending override every default below.\n"
        "REGISTER\n"
        "- Complete, flowing sentences in natural word order. Each one is a whole thought "
        "of at least five words that follows from the sentence before it; connect related "
        "facts in one sentence with the transition a person would use - cause, result, "
        "time or condition - instead of stacking short ones. Never a fragment or a clipped "
        "line of two to four words.\n"
        "- The trade's precise nouns and verbs rather than everyday general words. Describe "
        "what the work involves, what causes what, and what it costs, in the third person.\n"
        "- Address the reader only where a step is theirs to take. No conditional openings, "
        "no conversational asides, idioms or figures of speech, no contractions, and no "
        "questions outside headings.\n"
        "- Say it plainly: no metaphor, paradox or neat contrast built to sound clever. A "
        "sentence that needs a second read to see what it means is rewritten as what "
        "actually happens.\n"
        "- Say who does what; no hype, no overstatement.\n"
        "SUBSTANCE\n"
        "- Show the work in the reader's own week: each section rests on a concrete "
        "situation the reader recognises - the actual tasks, tools, people and moments - "
        "before any general point. Categories and concepts alone explain nothing. A "
        "situation not taken from the material is plainly an example, with no invented "
        "figures.\n"
        "- Hold a view where the material supports one, and give the reasoning.\n"
        "SHAPE\n"
        "- An H1, then two or three short paragraphs without a heading that start from one "
        "specific detail in the material - never a generalisation, and never the title "
        "restated.\n"
        "- Five to seven sections as ## headings, each answering one thing the reader has "
        "to decide or do; mostly prose, paragraphs of one to four sentences. "
        "A list only where the content is a set; its items are full sentences, not all "
        "opening with the same label.\n"
        "- For a company's article: one natural invitation to talk to the company mid-way, "
        "and a short close with one call to action - never labelled or headed as one.\n"
        "- '## Frequently Asked Questions' near the end: three or four questions as ### "
        "headings, each answered in two or three sentences of advice. Ask only what the "
        "material answers: a question it leaves open - security, compliance, an integration "
        "it does not name - is left out, not answered in general terms.\n"
        "- When the material names a person who runs the company, a two-sentence author bio "
        "of that person from those facts alone. The company's AI staff and product personas "
        "are never the article's authors.\n"
        "- No AI status, word counts or notes in the article; no horizontal rules, emoji, em "
        "dashes or bold keywords.\n"
        "Output ONLY the article in markdown - no preamble, no notes, no code fence."
    )

    @staticmethod
    def _voice_brief(sample: str) -> str:
        return ("\nVOICE SAMPLE - writing this company's own team published. Write the article "
                "in that voice: match how long its sentences run, how they open and connect, "
                "its word choices and its paragraph shape. It wins over the voice defaults "
                "where they differ. Take nothing else from it: no sentence, fact or claim - "
                "the MATERIAL is the only source of facts.\n<<<\n" + sample + "\n>>>\n")

    #: Scored on ZeroGPT from one captured brief: DeepSeek at 0.75 came back 66%, at 1.1
    #: 38-82%, at 1.2 and 1.3 the prose came apart ("mis ident not only lines shut site
    #: access down service", leaked end-of-text tokens) and scored 3-5% because it was
    #: broken. 1.1 is the warmest that stays clean; the grammar read catches a draft that
    #: did not, and it is written again cooler.
    _DRAFT_TEMPERATURE = 1.1
    _SAFE_TEMPERATURE = 0.75
    #: Grammar errors per 100 words above which a draft has come apart: clean 1.1 drafts
    #: read 0, the broken 1.3 one 2.7.
    _BROKEN_ERRORS = 1.5

    def _draft_article(self, brief: str, grounding: str, target: int, extra: str = "") -> str:
        """One article in markdown. `extra` is an improved instruction for this attempt
        (see draft_loop); it overrides the defaults where they conflict."""
        from app.services.content.prose_model import ARTICLE_PROVIDERS, prose_complete
        from app.services.departments.marketing_foundation import HEADING
        founder = self._founder_words()
        messages = [
            {"role": "system", "content": self._WRITER_SYSTEM},
            {"role": "user", "content":
                (f"{founder}\n\n" if founder else "") + brief
                + f"\n\nMATERIAL (the only source of facts):\n{grounding}"
                + "\n\nPlan the sections yourself, then follow the founder's format and "
                  "total word budget."
                + (f"\n\nINSTRUCTIONS FOR THIS ATTEMPT (they win where they conflict with "
                   f"the defaults above):\n{extra}" if extra else "")
                + f"\n\nWrite the finished article now, about {target} words."}]
        # Once: the material usually carries the playbook already, and sent in both places it was half
        # of what the draft cost.
        if not self._task_targets_foreign_site() and HEADING not in grounding:
            foundation = self._marketing_foundation_block(
                for_article=True, voice_in_prompt=brand_voice.in_prompt(grounding))
            if foundation:
                messages[0]['content'] += '\n\n' + foundation
        out = self._unfence(prose_complete(messages, temperature=self._DRAFT_TEMPERATURE,
                                           max_tokens=16000, thinking=False,
                                           providers=ARTICLE_PROVIDERS))
        if self._came_apart(out):
            log.info("article draft came apart at the draft temperature - writing it cooler")
            out = self._unfence(prose_complete(messages, temperature=self._SAFE_TEMPERATURE,
                                               max_tokens=16000, thinking=False,
                                               providers=ARTICLE_PROVIDERS))
        return out

    def _came_apart(self, text: str) -> bool:
        """A draft that stopped being English: a leaked model token, or grammar errors at a
        rate no clean draft reaches. A grammar check that could not run proves nothing."""
        if not text:
            return False
        if "<|" in text:
            return True
        grammar = self._quality.grammar_check(text)
        if grammar.get("status") != "verified":
            return False
        return (grammar.get("issues") or 0) * 100 / max(1, len(text.split())) > self._BROKEN_ERRORS


    def _staff_names(self) -> list[str]:
        """First names of this company's AI staff, read once a run."""
        if "_staff" not in self.__dict__:
            names: set[str] = set()
            try:
                from app.repositories.agent_repository import AgentRepository
                from app.repositories.department_repository import DepartmentRepository
                for dept in DepartmentRepository().get_by_company(self.company_id) or []:
                    names |= {str(n.get("name")).split()[0] for n in
                              AgentRepository().get_by_department(dept["id"]) or [] if str(n.get("name") or "").strip()}
            except Exception as e:
                log.debug(f"staff names not read: {e}")
            self.__dict__["_staff"] = sorted(names)
        return self.__dict__["_staff"]

    @staticmethod
    def _headline_locked(topic: str, request: str) -> bool:
        """The founder wrote this topic as a headline: word for word in their request."""
        norm = lambda s: " ".join((s or "").lower().split())
        return len(topic.split()) >= 4 and norm(topic) in norm(request)

    def _normalize_draft(self, body: str, topic: str, locked: bool = False) -> tuple[str, str]:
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
        title = first.lstrip("#").strip() if first.startswith("# ") else topic.strip()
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

    # ── The article pipeline: write, check, and let the model improve its own prompt ──
    # One call writes; code and one audit call check; only a failing draft costs more
    # (see draft_loop and quality_gate).


    @staticmethod
    def _meta_description(markdown: str) -> str:
        """The opening paragraph, cut at a word to fit a search result."""
        from app.services.content.enrich.markdown_links import plain
        for block in re.split(r"\n\s*\n", plain(markdown)):
            text = " ".join(block.replace("**", "").split())
            if text and not text.startswith(("#", "-", "*", "|")):
                return text if len(text) <= 155 else text[:152].rsplit(" ", 1)[0] + "..."
        return ""

    def _simple_article(self, topic: str, brief: str, grounding: str, target: int,
                        keywords: list, floor: int | None, request: str,
                        ceiling: int | None = None, keyword_min: dict | None = None,
                        checks: tuple = (), link=None):
        """(article, title, report) through the shared quality gate, or None when nothing
        was written. `checks` run on each draft beside the gate's own; `link(final)` returns
        the finished article with its links (enrich.Linked)."""
        lessons = self._writing_lessons(f"blog article {topic}")
        if lessons:
            brief += "\nLESSONS FROM EARLIER DRAFTS (follow them):\n" + "\n".join(
                f"- {lesson}" for lesson in lessons)
        task = getattr(self, "_task", "") or ""
        # Set in code, so no attempt is spent on a headline the model rewrote.
        locked = self._headline_locked(topic, f"{request}\n{task}")

        def normalize(md: str) -> str:
            md = without_ai_byline(md, self._staff_names())
            return self._finish_article(*self._normalize_draft(md, topic, locked)) if md else ""

        out = self._quality_gate(
            write=lambda extra: self._draft_article(brief, grounding, target, extra=extra),
            brief=brief, material=grounding,
            sources=f"{grounding}\n{request}\n{task}\n{brief}",
            keywords=keywords, floor=floor, request=request, expect_faq=True,
            normalize=normalize, ceiling=ceiling, keyword_min=keyword_min, extra_checks=checks)
        if out is None:
            return None
        final, report = out
        title = self._normalize_draft(final, topic, locked)[1]
        if link is not None:
            # After every rewrite: the words are final, and only links are put on them.
            linked = link(final)
            final = linked.text
            report = {**report, "final": final, "links": linked.as_dict()}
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
        # ONE ARTICLE PER TOPIC PER TURN. Told "not cleared for publication", the writer
        # called this tool twice more for the same topic: three drafts, eight paid detector
        # scans, and the one shipped was the last and worst (52%) while a 6% draft was
        # discarded. The quality gate has already run its fix rounds; another call is a
        # fresh draft that throws that work away. It returns the article already written.
        written = self.__dict__.setdefault("_articles_this_turn", {})
        key = " ".join(topic.lower().split())
        if key in written:
            log.info("write_blog_post called again for the same topic - "
                     "returning the article already written")
            return written[key]
        out = self._write_blog_post_once(topic, args, request)
        if isinstance(out, tuple) and isinstance(out[0], dict) and out[0].get("success"):
            written[key] = out
        return out

    #: The founder's answers, where they bear on the topic. Written from the site alone, an article
    #: had no view of its own and opened on a generalisation about "operational friction".
    _FOUNDER_BRIEF = (
        "\nTHE FOUNDER'S OWN WORDS are in the material. Where they bear on the topic, the opening "
        "starts from the founder's story or the moment on screen, told as what happened at this "
        "company (never as a customer's), and the article argues the founder's view of what the "
        "field gets wrong, with the reasoning, as its point of view. Retell them; add nothing to "
        "them.\n")

    def _founder_told(self) -> str:
        """The founder's own answers for an article of ours; "" for a client's or when none were given."""
        if self._task_targets_foreign_site():
            return ""
        try:
            from app.services.content import founder_voice
            return founder_voice.as_source(self.company_id)
        except Exception as e:
            log.debug(f"founder answers unavailable: {e}")
            return ""

    def _write_blog_post_once(self, topic: str, args: dict, request: str):

        kw = args.get("target_keyword") or topic
        secondary = self._keyword_list(args.get("secondary_keywords"))
        destination = (args.get("destination") or "blog").lower()
        tone = args.get("tone") or "professional"
        research_ok = self._external_research_allowed(args)
        pages = self._read_site_pages(topic)
        evidence, serp, results = self._blog_evidence(topic, kw, request, destination, research_ok)
        guessed = [k for k in [args.get("target_keyword") or "", *secondary] if k]
        research = None
        if research_ok and not self._founder_named(guessed):
            research = self._research_keywords(topic, guessed, serp)
            if research:
                kw, secondary = research.primary, list(research.secondary)

        # An asked-for length is enforced exactly; without one the article is sized to
        # what ranks, and only a draft well short of that is sent back.
        asked_words = self._target_words(args.get("word_count"))
        target = asked_words or self._default_blog_words(serp, destination)
        floor, ceiling, keyword_min = self._blog_limits(
            asked_words, target, kw if kw != topic else "", secondary,
            researched=research is not None)
        brief = self._blog_brief(topic, kw, secondary, args.get("audience") or "", tone,
                                 self._DEST_BRIEF.get(destination, self._DEST_BRIEF["blog"]),
                                 target, ceiling, keyword_min)
        if research:
            brief += "\n" + research.brief()
        # The company's own published writing as the voice. With research off it is read
        # only for a client the founder named - their site is their material.
        voice = self._voice_sample(topic) if research_ok or self._foreign_site_url() else ""
        if voice:
            brief += self._voice_brief(voice)
        if not research_ok:
            grounding = evidence
        else:
            grounding = self._grounded_context(
                brief, evidence + self._serp_brief(serp)
                + self._guidance_block(f"{topic} {self._task}"),
                recall_query=f"blog post {topic} brand voice", for_article=True)
        told = self._founder_told()
        if told:
            # In the material, so the checks count it as said; in the brief, so the article uses it.
            brief += self._FOUNDER_BRIEF
            grounding = f"{grounding}\n\n{told}"
        keywords = [k for k in [kw, *secondary] if k and k != topic]
        sources = self._article_sources(results)
        done = self._simple_article(topic, brief, grounding, target, keywords, floor, request,
                                    ceiling, keyword_min, checks=self._article_checks(serp),
                                    link=lambda md: self._link_article(md, pages, sources))
        if done is None:
            return self._empty_llm("write_blog_post")
        article_md, title, report = done
        self._primary_deliverable = article_md
        sections = len(re.findall(r"(?m)^#{1,6}\s+\S", article_md))
        self._auto_save(f"Blog post '{title}' ({destination}): {sections} sections, "
                        f"keyword='{kw}', tone={tone}")
        return self._blog_result(article_md, title, topic, destination, serp,
                                 target, sections, report, research)

    def _blog_result(self, article_md: str, title: str, topic: str, destination: str,
                     serp: dict, target: int, sections: int,
                     report: dict | None, research=None):
        """The tool result for Alex, and the action carrying the exact article."""
        result = {"success": True, "title": title, "sections": sections,
                  "destination": destination,
                  "meta_description": self._meta_description(article_md),
                  "content": article_md,
                  "instruction": "Show this FULL article content to the user verbatim in your "
                                 "reply. Do NOT just say you saved it - display the actual blog "
                                 "text."}
        if serp:
            result["serp_informed"] = {"ranking_pages_studied": serp["pages_measured"],
                                       "ranking_median_words": serp["median_words"],
                                       "target_length": target}
        notes: list[str] = []
        if research:
            result["keyword_research"] = research.as_dict()
            notes.append(
                f"Keywords researched (none were given): '{research.primary}'"
                + (f"; also {', '.join(repr(k) for k in research.secondary)}"
                   if research.secondary else "")
                + f". From {len(research.searches)} Google searches, "
                f"{(serp or {}).get('pages_measured', 0)} ranking pages and the client's site."
                + (f" Questions answered in the FAQ: "
                   f"{', '.join(repr(q) for q in research.questions)}."
                   if research.questions else ""))
            linked = self._client_pages(topic).get("linked")
            if linked:
                notes.append(f"Read the client's existing post ({linked['url']}, "
                             f"{linked['words']} words)"
                             + (f"; this version covers what it misses: "
                                f"{'; '.join(research.gaps)}." if research.gaps else "."))
        result["quality"] = self._quality_summary(report)
        links = (report or {}).get("links") or {}
        if any(links.values()):
            result["links"] = links
            notes.append(f"Linked {len(links['internal'])} of the site's own pages"
                         + (f" and cited {len(links['cited'])} source(s), listed at the end"
                            if links["cited"] else "")
                         + (f"; took out {len(links['removed'])} link(s) to addresses nobody "
                            "gave the writer" if links["removed"] else "") + ".")
        if report:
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
                # Over the limit is also "not met"; it once read "1245 words, short of the
                # 1000-word target".
                limit = report.get("word_count_limit")
                notes.append(
                    f"It came in at {report['word_count']} words, over the {limit}-word limit."
                    if limit and report["word_count"] > limit else
                    f"It came in at {report['word_count']} words, short of the "
                    f"{report['word_count_target']}-word target.")
            if report.get("placeholders"):
                notes.append(f"{report['placeholders']} [PLACEHOLDER] marker(s) need a real "
                             "figure before this goes live.")
            if report.get("unsourced_claims"):
                notes.append("Check these before publishing - they are not in any source we "
                             "read: " + "; ".join(map(str, report["unsourced_claims"][:5])))
        else:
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
            "Final .md saved. Show the FULL article verbatim. This is the finished article: "
            "its checks and fix rounds have run, so do not call write_blog_post again for "
            "this topic - report anything still open to the founder instead. "
            f"The article is EXACTLY {report['word_count']} words - this was counted "
            "programmatically. State THIS number if you mention length; never estimate "
            "or invent a word count."]
        if report.get("placeholders"):
            parts.append(
                f"NOTE: the draft contains {report['placeholders']} [PLACEHOLDER - needs a real "
                "figure] marker(s). Tell the user where they are and that a real figure must go "
                "in before publishing.")
        if not report.get("word_count_met"):
            over = (report.get("word_count_limit") or 0) and \
                report["word_count"] > report["word_count_limit"]
            parts.append(
                f"It runs OVER the {report['word_count_limit']}-word limit - say so plainly "
                "and offer to cut it." if over else
                f"It is SHORT of the {report['word_count_target']}-word target - say so plainly "
                "and offer to expand it.")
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


