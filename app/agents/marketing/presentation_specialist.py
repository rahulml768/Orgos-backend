"""Morgan - Presentation Specialist.

Creates visual decks with a local PDF export, and Google Slides when connected.
Saves presentation ID + share link after each external deck is created or updated.
"""

from __future__ import annotations

import re

from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)

_SLIDE_PLATFORM_RE = re.compile(r"slide[_-]?\d", re.I)
_DECK_FACT_RULES = (
    "FACTUAL RULES FOR SLIDE COPY: The assigned task's explicit factual constraints and "
    "the supplied source evidence take precedence over brand positioning, memory, and "
    "earlier generated outlines. An earlier draft is not a source. Describe our company "
    "from its stored profile and supplied facts; never apply our category or brand "
    "instructions to a competitor. Competitor statements must be supported by the "
    "provided source evidence and retain their source URLs. Do not infer that a "
    "competitor lacks departments, execution, channels, or features merely because a "
    "summary emphasizes something else. Prices, plan names, integration counts, sign-ups, "
    "customers, outcomes, and launch dates require an explicit verified source; omit "
    "unsupported specifics or label them unverified. Do not invent pricing tiers or "
    "metrics. Label suggested content themes, rollout schedules, targets and tactics "
    "as Proposed unless the supplied evidence says they are approved or implemented. "
    "A proposed future action must never read as current product behavior."
)


