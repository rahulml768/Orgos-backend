"""Shared base for content-side marketing agents (SEO, Content Writer, Brand Voice).

Memory-aware LLM calls, auto-save, file publishing, and dynamic role briefs
(company + team memory status - not static-only prompts).
"""

from __future__ import annotations

import re
import threading

from app.agents.base import EmployeeAgent, MEM_SNIPPET_CHARS
from app.agents.marketing.copy_critique import CopyCritiqueMixin
from app.agents.marketing.designer_requests import DesignerRequestMixin
from app.agents.marketing.quality_gate import QualityGateMixin
from app.agents.marketing.social_copy import SocialCopyMixin
from app.services.content.content_quality import ContentQuality
from app.services.content.word_count import parse_target_words, words_from_task
from app.core.logger import get_logger

log = get_logger(__name__)

# Web evidence handed to the writer. This was 720 characters - about two sentences -
# and the blog path passed none at all, so a 1,500-word article was generated from its
# own title. With nothing real to say, the model fills the space with structure: an
# opener, an objection, a summary, repeated per section. That scaffolding is what reads
# like a bot, and no prompt fixes it, because the prompt isn't the problem - the empty
# context is. Give it material and it has something to write instead of a template.
_WEB_CAP = 9000         # max chars of web evidence per tool call
_SNIPPET_CAP = 900      # max chars kept from a single search result
_MEM_CTX_CAP = 8        # max memory lines injected into LLM
_RESULT_SAMPLE = 3        # max items returned in tool JSON (full data is in files)

# Where copy invents things, and what to do about it. Attached to every grounded prompt.
#
# Measured on a real LinkedIn post Quinn wrote with the company fact sheet in context. The
# facts it HAD it used perfectly - which departments are live, that the unshipped ones are
# not charged for, that every action needs approval. Then it added "end-to-end encryption,
# role-based access, data never leaves your cloud environment", and "replace the cost of
# multiple hires with a predictable subscription".
#
# None of that is on the site. Security and pricing were simply ABSENT from the context,
# and absence is what a model fills. An "objection-busting" section is the worst case: the
# format demands an answer to every doubt, so a doubt with no recorded answer gets an
# invented one - stated as confidently as the true lines beside it.
#
# Four subjects are named because these are the ones that cost something real. A wrong
# adjective is embarrassing; a security claim is a lie told to a buyer, a price is a
# promise, a guarantee is a contract, and a customer result is a fabricated reference.
_CLAIM_RULE = (
    "GROUND EVERY CLAIM IN THE CONTEXT ABOVE. State only what the context supports. "
    "Where it is silent, WRITE NOTHING on that subject - do not reason from what is "
    "usually true of products like this, and never fill a gap because a section seems to "
    "need filling.\n"
    "These are forbidden unless the context states them outright:\n"
    "- SECURITY and compliance: encryption, certifications, where data is stored, access "
    "controls. Say nothing rather than something plausible.\n"
    "- PRICING and billing: amounts, per-seat, per-department, subscriptions, discounts, "
    "what is charged for. \"Free while in early access\" is not a subscription model.\n"
    "- GUARANTEES: uptime, delivery times, results, refunds, SLAs.\n"
    "- CUSTOMER RESULTS: named customers, testimonials, percentages achieved.\n"
    "- HOW TO GET IT: a waitlist, a demo booking, a trial length or a sign-up step the "
    "context does not describe. Point to what the context says exists, or to nothing.\n"
    "- WHAT THE PRODUCT DOES, STRONGER THAN SAID: how fast, how "
    "automatically, where results appear, or that it learns and improves on its own. "
    "Describe a capability exactly as the context does - an inflated one is an invented "
    "claim too, and the easiest kind to write without noticing.\n"
    "If an objection or a section cannot be answered from the context, drop it. Copy that "
    "says less and is true beats copy that answers everything and cannot be defended."
)


