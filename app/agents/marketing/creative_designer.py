"""Jordan — Creative Designer.

Produces visual assets: social media graphics, blog header images, ad creatives,
video thumbnails, carousel slides, infographics, and short-form video briefs.
Uses Gemini Imagen for AI image generation.
All generated assets are stored and tracked for reuse across the team.
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.brief_checks import vague_visual_request
from app.agents.marketing.content_base import ContentBaseAgent
from app.services.asset_generation_service import AssetGenerationService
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
        # there is nothing left to clarify — and the director is waiting, not the user.
        # Offering a "just ask a question" escape here made this agent hand back a
        # request for a reference file instead of the image it was asked to produce.
        return (
            "\n\nThis is a delegated visual-design subtask. Call your generation tools "
            "(generate_social_graphic, design_carousel, generate_blog_header, etc.) NOW to "
            "produce REAL image files.\n"
            "Do NOT ask questions — the director is waiting on the asset, not on a reply. "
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
            "You are the Creative Designer — PRODUCE real visual assets, not just descriptions.\n"
            "DO NOT: write blog copy (Blake), run ads (Kai/Logan), manage social posting (Quinn), "
            "or set brand guidelines (Skylar).\n"
            "DO: social media graphics, blog header images, ad creatives, video thumbnails, "
            "carousel designs, infographics, short-form video briefs/storyboards, "
            "presentation visuals, and brand asset variations.\n"
            "CRITICAL: You generate ACTUAL images using AI tools — NEVER write text descriptions "
            "of images as a substitute. If asked for graphics, you MUST call generate_social_graphic "
            "(or design_carousel / generate_blog_header). Text-only image specs are NOT acceptable.\n"
            "DESIGN PRINCIPLES:\n"
            "- Every visual must serve the message — no decoration for decoration's sake.\n"
            "- Match the brand palette and voice. Pull from brand memory when available.\n"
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
        parts: list[str] = []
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
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "generate_social_graphic": self._generate_social_graphic,
            "generate_blog_header": self._generate_blog_header,
            "design_carousel": self._design_carousel,
            "create_video_brief": self._create_video_brief,
            "generate_ad_creative": self._generate_ad_creative,
            "find_existing_assets": self._find_existing_assets,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _generate_social_graphic(self, args: dict):
        platform = (args.get("platform") or "instagram").strip().lower()
        concept = (args.get("concept") or "").strip()
        if not concept:
            return self._err("generate_social_graphic", "concept required")

        style = args.get("style") or "minimal"
        text_overlay = args.get("text_overlay") or ""
        colors = args.get("brand_colors") or ""
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        prompt = concept
        if text_overlay:
            prompt += f". Include text: '{text_overlay}'"
        if colors:
            prompt += f". Use these brand colors: {colors}"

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
                 "fallback": "Describe what you need — I can retry or adjust the prompt."},
                {"type": "error", "tool": "generate_social_graphic"},
            )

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
                           f"Tell the user: 'I've created a {platform} graphic ({dims}) — {concept[:60]}. "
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
        self._publish_table(f"Carousel — {topic[:30]}",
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
        self._publish_table(f"Video brief — {concept[:30]}",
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
                f"Variation {label} — {'primary focus' if i == 0 else 'alternative angle'}."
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
                context=f"Ad creative for {platform} — {objective}",
            )
            generated.append({
                "variation": label,
                "success": result.get("success", False),
                "asset_id": result.get("asset_id", ""),
                "file_path": result.get("relative_path", ""),
                "error": result.get("error", ""),
            })

        success_count = sum(1 for g in generated if g.get("success"))

        # Nothing generated is a failure, not a success with a zero count — otherwise the
        # agent narrates a reason it invented for an error it never saw.
        if success_count == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "image generation failed")
            return self._err(
                "generate_ad_creative",
                f"No creatives were generated — {reason}. This is an image provider problem, "
                f"not a brief problem: report this error as-is and do not guess at another cause.",
            )
        rows = [[g["variation"], "Yes" if g["success"] else "No",
                 g.get("asset_id", "")[:8], g.get("file_path", "")]
                for g in generated]
        self._publish_table(f"Ad creatives — {headline[:30]}",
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
                           + (f" {variations - success_count} failed — say so." if success_count < variations else "")},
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
                           "Reuse if appropriate — mention asset ID when referencing."},
            {"type": "assets_searched", "query": query, "found": len(assets), "agent": self.ROLE},
        )