class PresentationSpecialist(ContentBaseAgent):

    ROLE = "presentation_specialist"
    _EVIDENCE_CHARS = 22000

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._external_presentations: list[dict] = []
        self._generated_assets: list[dict] = []
        self._deck_title = "Presentation"
        self._slide_provider_unavailable = False
        self._presentation_context = ""

    def run(self, task: str, context: str = "") -> dict:
        self._external_presentations = []
        self._generated_assets = []
        self._slide_provider_unavailable = False
        self._presentation_context = context or ""
        self._deck_title = "Marketing Plan" if "marketing plan" in task.lower() else "Presentation"
        result = super().run(task, context)
        self._ensure_slide_visuals(task, result.get("output") or "")
        self._export_local_pdf(task, result)
        if self._generated_assets:
            result["assets"] = list(self._generated_assets)
        if self._external_presentations:
            result["presentations"] = list(self._external_presentations)
            lines = []
            for p in self._external_presentations:
                verb = "Updated" if p.get("edited") else "Created"
                link = p.get("link") or ""
                lines.append(f"- {verb} **{p.get('title', 'Presentation')}**")
                if p.get("resource_id"):
                    lines.append(f"  - ID: `{p['resource_id']}`")
                if link:
                    lines.append(f"  - [Open in Google Slides]({link})")
            if lines:
                result["output"] = (result.get("output") or "").rstrip() + (
                    "\n\n**Presentation:**\n" + "\n".join(lines)
                )
        slide_n = sum(
            1 for a in self._generated_assets
            if _SLIDE_PLATFORM_RE.search(a.get("platform") or "")
        )
        if slide_n and "slide preview" not in (result.get("output") or "").lower():
            result["output"] = (result.get("output") or "").rstrip() + (
                f"\n\n**Slide deck:** {slide_n} visual slides are ready - "
                "scroll down to browse the deck preview."
            )
        return result

    @staticmethod
    def _requested_slide_count(task: str) -> int | None:
        match = re.search(r"\b(\d+)\s*(?:[-–—]\s*)?slides?\b", task, re.I)
        return int(match.group(1)) if match else None

    def _export_local_pdf(self, task: str, result: dict) -> None:
        """Attach the actual local file after visual generation has finished."""
        from app.services.content.presentation_pdf import export_presentation_pdf

        requested = re.search(
            r"(?:^|[\s`'\"(])([A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.pdf)(?=$|[\s`'\"),.;])",
            task, re.I,
        )
        filename = requested.group(1) if requested else "presentation.pdf"
        assets = [a for a in self._generated_assets
                  if re.fullmatch(r"slide[_-]?\d+", str(a.get("platform") or ""), re.I)]
        try:
            manifest = export_presentation_pdf(
                self.company_id, assets, title=self._deck_title, filename=filename,
                department_id=self._dept_id, expected_slides=self._requested_slide_count(task),
            )
        except Exception as exc:
            log.warning("PresentationSpecialist local PDF export failed: %s", exc)
            result["pdf_export"] = {"success": False, "error": str(exc)}
            result["output"] = (result.get("output") or "").rstrip() + (
                f"\n\nLocal PDF export is unavailable: {exc}."
            )
            return
        self._keep(manifest)
        # super().run already produced its result before this post-run export.
        # Refresh artifacts so normal delegation harvesting and Documents see it.
        result["artifacts"] = list(self._artifacts)
        file = manifest["files"][0]
        url = f"/api/v1/deliverables/{manifest['report_id']}/{file['name']}"
        result.setdefault("files", []).extend({
            **exported, "report_id": manifest["report_id"], "title": manifest["title"],
            "report_type": "presentation",
            "url": f"/api/v1/deliverables/{manifest['report_id']}/{exported['name']}",
        } for exported in manifest["files"])
        result["pdf_export"] = {"success": True, "slide_count": manifest["slide_count"],
                                "filename": file["name"], "url": url,
                                "source": manifest["source"]}
        local_slides = sum(a.get("source") == "local_composer" for a in assets)
        result["pdf_export"]["locally_composed_slides"] = local_slides
        result["output"] = (result.get("output") or "").rstrip() + (
            f"\n\n[Open {file['name']}]({url}) — local PDF with "
            f"{manifest['slide_count']} generated slides."
        )
        if local_slides:
            result["output"] += (
                f" {local_slides} slides use locally composed typography and the actual "
                "slide copy because image generation was unavailable."
            )

    def _slide_asset_count(self) -> int:
        return sum(
            1 for a in (getattr(self, "_generated_assets", None) or [])
            if _SLIDE_PLATFORM_RE.search(a.get("platform") or "")
        )

    @staticmethod
    def _slide_body(slide: dict) -> str:
        body = slide.get("body")
        if isinstance(body, str) and body.strip():
            return body.strip()
        bullets = slide.get("bullets") or []
        if isinstance(bullets, list):
            return "\n".join(f"• {b.strip()}" for b in bullets
                             if isinstance(b, str) and b.strip())
        return ""

    def _generate_image(self, args: dict) -> tuple[dict, dict]:
        """One failed provider attempt per deck, including tool calls before export."""
        if getattr(self, "_slide_provider_unavailable", False):
            return ({"error": "Image generation is unavailable for this deck.",
                     "instruction": "Do not retry image generation. Return the actual slide "
                                    "headlines and body copy; the local composer will render "
                                    "the completed plan after this run."},
                    {"type": "error", "tool": "generate_image", "agent": self.ROLE})
        result, action = super()._generate_image(args)
        if not result.get("success") and args.get("concept"):
            self._slide_provider_unavailable = True
            result["instruction"] = (
                "Do not retry image generation for this deck. Return all actual slide "
                "headlines and body copy; a local typography composer will render the "
                "completed plan after this run. This is not AI-generated art."
            )
        return result, action

    def _ensure_slide_visuals(self, task: str, output: str) -> None:
        """Guarantee real slide images - Morgan must not return text-only decks."""
        low = task.lower()
        if "zoom is now connected" in low or "do not rebuild slide" in low:
            return
        requested_count = self._requested_slide_count(task)
        if self._slide_asset_count() >= (requested_count or 3):
            return

        count_brief = (f"Include exactly {requested_count} slides" if requested_count
                       else "Include 6-10 slides")
        # Pass the supplied evidence before the neutral profile. Planning bypasses
        # inherited writer branding and critique, which are style guidance rather
        # than proof of product capabilities or competitors' limitations.
        planning_evidence = "\n\n".join(p for p in (
            getattr(self, "_presentation_context", ""),
            self._extra_llm_context(f"presentation deck slides {task[:50]}"),
        ) if p)

        plan = self._llm_json_ctx(
            _DECK_FACT_RULES + "\n\nPlan a professional slide deck for the task below.\n"
            f"TASK:\n{task}\n\nEARLIER GENERATED OUTLINE (unverified layout suggestion, "
            f"not factual evidence):\n{output[:2500]}\n\n"
            "Ground every slide in OUR COMPANY from the context above - our real product, "
            "who we serve, what we actually do. Headlines and visual_prompts must be "
            "specific to us; do NOT fall back on generic startup lines like 'Transforming "
            "workflows with innovation' or stock 'Our Solution' phrasing.\n"
            'Return JSON: {"title": str, "slides": [{"num": int, "headline": str, '
            '"bullets": [str], "visual_prompt": str}]}. ' + count_brief + ' with distinct visual_prompt '
            "descriptions (16:9 presentation art, navy #1A1F36 + coral #E8915A accents). "
            "Every slide needs 2–4 concise factual bullets, 35–65 words total. Write the "
            "actual slide body copy, including evidence from the brief, not art directions. "
            "Cover all requested positioning, competitor insights and content themes.",
            # Slide copy, not a picture description, is what an offline composer
            # places on the slide if the image provider cannot produce anything.
            evidence=planning_evidence, include_company_context=False, critique_copy=False,
            recall_query=f"presentation deck slides {task[:50]}",
            max_tokens=3500,
        )
        self._deck_title = str(plan.get("title") or self._deck_title).strip()
        slides = plan.get("slides") or []
        if slides and ((requested_count and len(slides) != requested_count)
                       or any(not self._slide_body(s) for s in slides)):
            required = min(requested_count or len(slides), 12)
            corrected = self._llm_json_ctx(
                _DECK_FACT_RULES + "\n\n" +
                f"The deck requires exactly {required} slides, numbered consecutively "
                f"1 to {required}, with finished body copy on EVERY slide. The plan "
                "has a wrong count or missing body copy. Complete the "
                "plan using the company's real facts and the existing outline. Do not repeat "
                "slides or invent facts. Return the full corrected JSON with title and slides "
                "(num, headline, bullets, visual_prompt), not only additional slides. "
                "bullets must contain 2–4 concise factual points per slide, 35–65 words "
                "total. These are the actual text to print on the slides, not image-art "
                "instructions. Cover the positioning, competitor insights and upcoming "
                "content themes requested by the task.\n"
                f"TASK:\n{task}\n\nEARLIER GENERATED OUTLINE (not factual evidence):\n"
                f"{output[:2500]}\n\nCURRENT GENERATED PLAN (not factual evidence):\n{plan}",
                evidence=planning_evidence, include_company_context=False, critique_copy=False,
                recall_query=f"presentation deck slides {task[:50]}", max_tokens=3200,
            )
            if (isinstance(corrected.get("slides"), list)
                    and len(corrected["slides"]) == required
                    and all(self._slide_body(s) for s in corrected["slides"])):
                slides = corrected["slides"]
                self._deck_title = str(corrected.get("title") or self._deck_title).strip()
        if not slides:
            log.warning("PresentationSpecialist returned no grounded slide plan")
            return

        from app.services.content.asset_generation_service import AssetGenerationService
        svc = AssetGenerationService()
        limit = min(requested_count or 10, 12)
        local_only = getattr(self, "_slide_provider_unavailable", False)
        for num, slide in enumerate(slides[:limit], start=1):
            if self._slide_asset_count() >= limit:
                break
            platform = f"slide_{num:02d}"
            if any(a.get("platform") == platform for a in self._generated_assets):
                continue
            headline = (slide.get("headline") or f"Slide {num}").strip()
            body = self._slide_body(slide)
            if not body:
                log.warning("PresentationSpecialist slide %s has no finished body copy", num)
                continue
            visual = (slide.get("visual_prompt") or headline).strip()
            prompt = (
                f"Presentation slide visual for '{headline}'. {visual}. "
                "16:9 deck art, navy #1A1F36 background, coral #E8915A accents, "
                f"clean minimal typography, no stock handshakes. Exact slide copy:\n{body}"
            )
            gen = {}
            source = "image_provider"
            try:
                if not local_only:
                    try:
                        gen = svc.generate_image(
                            self.company_id, prompt=prompt, platform=platform,
                            style="clean corporate presentation", dimensions="1920x1080",
                            agent_role=self.ROLE, department_id=self._dept_id,
                            tags=["slide", platform, "presentation"], context=headline[:120],
                        )
                    except Exception as exc:
                        log.warning("PresentationSpecialist image provider failed: %s", exc)
                if not gen.get("success") or not gen.get("asset_id"):
                    local_only = True
                    self._slide_provider_unavailable = True
                    source = "local_composer"
                    gen = svc.compose_branded_image(
                        self.company_id, size=(1920, 1080),
                        palette=["#1A1F36", "#E8915A"], ground="solid",
                        ground_hex="#1A1F36", accent_hex="#E8915A", ink_hex="#ffffff",
                        layout="announcement", kicker=f"Slide {num} / {limit}",
                        headline=headline, subline=body,
                        agent_role=self.ROLE, department_id=self._dept_id,
                    )
                if gen.get("success") and gen.get("asset_id"):
                    self._generated_assets.append({
                        "asset_id": gen["asset_id"],
                        "platform": platform,
                        "prompt": f"{headline}\n{body}",
                        "source": source,
                        "provider": "local_composer" if source == "local_composer" else gen.get("provider"),
                        "url": f"/api/v1/assets/{gen['asset_id']}/file",
                    })
            except Exception as e:
                log.warning(f"PresentationSpecialist slide gen failed ({platform}): {e}")

        if not self._external_presentations and self.provider_connected("google_slides"):
            title = (plan.get("title") or task[:120]).strip()
            slide_lines = [
                f"{s.get('num', i+1)}. {s.get('headline', '')}\n{self._slide_body(s)}"
                for i, s in enumerate(slides[:12])
            ]
            goal = (
                f"Create a Google Slides deck titled '{title}'. "
                f"Slides:\n" + "\n".join(slide_lines)
            )
            try:
                self._use_external_tool({"provider": "google_slides", "goal": goal})
            except Exception as e:
                log.warning(f"PresentationSpecialist google_slides auto-run failed: {e}")

    def _has_capability(self, cap: str) -> bool:
        if cap in ("integrations", "image_generation"):
            return True
        return super()._has_capability(cap)

    def _extra_llm_context(self, recall_query: str) -> str:
        # This is factual deck input, not a writer instruction such as "we ARE
        # this category" that can contaminate a competitor comparison.
        from app.agents.marketing.research_identity import own_company_context, profile_text

        try:
            company = self._agents.get_company(self.company_id) or {}
            identity = own_company_context(company, [str(company.get("name") or "")])
            if identity:
                return ("STORED WORKSPACE PROFILE (our company only; not competitor evidence):\n"
                        + profile_text(identity))
        except Exception as exc:
            log.debug("presentation workspace facts unavailable: %s", exc)
        return ""

    def _specialty_brief(self) -> str:
        return (
            "You are the Presentation Specialist - build REAL visual slide decks, not text outlines.\n"
            + _DECK_FACT_RULES + "\n"
            "DO NOT: write long blog copy (Blake), run ads (Kai/Logan), or only describe slides in text.\n"
            "DO: visual decks with a real local PDF, plus Google Slides when connected. "
            "Honor the requested slide count exactly. The local PDF exporter runs after "
            "all slide images are generated; never call it a Google Slides export.\n"
            "UPDATE vs NEW:\n"
            "- User says update/change/edit/fix/rename/title/subtitle → EDIT the last deck "
            "(use_external_tool updates it; system remembers presentation ID).\n"
            "- User says new deck / from scratch / another presentation → CREATE new.\n"
            "- When unsure and a deck exists in this thread, default to UPDATE.\n"
            "WORKFLOW:\n"
            "1. recall/search memory for brand, audience, and any prior deck context.\n"
            "2. generate_image for EACH key slide visual (platform='slide_01', 'slide_02', … up to ~12). "
            "Concept = that slide's headline visual. Brand: navy #1A1F36, coral #E8915A, clean minimal "
            "iconography - no stock handshakes, no generic corporate fluff.\n"
            "3. use_external_tool(provider='google_slides', goal='Create/update deck: list slide titles "
            "and bullet copy matching slide_01..N visuals') - REQUIRED if connected.\n"
            "4. If Google Slides isn't connected, deliver all slide images for the local PDF. "
            "Only when the task explicitly requires Google Slides, call use_external_tool "
            "to show the Connect card and report that external dependency.\n"
            "5. After success, give the Open link and presentation ID from the tool result.\n"
            "6. For follow-up edits, use_external_tool again - edits the existing deck, not a duplicate.\n"
            "RULES: No numbered intake questionnaire. At most ONE question if critical detail is missing. "
            "Never claim the deck exists without calling use_external_tool when connected."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nDelegated presentation task - generate slide images (slide_01, slide_02, …) "
            "for EVERY requested slide; a local PDF is exported afterwards. "
            "Call use_external_tool(google_slides, ...) when connected or explicitly required. "
            "Text-only slide outlines are NOT acceptable."
        )

    def _force_tool_on_delegate(self) -> bool:
        return True

    def record_external_presentation(
        self,
        *,
        link: str,
        resource_id: str | None = None,
        title: str | None = None,
        provider: str = "google_slides",
        edited: bool = False,
    ) -> None:
        name = (title or "Presentation").strip() or "Presentation"
        self._external_presentations.append({
            "link": link,
            "resource_id": resource_id,
            "title": name,
            "provider": provider,
            "edited": edited,
        })

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._external_presentations:
            base["presentations"] = list(self._external_presentations)
            lines = []
            for p in self._external_presentations:
                verb = "Updated" if p.get("edited") else "Created"
                rid = p.get("resource_id") or ""
                link = p.get("link") or ""
                lines.append(f"- {verb} **{p.get('title', 'Presentation')}**")
                if rid:
                    lines.append(f"  - ID: `{rid}`")
                if link:
                    lines.append(f"  - [Open in Google Slides]({link})")
            if lines:
                base["output"] = (base.get("output") or output).rstrip() + (
                    "\n\n**Presentation:**\n" + "\n".join(lines)
                )
        return base
