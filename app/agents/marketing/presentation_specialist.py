"""Morgan - Presentation Specialist.

Creates and edits Google Slides decks via connected integrations. Saves presentation
ID + share link to the company Documents registry after each deck is created or updated.
"""

from __future__ import annotations

import re

from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)

_SLIDE_PLATFORM_RE = re.compile(r"slide[_-]?\d", re.I)


class PresentationSpecialist(ContentBaseAgent):

    ROLE = "presentation_specialist"

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._external_presentations: list[dict] = []
        self._generated_assets: list[dict] = []

    def run(self, task: str, context: str = "") -> dict:
        self._external_presentations = []
        self._generated_assets = []
        result = super().run(task, context)
        self._ensure_slide_visuals(task, result.get("output") or "")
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

    def _slide_asset_count(self) -> int:
        return sum(
            1 for a in (getattr(self, "_generated_assets", None) or [])
            if _SLIDE_PLATFORM_RE.search(a.get("platform") or "")
        )

    def _ensure_slide_visuals(self, task: str, output: str) -> None:
        """Guarantee real slide images - Morgan must not return text-only decks."""
        low = task.lower()
        if "zoom is now connected" in low or "do not rebuild slide" in low:
            return
        if self._slide_asset_count() >= 3:
            return

        plan = self._llm_json_ctx(
            "Plan a professional slide deck for the task below.\n"
            f"TASK:\n{task}\n\nOUTLINE SO FAR:\n{output[:2500]}\n\n"
            "Ground every slide in OUR COMPANY from the context above - our real product, "
            "who we serve, what we actually do. Headlines and visual_prompts must be "
            "specific to us; do NOT fall back on generic startup lines like 'Transforming "
            "workflows with innovation' or stock 'Our Solution' phrasing.\n"
            'Return JSON: {"title": str, "slides": [{"num": int, "headline": str, '
            '"visual_prompt": str}]}. Include 6-10 slides with distinct visual_prompt '
            "descriptions (16:9 presentation art, navy #1A1F36 + coral #E8915A accents).",
            recall_query=f"presentation deck slides {task[:50]}",
            max_tokens=2200,
        )
        slides = plan.get("slides") or []
        if not slides:
            slides = [
                {"num": i, "headline": f"Slide {i}", "visual_prompt": task[:180]}
                for i in range(1, 7)
            ]

        from app.services.content.asset_generation_service import AssetGenerationService
        svc = AssetGenerationService()
        for slide in slides[:10]:
            if self._slide_asset_count() >= 10:
                break
            num = int(slide.get("num") or (self._slide_asset_count() + 1))
            platform = f"slide_{num:02d}"
            if any(a.get("platform") == platform for a in self._generated_assets):
                continue
            headline = (slide.get("headline") or f"Slide {num}").strip()
            visual = (slide.get("visual_prompt") or headline).strip()
            prompt = (
                f"Presentation slide visual for '{headline}'. {visual}. "
                "16:9 deck art, navy #1A1F36 background, coral #E8915A accents, "
                "clean minimal typography, no stock handshakes."
            )
            try:
                gen = svc.generate_image(
                    self.company_id,
                    prompt=prompt,
                    platform=platform,
                    style="clean corporate presentation",
                    dimensions="1920x1080",
                    agent_role=self.ROLE,
                    department_id=self._dept_id,
                    tags=["slide", platform, "presentation"],
                    context=headline[:120],
                )
                if gen.get("success") and gen.get("asset_id"):
                    self._generated_assets.append({
                        "asset_id": gen["asset_id"],
                        "platform": platform,
                        "prompt": headline[:120],
                        "url": f"/api/v1/assets/{gen['asset_id']}/file",
                    })
            except Exception as e:
                log.warning(f"PresentationSpecialist slide gen failed ({platform}): {e}")

        if not self._external_presentations and self.provider_connected("google_slides"):
            title = (plan.get("title") or task[:120]).strip()
            slide_lines = [
                f"{s.get('num', i+1)}. {s.get('headline', '')}"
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
        # Decks are customer-facing, so slides lead with the company strategy - the
        # category and worldview the deck must land, not a generic pitch template.
        return self._brand_profile_block().strip()

    def _specialty_brief(self) -> str:
        return (
            "You are the Presentation Specialist - build REAL visual slide decks, not text outlines.\n"
            "DO NOT: write long blog copy (Blake), run ads (Kai/Logan), or only describe slides in text.\n"
            "DO: PowerPoint-style decks with visuals + Google Slides when connected.\n"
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
            "4. If Google Slides isn't connected, call use_external_tool anyway - the Connect card appears. "
            "Still deliver all generate_image slide visuals so the user gets a full visual deck preview.\n"
            "5. After success, give the Open link and presentation ID from the tool result.\n"
            "6. For follow-up edits, use_external_tool again - edits the existing deck, not a duplicate.\n"
            "RULES: No numbered intake questionnaire. At most ONE question if critical detail is missing. "
            "Never claim the deck exists without calling use_external_tool when connected."
        )

    def _delegated_task_suffix(self) -> str:
        return (
            "\n\nDelegated presentation task - generate slide images (slide_01, slide_02, …) "
            "AND call use_external_tool(google_slides, ...) when possible. "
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
