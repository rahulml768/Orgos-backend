"""Jordan - Creative Designer.

Produces visual assets: social media graphics, blog header images, ad creatives,
video thumbnails, carousel slides, infographics, and short-form video briefs.
Uses Gemini Imagen for AI image generation.
All generated assets are stored and tracked for reuse across the team.
"""

from __future__ import annotations

import base64
from pathlib import Path

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.brief_checks import vague_visual_request
from app.agents.marketing.content_base import ContentBaseAgent
from app.services.content.asset_generation_service import AssetGenerationService
from app.core.logger import get_logger

log = get_logger(__name__)

_IMAGE_STYLES = (
    "minimal", "bold", "corporate", "playful", "dark", "gradient",
    "photo-realistic", "illustrated", "flat-vector", "3d-render",
)

_PLATFORM_DIMS = {
    "linkedin": ("1200x628", "1.91:1"),
    "instagram": ("1080x1080", "1:1"),
    "instagram_story": ("1080x1920", "9:16"),
    "facebook": ("1200x630", "1.91:1"),
    "twitter": ("1600x900", "16:9"),
    "story": ("1080x1920", "9:16"),
    "youtube_thumbnail": ("1280x720", "16:9"),
    "blog_header": ("1200x630", "1.91:1"),
    "general": ("1080x1080", "1:1"),
}