class ContentBaseAgent(CopyCritiqueMixin, SocialCopyMixin, QualityGateMixin,
                       DesignerRequestMixin, EmployeeAgent):

    # ── Per-piece state that survives parallel tool calls ─────────────────────
    #
    # A round's tool calls run in parallel threads on ONE agent. Two plain attributes were
    # shared between them: `_primary_deliverable`, which the last article to finish
    # overwrote (asked for several, the founder saw one), and `_last_sources`, which the
    # fabrication gate of one article read while another article's research sat in it.

    @property
    def _last_sources(self) -> str:
        tls = self.__dict__.get("_sources_tls")
        return getattr(tls, "value", "") if tls is not None else ""

    @_last_sources.setter
    def _last_sources(self, value: str) -> None:
        tls = self.__dict__.setdefault("_sources_tls", threading.local())
        tls.value = value or ""

    @property
    def _primary_deliverable(self) -> str:
        pieces = self.__dict__.get("_deliverables") or []
        return "\n\n---\n\n".join(p for p in pieces if p)

    def _add_deliverable(self, text: str) -> str:
        """Add a piece to what this run shows, and hand back THAT piece.

        Reading `_primary_deliverable` gives every piece so far. A tool that set its piece
        and then returned the property handed its caller the earlier calls' output too:
        asked to research a second company, it returned the first company's research under
        the second one's name - and a writer would have read it as that company's.
        """
        self._primary_deliverable = text
        return (text or "").strip()

    @_primary_deliverable.setter
    def _primary_deliverable(self, value: str) -> None:
        """Adds a piece; a new version of a piece already here (same first line - its
        title) replaces it rather than printing both. Empty resets."""
        lock = self.__dict__.setdefault("_deliverables_lock", threading.Lock())
        with lock:
            pieces = self.__dict__.setdefault("_deliverables", [])
            text = (value or "").strip()
            if not text:
                pieces.clear()
                return
            head = text.split("\n", 1)[0].strip().lstrip("#").strip().lower()
            for i, p in enumerate(pieces):
                if p.split("\n", 1)[0].strip().lstrip("#").strip().lower() == head:
                    pieces[i] = text
                    return
            pieces.append(text)
    """Shared executor base for content-side marketing specialists."""

    ROLE: str = ""

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        # Lazy, to keep the agents package out of an import cycle - see
        # ResearchAnalyst.__init__ for the whole story. Short version: this service
        # imports marketing.schemas, marketing/__init__ imports every agent, and every
        # agent imported this service, so whoever got there first decided whether it
        # worked. The proactive review got there first and lost, silently, every morning.
        from app.services.analytics.research_deliverable_service import (
            ResearchDeliverableService,
        )

        self._files = ResearchDeliverableService()
        self._quality = ContentQuality()
        self._artifacts: list[dict] = []
        self._mem_cache: dict[str, list] = {}
        # Everything we actually knew when writing - the fabrication gate's source of truth.
        self._last_sources: str = ""
        # Full prose deliverable to show the user IN CHAT (not just a summary).
        self._primary_deliverable: str = ""

    # ── Delegated work must go through a writing tool ──────────────────────────

    def _force_tool_on_delegate(self) -> bool:
        """Content deliverables MUST be produced by a write_* tool, never typed
        straight into the reply: the quality gate and the file publishing live inside
        those tools (see `_quality_gate`), and copy typed into the reply skips both."""
        return True

    def _delegated_task_suffix(self) -> str:
        # Directors still delegate rather than write - keep the base behaviour.
        if self._children:
            return super()._delegated_task_suffix()
        return (
            "\n\nThis is a delegated subtask - produce the full deliverable NOW by CALLING the "
            "right writing tool (write_blog_post, write_landing_page, write_social_posts, …). "
            "Do NOT write the content directly in your reply. Those tools run the human-touch "
            "gate, enforce the requested word count and publish the file; content typed straight "
            "into a reply skips all of it and is not a deliverable. If a length was requested, "
            "pass word_count - it is measured and enforced, not a hint."
        )

    # ── Dynamic role brief (not static) ───────────────────────────────────────

    def _specialty_brief(self) -> str:
        """Subclass hook - role-specific DO/DON'T rules."""
        return ""

    def _role_brief(self) -> str:
        return self._content_brief()

    def _content_brief(self) -> str:
        specialty = self._specialty_brief()
        status = self._live_status()
        return (
            f"{specialty}\n"
            f"STATUS: {status}\n"
            "MEMORY: recall before starting - build on past work, don't repeat. "
            "save_learning after every deliverable.\n"
            "NEVER INVENT FACTS ABOUT THE CLIENT OR THEIR CUSTOMERS. The test is whether you "
            "are ASSERTING SOMETHING HAPPENED that you cannot point to in the research, context "
            "or memory you were given - not whether you named it precisely. Stripping the "
            "specifics does not make an invented claim safe: an unnamed customer, an unquantified "
            "improvement and a vague timeframe are still a story about work that may never have "
            "been done, and it reads to the public as the client's own testimony. A page you "
            "cannot source is false advertising the CLIENT gets sued for, not you. So a client "
            "engagement, an outcome, a credential, a partnership or a track record either came "
            "from your material or does not go in - write the real benefit without the fake "
            "proof, or leave a clearly marked [PLACEHOLDER - needs a real example] for them to "
            "fill in. Sounding concrete is never worth manufacturing evidence.\n"
            "GET PROPER NOUNS EXACTLY RIGHT. A company, product or person's name is copied "
            "character-for-character from what you were given, never re-spelled from memory or "
            "from how it sounds. Copy that misspells the client's own name is unusable no matter "
            "how good the writing is, and it is the first thing they will notice.\n"
            "OUTPUT: produce the FULL finished deliverable as readable text the user can see in chat. "
            "Prose (blogs, landing pages, posts) → readable .md, never a spreadsheet. "
            "Structured data (calendars, email sequences, ad variants) → CSV/xlsx tables.\n"
            "NEVER PROMISE VISUALS YOU DID NOT PRODUCE. You write words; you cannot create "
            "images. Do not add an 'Image assets (to attach)' list, a 'suggested visuals' "
            "section, or describe a hero shot / screenshot / illustration as though it is "
            "part of the delivery - the user reads that as a file they are about to receive, "
            "and nothing was ever generated. If the piece needs a visual, say so in ONE plain "
            "line ('needs a hero image - the designer has not made one yet') and stop there. "
            "A described image is not an image."
        )

    def _live_status(self) -> str:
        """Lightweight, cached snapshot of memory + role-specific context."""
        parts: list[str] = []
        try:
            mine = self._cached_mem("agent", lambda: self._memory.get_agent_memory(
                self.company_id, self._agent_id, 3))
            dept = self._cached_mem("dept", lambda: self._memory.get_department_memory(
                self.company_id, self._dept_id, 2))
            if mine:
                parts.append(f"your past work: {len(mine)} entries")
            if dept:
                parts.append(f"team memory: {len(dept)} entries")
        except Exception:
            pass

        extra = self._role_status_extra()
        if extra:
            parts.append(extra)

        if self._artifacts:
            parts.append(f"files this run: {len(self._artifacts)}")

        return ", ".join(parts) if parts else "no prior memory - save learnings after first deliverable"

    def _role_status_extra(self) -> str:
        """Override for role-specific dynamic hints (brand voice on file, etc.)."""
        return ""

    def _cached_mem(self, key: str, fetcher) -> list:
        if key not in self._mem_cache:
            try:
                self._mem_cache[key] = fetcher() or []
            except Exception:
                self._mem_cache[key] = []
        return self._mem_cache[key]

    # ── Context-aware LLM (company + memory + evidence) ───────────────────────


    def _is_foreign_site(self, url: str) -> bool:
        """True when `url` is a live site that is not ours.

        The task text is not the only place a foreign target appears. A tool can be handed
        the URL in its arguments while the sentence names only a brand - "content brief for
        'nucleo analytics'" - and then the task-only check found nothing, our own
        positioning was injected, and the brief for a client's homepage came back pitching
        an "AI Workforce Platform: The Agentra Advantage". Whoever knows the target says so.
        """
        try:
            from app.services.content.landing_page_target import hosts_match

            if not (url or "").strip():
                return False
            own = (self._company_website() or "").strip()
            return True if not own else not hosts_match(url, own)
        except Exception:
            return False

    def _task_targets_foreign_site(self) -> bool:
        """True when the job names a website that is not our stored company site.

        Principle: brand strategy belongs to the brand the page is FOR. If the founder
        pointed at another live site, our account profile / DaaS positioning is the wrong
        source of truth and must not contaminate the deliverable.
        """
        return bool(self._foreign_site_url())

    def _foreign_site_url(self) -> str:
        """The other company's site this job is for, or "" when it is for us.

        Read from the founder's own words as well as the brief. Alex restates the ask for
        the specialist, and a restatement drops things: "write a blog for NCA Excavating
        ... using the provided keywords" reached the writer with neither the site nor the
        keywords, so the check found no foreign site and our own strategy was loaded into
        a client's article. The job file keeps what the founder actually wrote."""
        try:
            from app.services.content.landing_page_target import extract_url_from_text

            job = getattr(self, "_job", None)
            for text in (getattr(self, "_task", "") or "", getattr(job, "request", "") or ""):
                url = extract_url_from_text(text)
                if url and self._is_foreign_site(url):
                    return url
        except Exception:
            pass
        return ""

    def _research_handoff_from_task(self) -> str:
        """Morgan's findings (or any 'Input from research_analyst' block) from the
        delegated task. Content tools that ignore _task silently drop the research
        handoff — pull it here so every _llm_json_ctx call can ground in it."""
        task = (getattr(self, "_task", None) or "").strip()
        if not task:
            return ""
        low = task.lower()
        marker = "input from research_analyst"
        idx = low.find(marker)
        if idx < 0 and "headline points" not in low:
            return ""
        chunk = task[idx:] if idx >= 0 else task
        return (
            "RESEARCH HANDOFF (ground claims here only — do not invent metrics, "
            "multipliers, or case studies absent from this block):\n"
            + chunk[:3500]
        )

    def _llm_json_ctx(self, instruction: str, evidence: str = "",  # noqa: C901
                      *, max_tokens: int = 2400, recall_query: str = "",
                      include_company_context: bool = True,
                      critique_copy: bool = True, writing: bool | str = False) -> dict:
        """Call the writing model with grounded context.

        `include_company_context=False` is for work explicitly commissioned for a
        different website/brand. In that case, injecting our account profile, brand
        strategy, or company memory would contaminate the deliverable with the wrong
        company. The caller must provide the target site's evidence instead.

        When the task itself names a foreign website, company context is skipped by
        default even if the caller forgot — otherwise capture-form / CTA tools silently
        re-inject our strategy while the landing page was meant for someone else.
        """
        if include_company_context and self._task_targets_foreign_site():
            include_company_context = False
        enriched = self._grounded_context(instruction, evidence, recall_query=recall_query,
                                          include_company_context=include_company_context)
        # Passed only when set, so an override or a stand-in written before it still fits.
        data = self.llm_json(instruction, enriched, max_tokens=max_tokens, **({"writing": writing} if writing else {}))
        if critique_copy and include_company_context:
            data = self._improve_copy_fields(
                data, topic=(recall_query or instruction)[:80])
        return data

    def _grounded_context(self, instruction: str, evidence: str = "", *,
                          recall_query: str = "", include_company_context: bool = True,
                          for_article: bool = False) -> str:
        """Everything the writer is allowed to know, as one block: the company, its
        voice and strategy, memory, the claim rule and the research. Records it as the
        fabrication gate's sources. Shared by the JSON writers and the long-form writer,
        which writes plain markdown and so cannot go through llm_json."""
        if include_company_context and self._task_targets_foreign_site():
            include_company_context = False

        # Research from Morgan (or a prior hop that still carries it) must reach every
        # content tool, not only the ones that remembered to pass evidence=.
        handoff = self._research_handoff_from_task()
        if handoff:
            evidence = f"{evidence}\n\n{handoff}".strip() if evidence else handoff

        ctx_parts: list[str] = []
        query = recall_query or instruction[:80]
        from app.services.company import brand_voice
        extra_ctx = self._extra_llm_context(recall_query) if include_company_context else ""

        # Who we are, always first - so the model builds for THIS company, not a
        # generic one, even when memory is thin. See _company_profile_line.
        if include_company_context:
            profile = self._company_profile_line()
            if profile:
                ctx_parts.append(profile)
            # The site's own lines, team and offer, quoted - see site_story. The knowledge
            # sheet is a support sheet, and an introduction written from it said nothing a
            # reader would stop for.
            try:
                from app.services.content.site_story import story_block
                story = story_block(self)
                if story:
                    ctx_parts.append(story)
            except Exception as e:
                log.debug(f"site story unavailable: {e}")
            # An article reads only the parts of the playbook it uses - see ARTICLE_SECTIONS. With
            # the voice guide in this prompt, the playbook's draft voice document adds only what
            # the guide does not say.
            foundation = self._marketing_foundation_block(
                for_article=for_article, voice_in_prompt=brand_voice.in_prompt(extra_ctx))
            if foundation:
                ctx_parts.append(foundation)
            # WHO IS ON THE OTHER SIDE OF THE POST. The facts say what we sell and the
            # strategy where we stand; neither said who buys it, why they cannot do this
            # themselves, or what they fear - so copy explained the mechanism and pictures
            # drew metaphors. Derived once, then read by every writer and the designer.
            understanding = self._product_understanding_block()
            if understanding:
                ctx_parts.append(understanding)

            # Who it goes out AS, beside who the company IS. Without this the model has
            # the company name and nothing about the person, which is how a sendable
            # email ends up signed "[Your Name] - [Your Title]".
            sender = self._sender_identity()
            if sender:
                ctx_parts.append(sender)

            try:
                company = self._memory.search(self.company_id, query, limit=2)
                for r in (company or []):
                    c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                    if c and not brand_voice.is_voice_row(r):
                        ctx_parts.append(f"[company] {c}")
            except Exception:
                pass

        if recall_query and include_company_context:
            try:
                mem_rows = self._memory.search(self.company_id, recall_query, limit=3)
                dept = self._memory.get_department_memory(self.company_id, self._dept_id, 2)
                mine = self._memory.get_agent_memory(self.company_id, self._agent_id, 2)
                for bucket in (mem_rows, dept, mine):
                    for r in (bucket or []):
                        c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                        # The guide comes whole from _extra_llm_context; a recalled snippet of it was
                        # a second, cut-off copy in the same prompt.
                        if c and not brand_voice.is_voice_row(r) \
                                and c not in {p[10:] for p in ctx_parts if p.startswith("[company]")}:
                            ctx_parts.append(f"- {c}")
            except Exception:
                pass

        if extra_ctx:
            ctx_parts.insert(0, extra_ctx)

        context_block = ""
        if ctx_parts:
            context_block = ("CONTEXT:\n" + "\n".join(ctx_parts[:_MEM_CTX_CAP])
                             + "\n\n" + _CLAIM_RULE + "\n\n")

        trimmed_evidence = evidence[:max(_WEB_CAP, self._EVIDENCE_CHARS - 2000)] if evidence else ""
        enriched = context_block + trimmed_evidence if trimmed_evidence else context_block
        # The tool's own model call never saw a date: the agent's prompt carried the
        # calendar, but a cadence plan written in here put "Tue 28 Nov" on a Saturday and
        # that date went into a send approval. Every writer reads dates off this list.
        # Appended, not prepended: what leads the context (supplied evidence, the company)
        # is ordered on purpose, and a reference calendar must not displace it.
        enriched = f"{enriched}{self._dates_block()}"
        # Remember what we actually knew going in - the fabrication gate checks the
        # finished copy's hard numbers against exactly this and nothing else.
        self._last_sources = "\n".join(
            p for p in (enriched.strip(), instruction, self._task or "") if p
        )
        return enriched.strip()


    def _extra_llm_context(self, recall_query: str) -> str:
        """Subclass hook - e.g. Blake injects brand voice snippets."""
        return ""


    def _company_record(self) -> dict:
        """The company row: name, website, the founder's description and the facts read off its site."""
        try:
            return self._agents.get_company(self.company_id) or {}
        except Exception as e:
            log.debug(f"company record unavailable: {e}")
            return {}

    def _brand_voice_snippet(self) -> str:
        """The voice guide for the agents adapting copy (Elliot, Quinn, Jordan): the one guide,
        whole, read by its type - see app.services.company.brand_voice."""
        from app.services.company import brand_voice
        return brand_voice.for_prompt(self._memory, self.company_id)

    @staticmethod
    def _file_instruction(what: str) -> str:
        return f"Present the {what}. Name the exported CSV/xlsx file(s)."

    # ── Memory persistence ──────────────────────────────────────────────────────

    def _auto_save(self, summary: str) -> None:
        if not summary or len(summary) < 20:
            return
        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="agent_learning",
                title=f"{self.ROLE} learning",
                content=summary[:320],
                source=f"agent:{self.ROLE}",
                department_id=self._dept_id,
                agent_id=self._agent_id,
            )
            self._mem_cache.clear()
        except Exception as e:
            log.warning(f"auto_save failed: {e}")

    # ── File publishing ─────────────────────────────────────────────────────────

    def _keep(self, manifest: dict) -> dict:
        """Record a published manifest, superseding any earlier one with the same title.

        Every publish mints a fresh report_id but the filename is a slug of the title,
        so an agent that exports the same thing twice in a run (a retry, or once per
        platform) produced N identical-looking files the user then had to choose
        between. The later export is the corrected one, so it replaces the earlier
        rather than sitting beside it.
        """
        title = (manifest.get("title") or "").strip().lower()
        if title:
            for i, existing in enumerate(self._artifacts):
                if (existing.get("title") or "").strip().lower() == title:
                    self._artifacts[i] = manifest
                    return manifest
        self._artifacts.append(manifest)
        return manifest

    def _publish_table(self, title: str, headers: list[str], rows: list[list]) -> dict | None:
        if not rows:
            return None
        return self._keep(self._files.write_table(
            self.company_id,
            agent_role=self.node.get("role") or "",
            department_id=self._dept_id,
            title=title,
            headers=headers,
            rows=rows,
        ))

    # ── Asset guidance: a teammate's brief for the same asset ─────────────────────
    # Cross-agent handoff, GENERAL - not one field. When any agent works out a brief for a
    # specific asset (the SEO specialist's length + keywords + subtopics + gaps for a page,
    # a designer's colours for a campaign, a brand note), it is saved against that asset.
    # Whoever works on the asset next pulls the WHOLE brief and writes to all of it. So it
    # is never "share the word count", it is "share what you know about this page" - a new
    # dimension of guidance needs no new field, and length is only special because it also
    # needs hard enforcement, which the parse below is for.
    _GUIDANCE_TYPE = "asset_guidance"
    _TGT_WORDS_RE = re.compile(
        r"(\d[\d,]{1,6})\s*(?:[-–—]|to)\s*(\d[\d,]{1,6})\s*words?|(\d[\d,]{1,6})\s*words?",
        re.IGNORECASE)

    def _save_asset_guidance(self, asset: str, guidance: str) -> None:
        """Save this agent's brief for an asset (a page URL, a campaign, a doc), so the
        next agent to touch it writes to it. Plain text a human reads and a peer recalls."""
        if not asset or not (guidance or "").strip():
            return
        try:
            self._memory.save(
                company_id=self.company_id, memory_type=self._GUIDANCE_TYPE,
                title="Asset guidance",
                content=f"Guidance for {asset} (from {self.node.get('role')}): "
                        f"{guidance.strip()[:650]}",
                source=f"agent:{self.node.get('role')}", department_id=self._dept_id)
            log.info(f"asset guidance saved for {asset}")
        except Exception as e:
            log.debug(f"guidance save skipped: {e}")

    def _recall_asset_guidance(self, hint: str) -> dict | None:
        """Any brief a teammate left for an asset like this: the FULL text (injected into
        the work so every dimension of it lands), plus a parsed word target when present
        (length is enforced deterministically; the rest informs the craft)."""
        if not hint:
            return None
        try:
            rows = self._memory.search_by_type(
                self.company_id, hint, self._GUIDANCE_TYPE, limit=3)
        except Exception:
            return None
        if not rows:
            return None
        text = "\n".join((r.get("content") or "").strip()[:400]
                         for r in rows[:2] if r.get("content"))
        target = None
        m = self._TGT_WORDS_RE.search(text)
        if m:
            target = int((m.group(2) or m.group(3) or m.group(1)).replace(",", ""))
        return {"text": text, "word_target": target}

    def _guidance_block(self, hint: str) -> str:
        """The teammate brief for this asset, formatted to drop into a writing prompt so
        the LLM writes to ALL of it (keywords, subtopics, tone) - not only the length."""
        g = self._recall_asset_guidance(hint)
        if not g or not g.get("text"):
            return ""
        return ("\n\nA TEAMMATE ALREADY BRIEFED THIS ASSET - follow their guidance, it is why "
                "this piece will be right rather than generic:\n" + g["text"])

    def _target_words(self, arg_value=None) -> int | None:
        """The length to enforce: when the founder's request or the delegated task asks
        for one, the tool arg if the model passed it, else that asked-for number. When
        nobody gave a number, defer to any target a teammate already set for this asset
        - that is how the SEO brief's length reaches the writer (the rest of the brief
        flows through _guidance_block)."""
        # A length someone ASKED for. A number the writer picked for itself is not
        # one: a client brief with no length came through with word_count 1200 from
        # the model, and reaching it filled a good 900-word draft with padding - the
        # same "Do X; X does Y" line closing every section, a list split from its
        # lead-in, and a wrong fact (utility flag colours) stated as advice. The
        # writer's own number still sizes the draft; only an asked-for one is enforced.
        job = getattr(self, "_job", None)
        asked = words_from_task(getattr(job, "request", "") or "") or words_from_task(self._task)
        if asked:
            return parse_target_words(arg_value) or asked
        g = self._recall_asset_guidance(self._task or "")
        if g and g.get("word_target"):
            log.info(f"Agent[{self.node.get('role')}] using teammate word target "
                     f"{g['word_target']} - no length given by the user")
            return g["word_target"]
        return None


    # ── Helpers ─────────────────────────────────────────────────────────────────

    def _search_found(self, query: str, *, max_results: int, factual: bool = False) -> dict:
        """What the search service returned for `query`; {} on failure. `factual` sends the
        query as written, without our industry or trusted sources around it."""
        # A client's article is researched in the client's market. The contextual mode
        # appends OUR industry to the query and keeps only OUR trusted sources, which bent
        # a dental client's "family dentist in Simi Valley" search toward our own business.
        exact = {"factual": True} if factual or self._task_targets_foreign_site() else {}
        try:
            return self._search.search(self.company_id, query, max_results=max_results,
                                       **exact) or {}
        except Exception as e:
            log.warning(f"search_web failed: {e}")
            return {}

    @staticmethod
    def _found_rows(found: dict, max_results: int) -> list[dict] | str:
        """The results as {title, url, content} rows, or the service's text when it gave no rows.
        The contextual search returns its results as text and the same results as rows under
        "items"; read as text only, no article could cite a source or study what ranks."""
        rows = found.get("items")
        if not isinstance(rows, list):
            rows = found.get("results") or []
            if isinstance(rows, str):
                return rows
        return [r for r in rows[:max_results] if isinstance(r, dict)]

    @classmethod
    def _found_text(cls, found: dict, max_results: int) -> str:
        """The results as evidence text: the service's own text when it wrote one."""
        text = found.get("results")
        return cls._format_results(text if isinstance(text, str) else cls._found_rows(found, max_results))

    def _search_results(self, query: str, *, max_results: int = 3,
                        factual: bool = False) -> list[dict] | str:
        """Search results as {title, url, content} rows, or the provider's text when it only
        gives text. [] on failure."""
        return self._found_rows(self._search_found(query, max_results=max_results, factual=factual),
                                max_results)

    def _search_web(self, query: str, *, max_results: int = 3) -> str:
        return self._found_text(self._search_found(query, max_results=max_results), max_results)

    @staticmethod
    def _format_results(results: list[dict] | str) -> str:
        """Search results as evidence text: each source's title, address and what it says."""
        if isinstance(results, str):
            return results[:_WEB_CAP]
        lines = []
        for r in results:
            title = r.get("title") or ""
            # Enough of each source to write from - a headline alone is not evidence.
            snippet = (r.get("content") or r.get("snippet") or "")[:_SNIPPET_CAP]
            url = r.get("url") or r.get("link") or ""
            if title or snippet:
                lines.append(f"- {title}{f' ({url})' if url else ''}: {snippet}")
        return "\n".join(lines)[:_WEB_CAP]

    @staticmethod
    def _opt(label: str, value: str | None) -> str:
        v = (value or "").strip()
        return f", {label}: {v}" if v else ""

    @staticmethod
    def _opt_list(label: str, items: list | None) -> str:
        vals = [str(x).strip() for x in (items or []) if str(x).strip()]
        return f", {label}: {', '.join(vals)}" if vals else ""

    def _sample(self, items: list, k: int = _RESULT_SAMPLE) -> list:
        return items[:k] if items else []

    def _push_to_product_calendar(
        self,
        slots: list[dict],
        *,
        default_status: str = "draft",
    ) -> list[dict]:
        """Write slots to marketing_calendar_items for the Planner UI."""
        if not slots:
            return []
        try:
            from app.services.scheduling.calendar_service import CalendarService
            return CalendarService().ingest_agent_slots(
                self.company_id,
                self._dept_id,
                slots,
                author_name=self.node.get("name") or "Agent",
                author_role=self.node.get("role") or self.ROLE,
                default_status=default_status,
            )
        except Exception as e:
            log.warning(f"push_to_product_calendar failed: {e}")
            return []

    def _err(self, tool_name: str, msg: str) -> tuple[dict, dict]:
        return {"error": msg}, {"type": "error", "tool": tool_name, "agent": self.ROLE}

    def _empty_llm(self, tool_name: str) -> tuple[dict, dict]:
        return (
            {"error": "LLM returned empty - retry or provide more context."},
            {"type": "error", "tool": tool_name, "agent": self.ROLE},
        )

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        # Show the FULL produced content in chat. Without this the tool returns only
        # metadata and the agent falls back to a "saved to memory" summary - the user
        # never sees the actual blog/copy. Meaning unchanged; just surfacing it.
        if self._primary_deliverable and len(self._primary_deliverable) > 200:
            deliverable = self._primary_deliverable.strip()
            if deliverable not in (base.get("output") or ""):
                base["output"] = deliverable
        if self._artifacts:
            base["artifacts"] = self._artifacts
            out = base.get("output") or ""
            # The deterministic report hand-back (base.py _deterministic_report_handback)
            # already lists every artifact by its TITLE - checking membership by raw
            # filename here missed that and re-added a "**Files:** foo.html" line, exactly
            # the raw-filename clutter the presentation rule forbids (files already show
            # as chips). Check by title instead so the safety net only fires when an
            # artifact genuinely went unmentioned.
            titles = [a.get("title") for a in self._artifacts if a.get("title")]
            if titles and not any(t in out for t in titles):
                names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
                if names:
                    base["output"] = out.rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