class CreativeDesigner(ContentBaseAgent):

    ROLE = "creative_designer"

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._assets = AssetGenerationService()
        self._generated_assets: list[dict] = []

    def run(self, task: str, context: str = "") -> dict:
        self._generated_assets = []
        if vague_visual_request(task):
            q = (
                "What should the image show, and where will you use it "
                "(e.g. LinkedIn post, blog header, ad creative)? One line is enough."
            )
            return self._result(q, [{"type": "needs_clarification", "agent": self.ROLE}], [])
        return super().run(task, context)

    def _delegated_task_suffix(self) -> str:
        # A delegated subtask has already cleared the vague-brief check in run(), so
        # there is nothing left to clarify - and the director is waiting, not the user.
        # Offering a "just ask a question" escape here made this agent hand back a
        # request for a reference file instead of the image it was asked to produce.
        return (
            "\n\nThis is a delegated visual-design subtask. Call your generation tools "
            "(generate_social_graphic, design_carousel, generate_blog_header, etc.) NOW to "
            "produce REAL image files.\n"
            "Do NOT ask questions - the director is waiting on the asset, not on a reply. "
            "A missing reference asset (a logo, an avatar, an existing photo) is NEVER a "
            "blocker: design an original that fits the brief and brand, and note in one line "
            "what you assumed. Handing back a spec, a checklist, or a request for files "
            "instead of a generated image is a failed subtask."
        )

    def _force_tool_on_delegate(self) -> bool:
        return not vague_visual_request(getattr(self, "_task", "") or "")

    def _record_asset(self, *, asset_id: str, platform: str, prompt: str) -> None:
        self._generated_assets.append({
            "asset_id": asset_id,
            "platform": platform,
            "prompt": prompt[:120],
            "url": f"/api/v1/assets/{asset_id}/file",
        })

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._generated_assets:
            base["assets"] = list(self._generated_assets)
            lines = [
                f"- **{a['platform']}** image generated (saved, reusable)"
                for a in self._generated_assets
            ]
            if lines and not any("image generated" in output for _ in [1]):
                base["output"] = (base.get("output") or output).rstrip() + (
                    "\n\n**Generated images:**\n" + "\n".join(lines)
                )
        return base

    def _specialty_brief(self) -> str:
        return (
            "You are the Creative Designer - PRODUCE real visual assets, not just descriptions.\n"
            "DO NOT: write blog copy (Blake), run ads (Kai/Logan), manage social posting (Quinn), "
            "or set brand guidelines (Skylar).\n"
            "DO: social media graphics, blog header images, ad creatives, video thumbnails, "
            "carousel designs, infographics, short-form video briefs/storyboards, "
            "presentation visuals, and brand asset variations.\n"
            "CRITICAL: You generate ACTUAL images using AI tools - NEVER write text descriptions "
            "of images as a substitute. If asked for graphics, you MUST call generate_social_graphic "
            "(or design_carousel / generate_blog_header). Text-only image specs are NOT acceptable.\n"
            "DESIGN PRINCIPLES:\n"
            "- Every visual must serve the message - no decoration for decoration's sake.\n"
            "- Match the brand palette and voice. Pull from brand memory when available.\n"
            "- PRODUCT FIDELITY (non-negotiable): the image must depict THIS company's "
            "actual product/category from the company profile on file - whatever that "
            "is (AI ops, fintech/payments, auto, …). Never invent a nearby category "
            "just because stock creatives like it. Wrong product for THIS profile = fail.\n"
            "- Text on image: only use text_overlay when the brief gives exact words. "
            "Do NOT invent slogans. Prefer visuals without slogan text when unsure.\n"
            "- Social graphics: platform-optimized dimensions automatically applied.\n"
            "- Be specific about what you want in the image: subject, composition, colors, mood.\n"
            "- Video briefs: include shot list, timing, text overlays, transitions, and music mood.\n"
            "- Carousels: tell a story slide-by-slide, hook on slide 1, CTA on last slide.\n"
            "- Check for existing assets before generating new ones (reuse when possible).\n"
            f"AVAILABLE STYLES: {', '.join(_IMAGE_STYLES)}."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        if self.provider_connected("canva"):
            parts.append("Canva connected")
        parts.append("AI image generation active (Gemini Imagen)")
        try:
            recent = self._assets.get_recent_assets(self.company_id, limit=3)
            if recent:
                parts.append(f"{len(recent)} recent assets on file")
        except Exception:
            pass
        try:
            rows = self._cached_mem("brand_visual", lambda: self._memory.search(
                self.company_id, "brand colors logo visual identity", limit=1))
            if rows:
                parts.append("brand visuals in memory")
        except Exception:
            pass
        return ", ".join(parts)

    def _extra_llm_context(self, recall_query: str) -> str:
        # Creative concepts, headlines and text overlays are shaped by the positioning, so
        # the company strategy leads, then the visual identity and recent assets to reuse.
        parts: list[str] = []
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())
        try:
            rows = self._memory.search(
                self.company_id, "brand colors logo visual identity palette", limit=2)
            lines = [(r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                parts.append("BRAND VISUALS (honour):\n"
                             + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass

        try:
            recent = self._assets.get_recent_assets(self.company_id, limit=3)
            if recent:
                asset_lines = [
                    f"- [{a.get('platform')}] {a.get('prompt', '')[:80]} (id: {a.get('id', '')[:8]})"
                    for a in recent
                ]
                parts.append("RECENT ASSETS (reuse if relevant):\n" + "\n".join(asset_lines))
        except Exception:
            pass

        voice = self._brand_voice_snippet()
        if voice:
            parts.append(voice)
        return "\n\n".join(parts)

    def _capability_families(self) -> dict:
        """Group the 10 design tools by the JOB - make new creative, manage the asset
        library and brand rules, or report - open the family the task needs and keep the
        rest one open_toolkit call away. find_existing_assets is cross-listed into GENERATE
        because the right first move before making anything new is to check for reuse."""
        return {
            "GENERATE": (
                "producing actual creative files - a social graphic, a blog header, a "
                "carousel, a video brief, ad creative, or a full coordinated campaign "
                "set - after checking whether an existing asset can be reused",
                ("generate_social_graphic", "generate_blog_header", "design_carousel",
                 "create_video_brief", "generate_ad_creative", "campaign_creative_set",
                 "find_existing_assets"),
            ),
            "LIBRARY": (
                "the asset library and brand rules that keep creative on-brand and reused "
                "- find existing assets, set the visual identity, and QA a generated file "
                "before it ships",
                ("find_existing_assets", "set_brand_identity", "design_qa"),
            ),
            "REPORT": (
                "reporting on real design output over a period - what was generated, by "
                "type and platform, and what is pending",
                ("design_report",),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "generate_social_graphic",
                "Generate an ACTUAL social media image. Creates a real image file "
                "stored for reuse. Specify platform for correct dimensions.",
                {
                    "platform": {"type": "string", "description": "linkedin, instagram, facebook, twitter, story"},
                    "concept": {"type": "string", "description": "What the image should show/communicate"},
                    "style": {"type": "string", "description": f"One of: {', '.join(_IMAGE_STYLES)}"},
                    "text_overlay": {"type": "string", "description": "Text to include in the design (optional)"},
                    "brand_colors": {"type": "string", "description": "Hex codes or color names (optional)"},
                },
                ["platform", "concept"],
            ),
            tool(
                "generate_blog_header",
                "Generate an ACTUAL blog header image (1200x630). "
                "Creates a real image file stored for reuse.",
                {
                    "title": {"type": "string", "description": "Blog post title for context"},
                    "mood": {"type": "string", "description": "Visual mood: professional, energetic, calm, etc."},
                    "style": {"type": "string", "description": f"One of: {', '.join(_IMAGE_STYLES)}"},
                    "elements": {"type": "string", "description": "Key visual elements to include"},
                },
                ["title"],
            ),
            tool(
                "design_carousel",
                "Design a multi-slide carousel. Generates an image for each slide. "
                "Hook on slide 1, CTA on last. Each slide stored as reusable asset.",
                {
                    "topic": {"type": "string"},
                    "platform": {"type": "string", "description": "instagram or linkedin"},
                    "slides_count": {"type": "string", "description": "Number of slides (5-10)"},
                    "key_points": {"type": "array", "items": {"type": "string"}},
                    "style": {"type": "string"},
                },
                ["topic", "platform"],
            ),
            tool(
                "create_video_brief",
                "Create a video brief/storyboard with generated thumbnail. "
                "Produces shot list + generates a thumbnail image.",
                {
                    "concept": {"type": "string"},
                    "platform": {"type": "string", "description": "instagram_reels, tiktok, youtube_shorts"},
                    "duration": {"type": "string", "description": "e.g. 15s, 30s, 60s"},
                    "hook": {"type": "string", "description": "Opening hook (first 3 seconds)"},
                    "cta": {"type": "string", "description": "Call-to-action at end"},
                },
                ["concept", "platform"],
            ),
            tool(
                "generate_ad_creative",
                "Generate ad creative images with A/B variations. "
                "Each variation is a real image stored for reuse.",
                {
                    "platform": {"type": "string", "description": "meta, google_display, linkedin"},
                    "objective": {"type": "string", "description": "awareness, traffic, conversions"},
                    "headline": {"type": "string"},
                    "description": {"type": "string"},
                    "style": {"type": "string"},
                    "variations": {"type": "string", "description": "Number of variations (2-4)"},
                },
                ["platform", "objective", "headline"],
            ),
            tool(
                "find_existing_assets",
                "Search previously generated assets to reuse. Check before generating new ones.",
                {
                    "query": {"type": "string", "description": "What kind of asset to find"},
                    "platform": {"type": "string", "description": "Filter by platform (optional)"},
                    "asset_type": {"type": "string", "description": "image, video_brief, carousel (optional)"},
                },
                ["query"],
            ),
            tool(
                "set_brand_identity",
                "Store this company's visual identity (colours, typography, logo rules) so every "
                "asset is generated on-brand. There are NO defaults - only what the founder/brand "
                "team gives you is stored. Replaces the prior identity (one source of truth).",
                {
                    "colors": {"type": "array", "items": {"type": "object"}, "description":
                               "Palette as [{name, hex, use}] e.g. {name:'primary', hex:'#1F3864', use:'headlines'}"},
                    "typography": {"type": "array", "items": {"type": "object"}, "description":
                                   "Fonts as [{role, font}] e.g. {role:'heading', font:'Inter'}"},
                    "logo_rules": {"type": "string", "description": "Clear-space, min-size, do/don't rules (optional)"},
                    "imagery_style": {"type": "string", "description": "Photography/illustration direction (optional)"},
                },
                ["colors"],
            ),
            tool(
                "design_qa",
                "Quality-check a REAL generated asset before it ships. Reads the actual image file "
                "(true pixel dimensions, aspect ratio, file size) and runs a vision check for text "
                "legibility and on-brand look. Every finding comes from the file itself - nothing invented.",
                {
                    "asset_id": {"type": "string", "description": "Asset id to check (from generation or find_existing_assets)"},
                    "intended_platform": {"type": "string", "description": "Where it will be used, to check aspect fit (optional)"},
                },
                ["asset_id"],
            ),
            tool(
                "campaign_creative_set",
                "Batch-generate a coordinated creative set for one campaign (e.g. ad banner + social "
                "post + story) in a single consistent style, applying the stored brand identity if set. "
                "Reports exactly what generated and what failed - no invented successes.",
                {
                    "campaign": {"type": "string", "description": "Campaign name / theme"},
                    "message": {"type": "string", "description": "Core message or headline for the set"},
                    "platforms": {"type": "array", "items": {"type": "string"}, "description":
                                  "Platforms to produce for, e.g. ['linkedin','instagram','instagram_story']"},
                    "style": {"type": "string", "description": "Visual style (optional, defaults to brand/imagery style)"},
                },
                ["campaign", "message", "platforms"],
            ),
            tool(
                "design_report",
                "Report on real design output over a period: assets generated by type/platform from "
                "the asset store, reuse counts, and pending design requests from tasks. Creative CTR / "
                "engagement is honestly flagged as needing ad-platform data (Jordan does not have it).",
                {
                    "days": {"type": "integer", "description": "Look-back window in days (default 30)"},
                },
                [],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "generate_social_graphic": self._generate_social_graphic,
            "generate_blog_header": self._generate_blog_header,
            "design_carousel": self._design_carousel,
            "create_video_brief": self._create_video_brief,
            "generate_ad_creative": self._generate_ad_creative,
            "find_existing_assets": self._find_existing_assets,
            "set_brand_identity": self._set_brand_identity,
            "design_qa": self._design_qa,
            "campaign_creative_set": self._campaign_creative_set,
            "design_report": self._design_report,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _product_grounded_prompt(
        self, concept: str, *, text_overlay: str = "", colors: str = "",
    ) -> str:
        """Image models invent plausible-but-wrong product slogans without grounding.

        Measured live: Zavorik (AI Department-as-a-Service) Instagram graphic came back
        as 'Simplify Your Payments with Zavorik' - classic fintech stock hallucination
        because the prompt was only a vague concept with no company identity. Also saw
        other brand names appear when the model treated 'startup SaaS' as a free slot.
        """
        from app.agents.language_pref import company_lock_image_rules
        profile = (self._company_profile_line() or "").strip()
        brand = (self._brand_prompt_suffix() or "").strip()
        name = (self._company_name() or "").strip()
        parts: list[str] = []
        if profile:
            parts.append(profile)
        parts.append(company_lock_image_rules(name, profile))
        parts.append(f"Visual concept: {concept.strip()}")
        overlay = (text_overlay or "").strip()
        if overlay:
            parts.append(
                f"Render ONLY this exact on-image text (no other slogans): '{overlay}'"
            )
        else:
            if name:
                parts.append(
                    f"Prefer NO slogan text in the image. If any text appears, use "
                    f"only the company name '{name}' - never a made-up tagline, never "
                    f"another company's name."
                )
            else:
                parts.append("Prefer NO promotional slogan text in the image.")
        if colors:
            parts.append(f"Use these brand colors: {colors}")
        if brand:
            parts.append(brand)
        return ". ".join(parts)

    def _image_fails_product_lock(self, file_path: str, company_name: str) -> str | None:
        """Vision sniff against THIS company's profile - not a static deny-list.

        A fintech profile may correctly say 'payments'. Fail only when the pixels claim
        another brand, or a product category the profile does not support.
        """
        try:
            from app.core.vision import describe_image
            p = Path(file_path)
            if not p.is_file():
                root = Path(__file__).resolve().parents[3]
                p = root / file_path
            if not p.is_file():
                return None
            profile = (self._company_profile_line() or "").strip() or "(no profile on file)"
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            data_url = f"data:image/png;base64,{b64}"
            q = (
                f"Company name: '{company_name}'.\n"
                f"Company profile (source of truth):\n{profile[:600]}\n\n"
                "Read ALL text visible in this marketing image. Answer YES on the first "
                "line if EITHER: (1) it names/logos any company other than the company "
                "name above, OR (2) the on-image slogan/product claim is NOT supported by "
                "the profile (invented category). Answer NO if the image matches the "
                "profile (including when the profile IS payments/fintech and the image "
                "says payments). Second line: quote the visible text."
            )
            desc = describe_image(data_url, q)
            if not desc or desc.startswith("["):
                return None
            head = desc.strip().splitlines()[0].upper()
            if head.startswith("YES"):
                return desc[:240]
        except Exception as e:
            log.warning(f"product-lock vision check skipped: {e}")
        return None

    def _generate_social_graphic(self, args: dict):
        platform = (args.get("platform") or "instagram").strip().lower()
        concept = (args.get("concept") or "").strip()
        if not concept:
            return self._err("generate_social_graphic", "concept required")

        style = args.get("style") or "minimal"
        text_overlay = args.get("text_overlay") or ""
        colors = args.get("brand_colors") or ""
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        prompt = self._product_grounded_prompt(
            concept, text_overlay=text_overlay, colors=colors,
        )

        result = self._assets.generate_image(
            self.company_id,
            prompt=prompt,
            platform=platform,
            style=style,
            dimensions=dims,
            aspect_ratio=aspect,
            agent_role=self.ROLE,
            department_id=self._dept_id,
            tags=["social", platform, style],
            context=f"Social media graphic for {platform}",
        )

        if not result.get("success"):
            return (
                {"error": result.get("error", "Image generation failed"),
                 "fallback": "Describe what you need - I can retry or adjust the prompt."},
                {"type": "error", "tool": "generate_social_graphic"},
            )

        # One retry if pixels invent another brand or a product the profile doesn't support.
        name = (self._company_name() or "").strip() or "our company"
        abs_or_rel = result.get("file_path") or result.get("relative_path") or ""
        bad = self._image_fails_product_lock(abs_or_rel, name)
        if bad:
            log.warning(f"social graphic failed product lock - regenerating once: {bad[:120]}")
            profile = (self._company_profile_line() or "").strip()[:300]
            retry_prompt = (
                prompt
                + f". CRITICAL RETRY: previous render wrongly showed: {bad[:160]}. "
                f"Redraw faithful to this profile only: {profile or name}. "
                f"ZERO invented slogans; if any text, only '{name}' or profile words. "
                "No other brands."
            )
            retry = self._assets.generate_image(
                self.company_id,
                prompt=retry_prompt,
                platform=platform,
                style=style,
                dimensions=dims,
                aspect_ratio=aspect,
                agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["social", platform, style, "product_lock_retry"],
                context=f"Social media graphic for {platform} (product-lock retry)",
            )
            if retry.get("success"):
                result = retry
                prompt = retry_prompt

        self._auto_save(
            f"Generated {platform} graphic: {concept[:60]}. "
            f"Asset ID: {result['asset_id'][:8]}. Style: {style}. Dims: {dims}."
        )
        self._record_asset(
            asset_id=result["asset_id"],
            platform=platform,
            prompt=concept,
        )

        return (
            {"success": True, "platform": platform, "dimensions": dims,
             "asset_id": result["asset_id"],
             "file_path": result["relative_path"],
             "prompt_used": prompt[:200],
             "style": style, "reusable": True,
             "instruction": f"Image generated and stored. Asset ID: {result['asset_id'][:8]}. "
                           f"Tell the user: 'I've created a {platform} graphic ({dims}) - {concept[:60]}. "
                           f"It's saved and reusable for future posts.'"},
            {"type": "social_graphic_generated", "platform": platform,
             "asset_id": result["asset_id"], "agent": self.ROLE},
        )

    def _generate_blog_header(self, args: dict):
        title = (args.get("title") or "").strip()
        if not title:
            return self._err("generate_blog_header", "title required")
        mood = args.get("mood") or "professional"
        style = args.get("style") or "minimal"
        elements = args.get("elements") or ""

        prompt = f"Blog header image for article: '{title}'. Mood: {mood}."
        if elements:
            prompt += f" Include: {elements}."

        result = self._assets.generate_image(
            self.company_id,
            prompt=prompt,
            platform="blog_header",
            style=style,
            dimensions="1200x630",
            aspect_ratio="1.91:1",
            agent_role=self.ROLE,
            department_id=self._dept_id,
            tags=["blog", "header", style],
            context=f"Header for blog post: {title}",
        )

        if not result.get("success"):
            return (
                {"error": result.get("error", "Image generation failed")},
                {"type": "error", "tool": "generate_blog_header"},
            )

        self._auto_save(
            f"Generated blog header: {title[:50]}. "
            f"Asset ID: {result['asset_id'][:8]}. Style: {style}."
        )
        self._record_asset(asset_id=result["asset_id"], platform="blog_header", prompt=title)

        return (
            {"success": True, "title": title, "dimensions": "1200x630",
             "asset_id": result["asset_id"],
             "file_path": result["relative_path"],
             "style": style, "reusable": True,
             "instruction": f"Blog header generated. Asset ID: {result['asset_id'][:8]}. "
                           f"Stored for reuse."},
            {"type": "blog_header_generated", "title": title[:40],
             "asset_id": result["asset_id"], "agent": self.ROLE},
        )

    def _design_carousel(self, args: dict):
        topic = (args.get("topic") or "").strip()
        platform = (args.get("platform") or "instagram").strip().lower()
        if not topic:
            return self._err("design_carousel", "topic required")
        slides_count = int(args.get("slides_count") or "5")
        key_points = args.get("key_points") or []
        style = args.get("style") or "bold"

        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        slide_plan = self._llm_json_ctx(
            f"Plan a {slides_count}-slide carousel for {platform} on: '{topic}'.\n"
            f"Style: {style}\n"
            f"{self._opt_list('key_points', key_points)}\n"
            "Slide 1 = attention hook. Last slide = CTA.\n"
            "Return JSON: {\"slides\": [{\"slide_num\": int, \"headline\": str, "
            "\"image_prompt\": str (what the background image should show), "
            "\"text_overlay\": str (text ON the slide)}]}",
            recall_query=f"brand visual carousel {topic}",
            max_tokens=2400,
        )
        slides = slide_plan.get("slides") or []
        if not slides:
            return self._empty_llm("design_carousel")

        generated_slides: list[dict] = []
        for slide in slides[:slides_count]:
            img_prompt = slide.get("image_prompt") or slide.get("headline") or topic
            slide_result = self._assets.generate_image(
                self.company_id,
                prompt=img_prompt,
                platform=platform,
                style=style,
                dimensions=dims,
                aspect_ratio=aspect,
                agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["carousel", platform, f"slide_{slide.get('slide_num', 0)}"],
                context=f"Carousel slide {slide.get('slide_num', '?')}: {topic}",
            )
            generated_slides.append({
                "slide_num": slide.get("slide_num"),
                "headline": slide.get("headline"),
                "text_overlay": slide.get("text_overlay"),
                "image_generated": slide_result.get("success", False),
                "asset_id": slide_result.get("asset_id", ""),
                "file_path": slide_result.get("relative_path", ""),
            })
            if slide_result.get("success") and slide_result.get("asset_id"):
                self._record_asset(
                    asset_id=slide_result["asset_id"],
                    platform=f"{platform}_slide_{slide.get('slide_num', '?')}",
                    prompt=img_prompt,
                )

        success_count = sum(1 for s in generated_slides if s.get("image_generated"))
        self._auto_save(
            f"Carousel: {topic[:40]} ({success_count}/{len(generated_slides)} slides generated). "
            f"Platform: {platform}, style: {style}."
        )

        rows = [[s.get("slide_num"), s.get("headline"), s.get("text_overlay"),
                 "Yes" if s.get("image_generated") else "No",
                 s.get("asset_id", "")[:8]]
                for s in generated_slides]
        self._publish_table(f"Carousel - {topic[:30]}",
                           ["slide", "headline", "text_overlay", "image_ok", "asset_id"], rows)

        return (
            {"success": True, "topic": topic, "platform": platform,
             "total_slides": len(generated_slides),
             "images_generated": success_count,
             "slides": generated_slides[:3],
             "instruction": f"Carousel created: {success_count} images generated for '{topic}'. "
                           f"All slides stored and reusable. Present the carousel spec to the user."},
            {"type": "carousel_designed", "topic": topic[:40],
             "slides": len(generated_slides), "agent": self.ROLE},
        )

    def _create_video_brief(self, args: dict):
        concept = (args.get("concept") or "").strip()
        platform = (args.get("platform") or "instagram_reels").strip().lower()
        if not concept:
            return self._err("create_video_brief", "concept required")
        duration = args.get("duration") or "30s"
        hook = args.get("hook") or ""
        cta = args.get("cta") or ""

        brief_data = self._llm_json_ctx(
            f"Video brief for {platform}, duration: {duration}.\n"
            f"Concept: {concept}\n"
            f"{f'Hook (first 3s): {hook}' if hook else ''}\n"
            f"{f'CTA: {cta}' if cta else ''}\n"
            "Return JSON: {\"shots\": [{\"timestamp\": str, \"visual\": str, "
            "\"text_overlay\": str, \"transition\": str}], "
            "\"music_mood\": str, \"thumbnail_prompt\": str "
            "(describe what the video thumbnail should look like)}",
            recall_query=f"video content {platform} {concept[:30]}",
            max_tokens=2400,
        )
        shots = brief_data.get("shots") or []
        thumbnail_prompt = brief_data.get("thumbnail_prompt") or f"Thumbnail for: {concept}"
        music_mood = brief_data.get("music_mood") or ""

        if not shots:
            return self._empty_llm("create_video_brief")

        result = self._assets.generate_video_brief(
            self.company_id,
            concept=concept,
            platform=platform,
            duration=duration,
            shots=shots,
            thumbnail_prompt=thumbnail_prompt,
            agent_role=self.ROLE,
            department_id=self._dept_id,
            tags=["video", platform],
        )

        rows = [[s.get("timestamp"), s.get("visual"), s.get("text_overlay"),
                 s.get("transition")] for s in shots]
        self._publish_table(f"Video brief - {concept[:30]}",
                           ["timestamp", "visual", "text_overlay", "transition"], rows)
        self._auto_save(
            f"Video brief: {concept[:40]} ({platform}, {duration}). "
            f"{len(shots)} shots. Thumbnail generated."
        )

        thumbnail_ok = (result.get("thumbnail") or {}).get("success", False)
        return (
            {"success": True, "concept": concept, "platform": platform,
             "duration": duration, "shots": len(shots),
             "music_mood": music_mood,
             "thumbnail_generated": thumbnail_ok,
             "thumbnail_asset_id": (result.get("thumbnail") or {}).get("asset_id", ""),
             "brief_path": result.get("brief_path", ""),
             "instruction": f"Video brief created: {len(shots)} shots, {duration}. "
                           f"{'Thumbnail generated.' if thumbnail_ok else 'Thumbnail failed.'} "
                           f"Present the shot list to the user."},
            {"type": "video_brief_created", "concept": concept[:40], "agent": self.ROLE},
        )

    def _generate_ad_creative(self, args: dict):
        platform = (args.get("platform") or "meta").strip().lower()
        objective = (args.get("objective") or "").strip()
        headline = (args.get("headline") or "").strip()
        if not objective or not headline:
            return self._err("generate_ad_creative", "platform, objective, and headline required")
        description = args.get("description") or ""
        style = args.get("style") or "bold"
        variations = min(int(args.get("variations") or "2"), 4)

        dims_map = {"meta": ("1080x1080", "1:1"), "google_display": ("1200x628", "1.91:1"),
                    "linkedin": ("1200x628", "1.91:1")}
        dims, aspect = dims_map.get(platform, ("1080x1080", "1:1"))

        generated: list[dict] = []
        variation_labels = ["A", "B", "C", "D"]
        for i in range(variations):
            label = variation_labels[i]
            prompt = (
                f"Ad creative variation {label} for {platform}. "
                f"Headline: {headline}. Objective: {objective}. "
                f"{f'Description: {description}. ' if description else ''}"
                f"Variation {label} - {'primary focus' if i == 0 else 'alternative angle'}."
            )
            result = self._assets.generate_image(
                self.company_id,
                prompt=prompt,
                platform=platform,
                style=style,
                dimensions=dims,
                aspect_ratio=aspect,
                agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["ad_creative", platform, f"variation_{label.lower()}", objective],
                context=f"Ad creative for {platform} - {objective}",
            )
            generated.append({
                "variation": label,
                "success": result.get("success", False),
                "asset_id": result.get("asset_id", ""),
                "file_path": result.get("relative_path", ""),
                "error": result.get("error", ""),
            })

        success_count = sum(1 for g in generated if g.get("success"))

        # Nothing generated is a failure, not a success with a zero count - otherwise the
        # agent narrates a reason it invented for an error it never saw.
        if success_count == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "image generation failed")
            return self._err(
                "generate_ad_creative",
                f"No creatives were generated - {reason}. This is an image provider problem, "
                f"not a brief problem: report this error as-is and do not guess at another cause.",
            )
        rows = [[g["variation"], "Yes" if g["success"] else "No",
                 g.get("asset_id", "")[:8], g.get("file_path", "")]
                for g in generated]
        self._publish_table(f"Ad creatives - {headline[:30]}",
                           ["variation", "generated", "asset_id", "file"], rows)
        self._auto_save(
            f"Ad creatives for {platform}: {headline[:40]} "
            f"({success_count}/{variations} generated). Objective: {objective}."
        )

        return (
            {"success": True, "platform": platform, "headline": headline,
             "variations_generated": success_count,
             "variations": generated,
             "instruction": f"{success_count} of {variations} ad creative variations generated for "
                           f"{platform}, stored and reusable for A/B testing."
                           + (f" {variations - success_count} failed - say so." if success_count < variations else "")},
            {"type": "ad_creative_generated", "platform": platform,
             "variations": success_count, "agent": self.ROLE},
        )

    def _find_existing_assets(self, args: dict):
        query = (args.get("query") or "").strip()
        platform = (args.get("platform") or "").strip().lower()
        asset_type = (args.get("asset_type") or "").strip()

        results = self._assets.find_assets(
            self.company_id,
            query=query,
            platform=platform,
            asset_type=asset_type,
            limit=8,
        )

        if not results:
            return (
                {"found": 0, "assets": [],
                 "instruction": "No matching assets found. Generate new ones."},
                {"type": "assets_searched", "query": query, "found": 0, "agent": self.ROLE},
            )

        assets = [{
            "asset_id": r.get("id", ""),
            "prompt": (r.get("prompt") or "")[:80],
            "platform": r.get("platform"),
            "style": r.get("style"),
            "dimensions": r.get("dimensions"),
            "asset_type": r.get("asset_type"),
            "file_path": r.get("file_path", ""),
            "reuse_count": r.get("reuse_count", 0),
            "created_at": r.get("created_at", ""),
        } for r in results]

        return (
            {"found": len(assets), "assets": assets,
             "instruction": f"Found {len(assets)} existing assets. "
                           "Reuse if appropriate - mention asset ID when referencing."},
            {"type": "assets_searched", "query": query, "found": len(assets), "agent": self.ROLE},
        )

    # ---- brand identity (per-company, no hardcoded values) -------------------
    _BRAND_TYPE = "brand_visual"

    def _load_brand_identity(self) -> dict | None:
        import json
        try:
            rows = self._memory.get_by_type(self.company_id, self._BRAND_TYPE, limit=1)
        except Exception:
            rows = None
        if not rows:
            return None
        raw = rows[0].get("content") or ""
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _brand_prompt_suffix(self) -> str:
        """Turn the stored identity into a prompt fragment so generation stays on-brand.
        Empty string when no identity is set - we never invent a palette."""
        bits: list[str] = []
        # Research angles from Morgan when this visual was briefed after a research hop.
        try:
            handoff = self._research_handoff_from_task()
            if handoff:
                # Keep short — image models choke on long prose.
                bits.append("Visual brief from research: " + handoff.replace("\n", " ")[:350])
        except Exception:
            pass
        ident = self._load_brand_identity()
        if not ident and not bits:
            return ""
        if ident:
            colors = ident.get("colors") or []
            pal = ", ".join(
                f"{(c.get('name') or '').strip() or 'colour'} {c.get('hex')}"
                + (f" ({c.get('use')})" if c.get("use") else "")
                for c in colors if isinstance(c, dict) and c.get("hex"))
            if pal:
                bits.append(f"Use the brand palette: {pal}")
            typo = ident.get("typography") or []
            fonts = ", ".join(
                f"{(t.get('role') or '').strip() or 'text'}: {t.get('font')}"
                for t in typo if isinstance(t, dict) and t.get("font"))
            if fonts:
                bits.append(f"Typography — {fonts}")
            if (ident.get("imagery_style") or "").strip():
                bits.append(f"Imagery direction: {ident['imagery_style'].strip()}")
        return (". " + ". ".join(bits)) if bits else ""

    def _set_brand_identity(self, args: dict):
        import json
        colors = []
        for c in (args.get("colors") or []):
            if isinstance(c, dict) and c.get("hex"):
                colors.append({"name": str(c.get("name") or "").strip(),
                               "hex": str(c["hex"]).strip(),
                               "use": str(c.get("use") or "").strip()})
            elif isinstance(c, str) and c.strip():
                colors.append({"name": "", "hex": c.strip(), "use": ""})
        if not colors:
            return self._err("set_brand_identity",
                             "colors required - at least one {name, hex, use}. "
                             "Do not invent a palette; ask the founder/brand team for it.")
        typography = []
        for t in (args.get("typography") or []):
            if isinstance(t, dict) and t.get("font"):
                typography.append({"role": str(t.get("role") or "").strip(),
                                   "font": str(t["font"]).strip()})
        identity = {
            "colors": colors,
            "typography": typography,
            "logo_rules": str(args.get("logo_rules") or "").strip(),
            "imagery_style": str(args.get("imagery_style") or "").strip(),
        }
        # One canonical identity - replace any prior so generation reads a single source.
        try:
            for r in self._memory.get_by_type(self.company_id, self._BRAND_TYPE, limit=10):
                if r.get("id") and hasattr(self._memory, "delete"):
                    self._memory.delete(r["id"])
        except Exception:
            pass
        # Content is human-readable AND holds the JSON, so the existing
        # "brand colors logo visual identity" search surfaces it for every generator.
        summary = "Brand visual identity — colours: " + ", ".join(
            f"{c['name'] or 'colour'} {c['hex']}" for c in colors)
        if typography:
            summary += "; fonts: " + ", ".join(f"{t['role'] or 'text'} {t['font']}" for t in typography)
        self._memory.save(self.company_id, self._BRAND_TYPE, title="Brand visual identity",
                          content=summary + "\n" + json.dumps(identity),
                          source="creative_designer", permanent=True)
        rows = [["colour", c["name"] or "-", c["hex"], c["use"] or "-"] for c in colors] + \
               [["font", t["role"] or "-", t["font"], "-"] for t in typography]
        if identity["logo_rules"]:
            rows.append(["logo", "rules", identity["logo_rules"][:60], "-"])
        if identity["imagery_style"]:
            rows.append(["imagery", "style", identity["imagery_style"][:60], "-"])
        self._publish_table("Brand visual identity", ["type", "name", "value", "use"], rows)
        return (
            {"success": True, "colors": colors, "typography": typography,
             "instruction": "Confirm the visual identity is stored. From now on campaign_creative_set "
                            "applies this palette/typography and design_qa checks against it. "
                            "Tell the team it's live."},
            {"type": "set_brand_identity", "colors": len(colors), "agent": self.ROLE},
        )

    # ---- design QA on a real asset file --------------------------------------
    @staticmethod
    def _png_dimensions(path) -> tuple[int, int] | None:
        """Real pixel size from the PNG IHDR header - no image library needed."""
        try:
            with open(path, "rb") as f:
                head = f.read(24)
            if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
                return None
            width = int.from_bytes(head[16:20], "big")
            height = int.from_bytes(head[20:24], "big")
            return width, height
        except Exception:
            return None

    def _design_qa(self, args: dict):
        import os
        from math import gcd
        from pathlib import Path as _P
        asset_id = (args.get("asset_id") or "").strip()
        if not asset_id:
            return self._err("design_qa", "asset_id required")
        intended = (args.get("intended_platform") or "").strip().lower()

        # Find the asset record so we read the REAL file, not a guess.
        rec = None
        try:
            res = (self._assets._db.table("creative_assets").select("*")
                   .eq("company_id", self.company_id).eq("id", asset_id).limit(1).execute())
            rec = (res.data or [None])[0]
        except Exception:
            rec = None
        if not rec:
            return self._err("design_qa",
                             f"No asset {asset_id[:8]} found for this company - cannot QA an asset "
                             "that is not in the store. Check the id.")
        rel = rec.get("file_path") or ""
        root = _P(__file__).resolve().parents[3]
        abs_path = root / rel
        if not rel or not abs_path.exists():
            return self._err("design_qa",
                             f"Asset {asset_id[:8]} record exists but its file is missing on disk "
                             f"({rel or 'no path'}). Cannot inspect what is not there.")

        size_kb = round(os.path.getsize(abs_path) / 1024, 1)
        dims = self._png_dimensions(abs_path)
        stored_dims = rec.get("dimensions") or ""
        findings: list[dict] = []
        if dims:
            w, h = dims
            g = gcd(w, h) or 1
            aspect = f"{w // g}:{h // g}"
            findings.append({"check": "resolution", "value": f"{w}x{h}px",
                             "verdict": "ok" if min(w, h) >= 600 else "low - may look soft when scaled up"})
            findings.append({"check": "aspect_ratio", "value": aspect, "verdict": "measured"})
            if intended:
                target = _PLATFORM_DIMS.get(intended, (None, None))[1]
                if target:
                    findings.append({"check": f"fit for {intended}", "value": f"needs {target}",
                                     "verdict": "match" if target == aspect else f"mismatch - is {aspect}"})
            if stored_dims and stored_dims.replace(" ", "") != f"{w}x{h}":
                findings.append({"check": "requested vs actual", "value": f"asked {stored_dims}, got {w}x{h}",
                                 "verdict": "differs - image model reshapes to its own sizes"})
        else:
            findings.append({"check": "resolution", "value": "unreadable header",
                             "verdict": "not a standard PNG - cannot measure"})
        findings.append({"check": "file_size", "value": f"{size_kb} KB",
                         "verdict": "heavy - consider compressing" if size_kb > 3000 else "ok"})

        # Vision pass: legibility + on-brand look, grounded in the actual pixels.
        vision = ""
        try:
            import base64
            with open(abs_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
            from app.core.vision import describe_image
            ident = self._load_brand_identity()
            brand_q = ""
            if ident and (ident.get("colors")):
                pal = ", ".join(c.get("hex") for c in ident["colors"] if isinstance(c, dict) and c.get("hex"))
                brand_q = f" The brand palette is {pal} - does the image use these colours?"
            vision = describe_image(
                b64,
                "You are doing design QA. Is any text legible and large enough? Is it visually "
                "balanced and uncluttered? Any obvious artefacts or spelling errors in text?"
                + brand_q + " Be specific and critical; do not be reassuring by default.")
        except Exception as e:
            vision = f"(vision check unavailable: {e})"

        rows = [[f["check"], f["value"], f["verdict"]] for f in findings]
        self._publish_table(f"Design QA - {asset_id[:8]}", ["check", "value", "verdict"], rows)
        return (
            {"success": True, "asset_id": asset_id, "file": rel,
             "measured": findings, "vision_review": vision,
             "instruction": "Report the measured checks (all from the real file) and the vision review. "
                            "If anything is a mismatch/low/heavy, recommend a concrete fix (regenerate at "
                            "correct aspect, increase contrast, etc.). End with a ship / fix-first verdict."},
            {"type": "design_qa", "asset_id": asset_id[:8], "agent": self.ROLE},
        )

    # ---- coordinated campaign set --------------------------------------------
    def _campaign_creative_set(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        message = (args.get("message") or "").strip()
        platforms = [str(p).strip().lower() for p in (args.get("platforms") or []) if str(p).strip()]
        if not campaign or not message or not platforms:
            return self._err("campaign_creative_set", "campaign, message, and platforms all required")
        ident = self._load_brand_identity()
        style = (args.get("style") or "").strip() or \
            ((ident or {}).get("imagery_style") or "").strip() or "bold"
        brand_suffix = self._brand_prompt_suffix()

        generated: list[dict] = []
        for p in platforms:
            dims, aspect = _PLATFORM_DIMS.get(p, ("1080x1080", "1:1"))
            prompt = (f"Campaign creative for {campaign}. Message: {message}. "
                      f"Designed for {p} ({aspect}). Keep the same visual system across the set"
                      f"{brand_suffix}.")
            result = self._assets.generate_image(
                self.company_id, prompt=prompt, platform=p, style=style,
                dimensions=dims, aspect_ratio=aspect, agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["campaign_set", campaign[:30], p],
                context=f"Campaign set '{campaign}' for {p}",
            )
            generated.append({"platform": p, "success": result.get("success", False),
                              "asset_id": result.get("asset_id", ""),
                              "file_path": result.get("relative_path", ""),
                              "error": result.get("error", "")})

        ok = sum(1 for g in generated if g.get("success"))
        if ok == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "image generation failed")
            return self._err("campaign_creative_set",
                             f"No creatives generated for '{campaign}' - {reason}. This is an image "
                             "provider problem; report it as-is, do not invent another cause.")
        rows = [[g["platform"], "Yes" if g["success"] else "No",
                 g.get("asset_id", "")[:8], g.get("file_path", "")] for g in generated]
        self._publish_table(f"Campaign set - {campaign[:30]}",
                            ["platform", "generated", "asset_id", "file"], rows)
        self._auto_save(f"Campaign creative set '{campaign}': {ok}/{len(platforms)} generated. "
                        f"Message: {message[:60]}." + (" On stored brand identity." if ident else ""))
        return (
            {"success": True, "campaign": campaign, "generated": ok, "of": len(platforms),
             "brand_identity_applied": bool(ident), "assets": generated,
             "instruction": f"{ok} of {len(platforms)} campaign creatives generated in one consistent style"
                            + (" using the stored brand identity" if ident else
                               " (no brand identity stored yet - set_brand_identity to lock colours/fonts)")
                            + ". If any failed, say which and why. Suggest running design_qa before they ship."},
            {"type": "campaign_creative_set", "campaign": campaign[:30], "generated": ok, "agent": self.ROLE},
        )

    # ---- design report (real output, honest about CTR) -----------------------
    def _design_report(self, args: dict):
        from datetime import datetime, timezone, timedelta
        try:
            days = int(args.get("days") or 30)
        except Exception:
            days = 30
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

        assets = []
        try:
            res = (self._assets._db.table("creative_assets").select("*")
                   .eq("company_id", self.company_id).gte("created_at", since)
                   .order("created_at", desc=True).limit(500).execute())
            assets = res.data or []
        except Exception:
            assets = []

        by_type: dict[str, int] = {}
        by_platform: dict[str, int] = {}
        reused = 0
        for a in assets:
            by_type[a.get("asset_type") or "image"] = by_type.get(a.get("asset_type") or "image", 0) + 1
            by_platform[a.get("platform") or "-"] = by_platform.get(a.get("platform") or "-", 0) + 1
            if (a.get("reuse_count") or 0) > 0:
                reused += 1

        # Pending design requests from the task board (real, not invented).
        pending = []
        try:
            tres = (self._assets._db.table("tasks").select("id,title,status,assigned_role")
                    .eq("company_id", self.company_id).eq("assigned_role", self.ROLE)
                    .in_("status", ["pending", "in_progress", "open"]).limit(50).execute())
            pending = tres.data or []
        except Exception:
            pending = []

        rows = [["Assets generated", str(len(assets)), f"last {days} days"]]
        for t, n in sorted(by_type.items(), key=lambda x: -x[1]):
            rows.append([f"  by type: {t}", str(n), ""])
        for p, n in sorted(by_platform.items(), key=lambda x: -x[1])[:8]:
            rows.append([f"  by platform: {p}", str(n), ""])
        rows.append(["Assets reused", str(reused),
                     f"{round(100*reused/len(assets))}% of set" if assets else "no assets"])
        rows.append(["Pending design requests", str(len(pending)), "from task board"])
        rows.append(["Creative CTR / engagement", "not available",
                     "needs ad-platform data (Meta/Google/LinkedIn Ads) - not connected to Jordan"])
        self._publish_table(f"Design report - last {days} days",
                           ["metric", "value", "note"], rows)

        ident = self._load_brand_identity()
        return (
            {"success": True, "days": days, "assets_generated": len(assets),
             "by_type": by_type, "by_platform": by_platform, "reused": reused,
             "pending_requests": len(pending),
             "brand_identity_set": bool(ident),
             "ctr_note": "Creative performance (CTR, engagement) needs ad-platform data which is not "
                         "connected - report output volume honestly and do NOT invent performance numbers.",
             "instruction": "Summarise real design output (volume by type/platform, reuse rate, pending "
                            "requests). Be explicit that CTR/engagement is not measurable here without ad "
                            "data. End with recommendations grounded in the numbers - e.g. low reuse -> build "
                            "a reusable template set; no brand identity set -> run set_brand_identity; "
                            "large backlog -> flag capacity."},
            {"type": "design_report", "assets": len(assets), "agent": self.ROLE},
        )
