"""Jordan - Creative Designer.

Produces visual assets: social media graphics, blog header images, ad creatives,
video thumbnails, carousel slides, infographics, short-form video briefs, platform
resizes, product mockups, style-locked variants, and studio product cutouts.
Uses Gemini Imagen for AI image generation; resize is a real crop, not a redraw.
All generated assets are stored and tracked for reuse across the team.
"""

from __future__ import annotations

import base64
from pathlib import Path

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.brief_checks import vague_visual_request
from app.agents.marketing.content_base import ContentBaseAgent
from app.services.content.art_directions import DIRECTIONS_WITH_PICTURE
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
            "(generate_branded_graphic for anything carrying the brand, else "
            "generate_social_graphic / design_carousel / generate_blog_header) NOW to "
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

    def _source_asset(self, asset_id: str) -> tuple[dict | None, Path | None, str | None]:
        """Load a company-owned asset and its real file. Error string if missing."""
        aid = (asset_id or "").strip()
        if not aid:
            return None, None, "asset_id required"
        rec = self._assets.get_company_asset(self.company_id, aid)
        if not rec:
            return None, None, (
                f"No asset {aid[:8]} on file for this company. "
                "Use find_existing_assets or generate one first."
            )
        path = self._assets.resolve_asset_file(rec)
        if not path:
            return rec, None, (
                f"Asset {aid[:8]} is in the library but its file is missing on disk."
            )
        return rec, path, None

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
            "or set brand guidelines (Skylar). Do NOT build slide decks or presentation "
            "diagrams - that is Riley (presentation_specialist).\n"
            "DO: social media graphics, blog header images, ad creatives, video thumbnails, "
            "carousel designs, infographics, short-form video briefs/storyboards, "
            "brand asset variations, magic-resize, product mockups, style-locked variants, "
            "image edits, reusable templates, thumbnail variants, and campaign stills packs.\n"
            "CRITICAL: You generate ACTUAL images using AI tools - NEVER write text descriptions "
            "of images as a substitute. If asked for graphics, you MUST call a generation "
            "tool. Text-only image specs are NOT acceptable.\n"
            "ANYTHING CARRYING THE BRAND uses generate_branded_graphic - it composites the "
            "company's REAL logo file over the render. No image model can draw a logo: it "
            "makes something the right shape and wrong in every other way. If no logo is on "
            "file yet, run capture_brand_from_site on their website first. "
            "generate_social_graphic is for unbranded plates only.\n"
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
            "- Pipeline, in this order: direct_creative (the brief) → resolve_creative_asset "
            "(existing → capture_site → CSS visual → AI, never stock) → design_creative "
            "(spotlight/photo params) → design_qa (fail once, re-render, ship).\n"
            f"AVAILABLE STYLES: {', '.join(_IMAGE_STYLES)}."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        if self.provider_connected("canva"):
            parts.append("Canva connected")
        parts.append("AI image generation active (Gemini Imagen)")
        # WHAT IT ALREADY HAS, said before it can ask for it. Bounced off the branded-graphic
        # guard, Jordan replied with a table titled "What's still required" listing the logo
        # and the palette - both of which were already captured and sitting on disk. Nothing
        # in its context mentioned them, so "we have your logo" was a thing only a failing
        # tool call could tell it, and by then the turn was spent asking the founder for a
        # file they had already given.
        if self._brand_logo_path():
            parts.append("brand logo ON FILE - use generate_branded_graphic, do NOT ask "
                         "the founder for a logo or re-capture it")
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

        # THE COMPANY'S OWN SENTENCES, IN FULL. They are stored inside the brand identity
        # and were reaching this prompt only through a memory snippet that clips at a few
        # hundred characters - so the heading arrived and the sentences under it did not.
        # Read straight from the identity they come whole, which is the only form in which
        # they can stop a headline being written about software in general.
        try:
            said = (self._load_brand_identity() or {}).get("voice") or []
            if said:
                lines = "\n".join(f"- {line}" for line in said[:8])
                parts.append(
                    "HOW THIS COMPANY DESCRIBES ITSELF (their site, their words - write "
                    "headlines out of THESE nouns, never a generic software line):\n"
                    + lines)
        except Exception as e:
            log.debug(f"brand voice unavailable: {e}")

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
        """Group the design tools by the QUESTION being asked, so the scoper opens a
        handful of real alternatives rather than a wall of near-neighbours.

        GENERATE used to hold all twenty making tools. Measured the day it was split: asked
        for a branded launch graphic, Jordan called generate_social_graphic, then
        generate_ad_creative, then generate_social_graphic again, and never reached
        generate_branded_graphic - which was open the entire time, three names further down
        a list of twenty. Every other family here is two to four tools wide, and none of
        them has ever produced that.

        find_existing_assets rides along in each making family on purpose: the right first
        move before producing anything new is to check whether it already exists.
        """
        return {
            "BRAND": (
                "OUR OWN work - anything the founder calls ours: our launch graphic, our "
                "announcement, our post, a piece people will read as coming FROM this "
                "company and carrying its logo. If the ask says our/we/the company name, "
                "it belongs here rather than in GRAPHIC. "
                "Composites the real logo file rather than letting a model draw one, and "
                "captures the logo and palette off the company's site if they are not on "
                "file yet",
                ("design_creative", "capture_site",
                 "generate_branded_graphic", "capture_brand_from_site",
                 "find_existing_assets"),
            ),
            "GRAPHIC": (
                "a still image for a specific placement - a social graphic, a blog header, "
                "ad creative, an infographic, a carousel, a product mockup, or a studio "
                "cutout of a product",
                # generate_branded_graphic is cross-listed from BRAND. Measured three
                # times, "design our LinkedIn launch graphic" opened GRAPHIC twice and
                # BRAND once - a fair reading either way, since a launch graphic IS a
                # graphic and only the word "our" carries the brand. Rather than tune the
                # wording until one run agrees, the branded tool is reachable from both, so
                # the guard that redirects unbranded calls has somewhere to send them.
                ("generate_social_graphic", "generate_blog_header", "generate_ad_creative",
                 "design_infographic", "design_carousel", "generate_product_mockup",
                 "cutout_product_shot", "generate_branded_graphic",
                 "design_creative", "capture_site",
                 "find_existing_assets"),
            ),
            "VIDEO": (
                "moving pictures - an actual generated clip, the storyboard and shot list "
                "behind one, and the thumbnail that fronts it",
                ("generate_video", "create_video_brief", "optimize_thumbnail",
                 "find_existing_assets"),
            ),
            "REWORK": (
                "changing something that already exists rather than making a new one - "
                "resize it for another platform, edit the image itself, restyle it to a "
                "locked look, spin variations off it, or pour new copy into a saved "
                "template",
                # optimize_thumbnail is cross-listed from VIDEO. Routing found the
                # placement wrong before a founder did: "the YouTube thumbnail needs to be
                # sharper" opened REWORK, which is the correct read - improving something
                # that already exists is rework, whatever it happens to sit in front of.
                ("adapt_asset_to_platforms", "edit_image", "generate_in_style",
                 "generate_creative_variations", "apply_creative_template",
                 "optimize_thumbnail", "find_existing_assets"),
            ),
            "SET": (
                "a whole campaign's creative at once, sized and consistent across every "
                "placement, rather than one asset at a time",
                ("campaign_creative_set", "campaign_creative_package",
                 "find_existing_assets"),
            ),
            "CONCEPT": (
                "visual direction BEFORE anything is finalised - a few different angles to "
                "choose between, so the choice happens before the work rather than after "
                "a stack of finals. direct_creative is the one-call brief: idea, asset "
                "need, direction, composition params. Call it first; everything after it "
                "is executing that brief.",
                # `generate_creative_variations` and `optimize_thumbnail` were cross-listed
                # here and belong in REWORK and VIDEO: spinning variants off a chosen design
                # and sizing a thumbnail are not deciding on a direction.
                ("direct_creative", "generate_creative_concepts", "find_existing_assets"),
            ),
            "TEMPLATE": (
                "reusable layouts for this brand - save, list, apply with new copy. "
                "Not slide decks (Riley).",
                ("save_creative_template", "list_creative_templates",
                 "apply_creative_template"),
            ),
            "LIBRARY": (
                "the asset library and brand rules that keep creative on-brand and reused "
                "- find existing assets, resolve the Director's asset_need in code "
                "(existing → capture_site → CSS visual → AI, never stock), set the "
                "visual identity, and QA a generated file before it ships",
                ("find_existing_assets", "resolve_creative_asset", "set_brand_identity",
                 "capture_brand_from_site", "design_qa"),
            ),
            "REPORT": (
                "reporting on real design output over a period - what was generated, by "
                "type and platform, and what is pending",
                ("design_report", "creative_performance"),
            ),
            "LEARN": (
                "what actually worked and what a competitor's visual is doing - never "
                "invented CTR, never copying their mark",
                ("note_winning_creative", "creative_performance",
                 "analyze_competitor_visual"),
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
                "capture_brand_from_site",
                "Read a company's REAL logo and colour palette off its own website and "
                "keep them. Do this before designing anything for a brand whose logo you "
                "have not got - otherwise every graphic is a guess in the wrong colours.",
                {"url": {"type": "string", "description": "The site to read, e.g. acme.com"}},
                ["url"],
            ),
            tool(
                "generate_branded_graphic",
                "Produce a finished branded graphic: generate the background, then lay the "
                "company's REAL logo and exact headline over it. Use this - not "
                "generate_social_graphic - whenever the piece must carry a brand, because "
                "no image model can draw a logo correctly and this one composites the real "
                "file instead. Needs capture_brand_from_site to have run once for that "
                "brand, or a logo already on file.",
                {
                    "background": {"type": "string",
                                   "description": "The scene to generate behind the type. "
                                                  "Say the palette in hex. No text in it."},
                    "headline": {"type": "string",
                                 "description": "Exact words. Two short lines, separated by "
                                                "a newline, reads best."},
                    "kicker": {"type": "string", "description": "Small label above, e.g. the brand name"},
                    "subline": {"type": "string", "description": "One or two supporting lines"},
                    "accent_hex": {"type": "string", "description": "Brand colour for the second headline line"},
                    "platform": {"type": "string", "description": "linkedin, instagram, twitter"},
                },
                ["background", "headline"],
            ),
            tool(
                "direct_creative",
                "THE FOUNDATION. One call: read the content and return the visual brief "
                "{visual_idea, asset_need, direction, composition_params}. Call this "
                "BEFORE design_creative so the renderer is executing a brief, not "
                "picking a layout from taste. Does not render an image.",
                {
                    "content": {"type": "string",
                                "description": "The post/copy/brief the visual must serve. "
                                               "Headline + supporting lines is enough."},
                    "headline": {"type": "string",
                                 "description": "Exact headline, if already written"},
                    "subline": {"type": "string"},
                    "platform": {"type": "string",
                                 "description": "linkedin, instagram, twitter"},
                },
                ["content"],
            ),
            tool(
                "design_creative",
                "The best-looking branded asset this system can make. Renders the piece as "
                "a real web page - actual fonts, actual layout - so it does not read as AI "
                "art. PREFER THIS over generate_branded_graphic and generate_social_graphic "
                "for anything the brand puts its name on.\n"
                "Leave art_direction OUT unless you mean to override the "
                "director. What each one is, for when you do:\n"
                "  editorial - a statement or announcement. Light ground, black type.\n"
                "  spotlight - one number is the point (7 agents, 40% faster).\n"
                "  product   - there is a real screenshot/UI to show. Best of all.\n"
                "  quote     - one memorable sentence.\n"
                "  grid      - a SET: roster, features, line-up. subline = one item per line.\n"
                "  photo     - a photograph or screenshot carries the whole frame.\n"
                "If the post is about the product and you have no screenshot, run "
                "capture_site first - a real UI is what makes a post look like a company's.",
                {
                    "art_direction": {"type": "string",
                                      "description": "OPTIONAL - leave it out and the "
                                                     "creative director picks it from "
                                                     "the content. Set it only to "
                                                     "override that: editorial | "
                                                     "spotlight | product | quote | "
                                                     "grid | photo. A UI SCREENSHOT "
                                                     "goes to 'product', never 'photo' "
                                                     "- full-bleed, the site's own text "
                                                     "fights yours."},
                    "headline": {"type": "string",
                                 "description": "Exact words. One line per newline; they are "
                                                "NOT re-wrapped."},
                    "subline": {"type": "string",
                                "description": "Supporting lines. For grid, one item per line."},
                    # Kept in the schema so an agent naming it is not an error, but the
                    # company's own name is what renders. See the render call.
                    "kicker": {"type": "string",
                               "description": "Ignored - the brand's real name is used. "
                                              "Put any label you want in eyebrow."},
                    "eyebrow": {"type": "string", "description": "Tiny label above the headline"},
                    "footer": {"type": "string", "description": "Usually the domain"},
                    "screenshot_asset_id": {"type": "string",
                                            "description": "A captured UI to place in the frame"},
                    "backdrop": {"type": "string",
                                 "description": "When there is NO screenshot and the "
                                                "post is not about the UI, describe an "
                                                "abstract picture to generate and sit "
                                                "the type on: a material, a light, a "
                                                "texture. Nothing nameable - no people, "
                                                "no devices, no interface, no writing. "
                                                "Giving this renders the piece as the "
                                                "photo direction. Costs a fraction of a "
                                                "cent, so it is not a decision to agonise "
                                                "over - but a real screenshot beats it "
                                                "whenever the post is about the product."},
                    "platform": {"type": "string", "description": "linkedin, instagram, twitter"},
                    "composition_params": {"type": "object",
                                           "description": "From direct_creative. Spotlight: "
                                                          "figure_scale, figure_align, copy_place, "
                                                          "show_nodes. Photo: text_anchor, overlay, crop."},
                },
                # art_direction is NOT required. It used to be, which quietly cancelled
                # the Director: `args.get("art_direction") or brief.get("direction")`
                # always took the required arg, so every render paid for a brief whose
                # main output was thrown away, and the layout was still chosen from
                # taste before any brief existed. Naming one is an override, not a toll.
                ["headline"],
            ),
            tool(
                "capture_site",
                "Photograph a live web page - our product, a pricing page, a dashboard "
                "- so a creative can show the real thing instead of an invented mockup. "
                "Saves it as an asset; pass that id to design_creative.\n"
                "A page is NOT one picture. The result lists the sections found on it; "
                "calling again with one of those selectors gives a different, equally "
                "real frame - a lifecycle strip, a stats row, a pricing table. Reach for "
                "that before reusing a shot this brand has already posted."
                ,
                {"url": {"type": "string", "description": "Page to capture"},
                 "selector": {"type": "string",
                              "description": "Shoot ONE section rather than the whole "
                                             "viewport. Use a selector from the sections "
                                             "list a previous capture returned - an "
                                             "invented one will not match."}},
                ["url"],
            ),
            tool(
                "generate_video",
                "Generate an ACTUAL short video file (mp4) for a post - not a brief. Use "
                "when the founder asks for a video, a reel or a clip and wants the thing "
                "itself. `reference_asset_id` continues an image you already made, so the "
                "clip and the still look like one piece of work. Costs real money per "
                "clip, so it goes to the founder for approval before it is generated - "
                "say it is waiting on them, never that the video is ready.",
                {
                    "concept": {"type": "string",
                                "description": "What the video shows - camera move, subject, "
                                               "lighting, mood. No on-screen text."},
                    "seconds": {"type": "integer", "description": "1-15, default 5"},
                    "platform": {"type": "string",
                                 "description": "linkedin, instagram_reels, tiktok, youtube_shorts"},
                    "size": {"type": "string", "description": "720p or 480p"},
                    "reference_asset_id": {"type": "string",
                                           "description": "Optional: an image asset to use as "
                                                          "the first frame"},
                },
                ["concept"],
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
                "resolve_creative_asset",
                "Resolve the Director's asset_need against real sources IN THIS ORDER, "
                "in code: existing assets → capture_site sections → CSS visual → AI. "
                "Stock photos are not in the list. Call after direct_creative, before "
                "design_creative. Pass the asset_need object the Director returned.",
                {
                    "asset_need": {"type": "object",
                                   "description": "The asset_need object from direct_creative"},
                    "query": {"type": "string",
                              "description": "Fallback search phrase if asset_need is missing"},
                    "url": {"type": "string",
                            "description": "Site to capture if the library has nothing"},
                    "platform": {"type": "string"},
                },
                [],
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
                "adapt_asset_to_platforms",
                "Magic-resize ONE existing image to the pixel sizes of other platforms "
                "(LinkedIn, Instagram, Story, Twitter, YouTube thumb, blog header). "
                "Fits the real file inside the new frame and pads the rest — it does "
                "not crop headlines off. Use when the founder already has an asset_id "
                "and wants it on more channels. Pass platforms or get the default set "
                "(linkedin, instagram, story, twitter).",
                {
                    "asset_id": {"type": "string",
                                 "description": "Existing creative_assets id to resize"},
                    "platforms": {"type": "array", "items": {"type": "string"},
                                  "description": "linkedin, instagram, instagram_story, "
                                                 "twitter, facebook, youtube_thumbnail, blog_header"},
                },
                ["asset_id"],
            ),
            tool(
                "generate_product_mockup",
                "Put THIS company's product on a device: iPhone, MacBook, browser window, "
                "or packaging. If screenshot_asset_id is given, that UI is what appears on "
                "the screen - do not invent a different product. Otherwise describe the "
                "product from the company profile.",
                {
                    "device": {"type": "string",
                               "description": "iphone, macbook, browser, packaging"},
                    "scene": {"type": "string",
                              "description": "Optional setting (desk, hand, studio). Keep short."},
                    "screenshot_asset_id": {"type": "string",
                                            "description": "Existing asset of the real UI/screenshot"},
                    "platform": {"type": "string",
                                 "description": "Where the mockup will be posted (sets aspect)"},
                    "style": {"type": "string"},
                },
                ["device"],
            ),
            tool(
                "generate_in_style",
                "Generate a NEW image that matches the look of an existing asset - same "
                "palette, type treatment, lighting, composition language. Use when the "
                "founder says 'like the last LinkedIn graphic' and gives that asset_id. "
                "Without a reference this tool must not run.",
                {
                    "reference_asset_id": {"type": "string",
                                           "description": "The asset whose style to lock to"},
                    "concept": {"type": "string",
                                "description": "What the NEW image should show / say"},
                    "platform": {"type": "string"},
                    "text_overlay": {"type": "string",
                                     "description": "Exact on-image words, if any"},
                    "style": {"type": "string"},
                },
                ["reference_asset_id", "concept"],
            ),
            tool(
                "design_infographic",
                "Design a structured infographic (not a photo). Layouts: steps, comparison, "
                "stats, process. Generates one image per beat so Quinn can post as a "
                "carousel or a single square. Headlines come from the brief - do not invent "
                "metrics that are not in the points.",
                {
                    "topic": {"type": "string"},
                    "layout": {"type": "string",
                               "description": "steps | comparison | stats | process"},
                    "points": {"type": "array", "items": {"type": "string"},
                               "description": "The facts/steps to show. Required for honesty."},
                    "platform": {"type": "string",
                                 "description": "instagram (square) or linkedin"},
                    "style": {"type": "string"},
                    "slides_count": {"type": "string",
                                     "description": "How many frames, default 4, max 8"},
                },
                ["topic", "points"],
            ),
            tool(
                "cutout_product_shot",
                "Remove the background from an existing product/photo asset and place the "
                "subject on a clean studio ground. For ads and catalog shots. Needs a real "
                "asset_id - this does not invent a product.",
                {
                    "asset_id": {"type": "string",
                                 "description": "The photo/product image to cut out"},
                    "studio_hex": {"type": "string",
                                   "description": "Backdrop colour, default warm studio #F4F1EA"},
                    "platform": {"type": "string"},
                },
                ["asset_id"],
            ),
            tool(
                "edit_image",
                "Edit an EXISTING asset in place-as-a-new-file: remove an object, change "
                "the background, recolour, crop a subject. Needs asset_id + a concrete "
                "instruction. Does not invent a new scene from scratch - that is "
                "generate_social_graphic. Output is a new asset; the original is kept.",
                {
                    "asset_id": {"type": "string"},
                    "instruction": {"type": "string",
                                    "description": "What to change, e.g. 'navy background, "
                                                   "remove the extra laptop'"},
                    "platform": {"type": "string"},
                    "text_overlay": {"type": "string",
                                     "description": "Exact words to set after the edit, if any"},
                },
                ["asset_id", "instruction"],
            ),
            tool(
                "save_creative_template",
                "Lock a reusable layout for this brand (name, platform, style, background "
                "recipe, optional style-reference asset). Later apply_creative_template "
                "fills new headline/copy. This is not a slide deck.",
                {
                    "name": {"type": "string", "description": "Short id, e.g. launch-linkedin"},
                    "kind": {"type": "string",
                             "description": "social_post | ad | thumbnail | story"},
                    "platform": {"type": "string"},
                    "style": {"type": "string"},
                    "background_prompt": {"type": "string",
                                          "description": "The locked scene, no headline in it"},
                    "reference_asset_id": {"type": "string",
                                           "description": "Optional style-lock source"},
                },
                ["name", "background_prompt"],
            ),
            tool(
                "list_creative_templates",
                "List saved creative templates for this company. Empty list if none.",
                {},
                [],
            ),
            tool(
                "apply_creative_template",
                "Fill a saved template with new copy and generate the image. Name must "
                "already exist (save_creative_template or list first).",
                {
                    "name": {"type": "string"},
                    "headline": {"type": "string", "description": "Exact headline for this fill"},
                    "kicker": {"type": "string"},
                    "subline": {"type": "string"},
                },
                ["name", "headline"],
            ),
            tool(
                "generate_creative_concepts",
                "Propose 3-5 DISTINCT visual concepts (angle, composition, why it fits) "
                "BEFORE generating a stack of finals. Default is a table only. Set "
                "generate_previews true only when the founder asked to see comps.",
                {
                    "brief": {"type": "string", "description": "What the piece has to do"},
                    "platform": {"type": "string"},
                    "count": {"type": "integer", "description": "3-5, default 4"},
                    "generate_previews": {"type": "boolean",
                                          "description": "If true, one preview image per concept (max 3)"},
                },
                ["brief"],
            ),
            tool(
                "generate_creative_variations",
                "2-4 variations of ONE idea: different crop, colour emphasis, or headline "
                "treatment. Prefer an existing asset_id as the base. Not a full campaign set.",
                {
                    "concept": {"type": "string"},
                    "asset_id": {"type": "string",
                                 "description": "Base image to vary. Strongly preferred."},
                    "count": {"type": "integer", "description": "2-4, default 3"},
                    "platform": {"type": "string"},
                    "style": {"type": "string"},
                    "text_overlay": {"type": "string"},
                },
                [],
            ),
            tool(
                "optimize_thumbnail",
                "YouTube or LinkedIn thumbnail variants built for stop-scroll: high contrast, "
                "one big exact headline, face/product large if relevant. Not a slide deck. "
                "2 variants unless asked for 3.",
                {
                    "headline": {"type": "string", "description": "Exact words on the thumb"},
                    "platform": {"type": "string",
                                 "description": "youtube_thumbnail or linkedin"},
                    "subject": {"type": "string",
                                "description": "What the image shows besides the words"},
                    "variations": {"type": "integer", "description": "2 or 3, default 2"},
                    "reference_asset_id": {"type": "string"},
                },
                ["headline"],
            ),
            tool(
                "campaign_creative_package",
                "One campaign, one visual system, the full organic+ads stills pack: "
                "LinkedIn, Instagram, Story, a 1:1 ad, a YouTube thumb. Optional iPhone "
                "mockup. Not slides (Riley). Reports exactly which slots generated.",
                {
                    "campaign": {"type": "string"},
                    "message": {"type": "string", "description": "Core message / headline"},
                    "style": {"type": "string"},
                    "include_mockup": {"type": "boolean"},
                },
                ["campaign", "message"],
            ),
            tool(
                "note_winning_creative",
                "Record that an asset actually performed (founder says so, or a real "
                "metric they paste). Stored so future concepts bias toward what worked. "
                "Do not invent a CTR.",
                {
                    "asset_id": {"type": "string"},
                    "why": {"type": "string",
                            "description": "What worked - contrast, face, offer, etc."},
                    "metric": {"type": "string",
                               "description": "Optional real number the founder gave"},
                },
                ["asset_id", "why"],
            ),
            tool(
                "creative_performance",
                "Internal creative signals only: reuse counts, recorded winners. Live "
                "likes/CTR are Quinn or Logan's data - this tool says so instead of filling zeros.",
                {"days": {"type": "integer"}},
                [],
            ),
            tool(
                "analyze_competitor_visual",
                "Read a competitor image (URL or our saved asset) and extract layout "
                "lessons: hierarchy, colour, what we can learn. Never copy their logo, "
                "product, or slogan. Not a presentation deck.",
                {
                    "image_url": {"type": "string"},
                    "asset_id": {"type": "string",
                                 "description": "If we already saved their screenshot"},
                    "competitor": {"type": "string", "description": "Name, if known"},
                },
                [],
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
            "generate_video": self._generate_video,
            "direct_creative": self._direct_creative,
            "design_creative": self._design_creative,
            "capture_site": self._capture_site,
            "capture_brand_from_site": self._capture_brand_from_site,
            "generate_branded_graphic": self._generate_branded_graphic,
            "generate_ad_creative": self._generate_ad_creative,
            "resolve_creative_asset": self._resolve_creative_asset,
            "find_existing_assets": self._find_existing_assets,
            "set_brand_identity": self._set_brand_identity,
            "design_qa": self._design_qa,
            "campaign_creative_set": self._campaign_creative_set,
            "adapt_asset_to_platforms": self._adapt_asset_to_platforms,
            "generate_product_mockup": self._generate_product_mockup,
            "generate_in_style": self._generate_in_style,
            "design_infographic": self._design_infographic,
            "cutout_product_shot": self._cutout_product_shot,
            "edit_image": self._edit_image,
            "save_creative_template": self._save_creative_template,
            "list_creative_templates": self._list_creative_templates,
            "apply_creative_template": self._apply_creative_template,
            "generate_creative_concepts": self._generate_creative_concepts,
            "generate_creative_variations": self._generate_creative_variations,
            "optimize_thumbnail": self._optimize_thumbnail,
            "campaign_creative_package": self._campaign_creative_package,
            "note_winning_creative": self._note_winning_creative,
            "creative_performance": self._creative_performance,
            "analyze_competitor_visual": self._analyze_competitor_visual,
            "design_report": self._design_report,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Tool implementations ───────────────────────────────────────────────────

    #: Tools that produce an image and cannot composite a logo onto it.
    _UNBRANDED_IMAGE_TOOLS = (
        "generate_social_graphic", "generate_ad_creative", "generate_blog_header",
        "design_carousel", "campaign_creative_set",
    )

    def _before_dispatch(self, name: str, args: dict):
        """A brand with a logo on file does not get an unbranded graphic.

        Measured: with Agentra's real logo and palette already captured, asked for "our
        first LinkedIn post graphic" Jordan reached for `generate_social_graphic` - the
        generic path - and produced a render with no mark on it at all. The brief asks for
        the branded tool; the brief is not where this gets decided, because a request is
        something a model can read past. A guard is not.

        Refused ONCE, so a deliberately unbranded piece - a background plate, a texture, a
        thumbnail a logo would spoil - is still reachable on the second call.
        """
        # EVERY unbranded image path, not the two I happened to think of first. Named as a
        # pair, the guard was walked straight around: bounced off generate_social_graphic,
        # Jordan produced the same unbranded render through generate_blog_header instead.
        # The rule is about what a tool CAN carry, so it covers everything that makes an
        # image and cannot place a logo.
        # THE ESCAPE HAS TO BE ASKED FOR, not obtained by repeating. A refuse-once guard
        # let the second identical call straight through, so Jordan called
        # generate_social_graphic twice and shipped the unbranded render anyway - the same
        # loophole the generic-approval guard had. An unbranded plate is a real thing to
        # want; saying so is one argument, and that is a far smaller cost than every brand
        # asset going out with no mark on it.
        if (name in self._UNBRANDED_IMAGE_TOOLS
                and self._brand_logo_path()
                and not args.get("unbranded")):
            # One hop, not branded-graphic-then-renderer. Two defers is how a
            # LinkedIn ask still landed as an unbranded Gemini plate in the
            # images section: Jordan spent the turn bouncing and then shipped
            # the tool that paints words into pixels.
            try:
                from app.services.content.html_render import renderer_available
                have_renderer = renderer_available()
            except Exception:
                have_renderer = False
            if have_renderer:
                return (
                    {"not_yet": True, "use_instead": "design_creative",
                     "instruction": (
                         "Nothing was generated. Logo is on file and the HTML renderer "
                         "is up. Call design_creative RIGHT NOW with the exact headline "
                         "and art_direction (editorial / quote / spotlight / product / "
                         "grid / photo). Do not generate an image with text in the model.")},
                    {"type": "note", "tool": name, "deferred": True})
            return (
                {"not_yet": True, "use_instead": "generate_branded_graphic",
                 "instruction": (
                     "Nothing was generated. This company's real logo and palette are on "
                     "file, and this tool cannot put either on the image - it would come "
                     "back unbranded, or wearing a mark the model invented. Use "
                     "generate_branded_graphic RIGHT NOW: give it the background scene "
                     "(their hex colours, no text in it) and the exact headline; the real "
                     "logo goes on afterwards. Nothing is missing - do not ask the founder "
                     "for a logo or a palette, both are already captured. If you genuinely "
                     "want an unbranded plate - a texture, a background with no mark on "
                     "it - call this tool again with unbranded=true and it will run.")},
                {"type": "note", "tool": name, "deferred": True})
        # AND THE OLD BRANDED PATH GIVES WAY TO THE RENDERER. `generate_branded_graphic`
        # composites a real logo and measured type with PIL and was a real step forward -
        # but it cannot set a rule tight under a word, bleed a number off the frame, or
        # clip a screenshot into a device, and those are the differences between a designed
        # asset and a template. Told in the brief to prefer the renderer, Jordan called the
        # PIL path anyway: a preference is something a model reads past.
        if (name == "generate_branded_graphic"
                and not args.get("no_renderer")):
            try:
                from app.services.content.html_render import renderer_available
                have_renderer = renderer_available()
            except Exception:
                have_renderer = False
            if have_renderer:
                return (
                    {"not_yet": True, "use_instead": "design_creative",
                     "instruction": (
                         "Nothing was generated. The HTML renderer is available on this "
                         "machine, and it produces a markedly better asset than this tool "
                         "can - real fonts, real layout, and directions that do not all "
                         "look alike. Call design_creative instead: pick art_direction from "
                         "what the post IS (a number -> spotlight, a screenshot -> product, "
                         "one sentence -> quote, a list -> grid, a statement -> editorial) "
                         "and pass the same headline. If you specifically need the simple "
                         "PIL composite, call this again with no_renderer=true.")},
                    {"type": "note", "tool": name, "deferred": True})

        return super()._before_dispatch(name, args)

    _BRAND_LOGO_MEMO = "brand_logo_path"

    def _brand_logo_path(self) -> str | None:
        """The logo file for this company, if one has ever been captured."""
        from pathlib import Path as _P
        try:
            from app.services.content.asset_generation_service import _STORAGE_ROOT
            p = _STORAGE_ROOT / self.company_id / "brand" / "logo.png"
            return str(p) if _P(p).exists() else None
        except Exception as e:
            log.debug(f"logo lookup failed: {e}")
            return None

    def _store_captured_palette(self, url: str, palette: list,
                                voice: list | None = None) -> None:
        """Write a captured palette into the brand memory every generator already reads.

        Captured but not stored, the colours lived only in this tool's return value - so on
        the next turn Jordan had the real logo and invented the colours to go with it,
        briefing #0A74DA and #00C1D4 for a brand whose site is violet. This puts them in the
        same place `set_brand_identity` writes to, which is where the design prompts look.
        """
        if not palette and not voice:
            return
        import json as _json
        identity = {
            "colors": [{"name": "", "hex": c, "use": ""} for c in palette],
            "typography": [],
            "logo_rules": (f"Real logo on file, captured from {url}. Composite the file - "
                           f"never let a model draw it."),
            "imagery_style": "",
        }
        # THE WORDS TRAVEL WITH THE COLOURS. Captured and dropped, they changed nothing:
        # with the logo and palette on file, a post for an on-chain agent marketplace still
        # came back saying "AI-Powered Operations". A model writes the genre it recognises
        # unless the company's own nouns are in front of it, and this memory is what every
        # generator reads before it writes.
        identity["voice"] = list(voice or [])[:10]
        summary = f"Brand visual identity - colours: {', '.join(palette)} (read from {url})"
        if voice:
            summary += ("\nHOW THIS COMPANY DESCRIBES ITSELF - use these words, do not "
                        "invent a generic software line:\n"
                        + "\n".join(f"- {line}" for line in voice[:8]))
        try:
            for r in self._memory.get_by_type(self.company_id, self._BRAND_TYPE, limit=10):
                if r.get("id") and hasattr(self._memory, "delete"):
                    self._memory.delete(r["id"])
            self._memory.save(self.company_id, self._BRAND_TYPE,
                              title="Brand visual identity",
                              content=summary + "\n" + _json.dumps(identity),
                              source="creative_designer", permanent=True)
        except Exception as e:
            log.warning(f"captured palette could not be stored: {e}")

    def _capture_brand_from_site(self, args: dict):
        """Take the logo and palette off the company's own site."""
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("capture_brand_from_site", "which site? give me the URL")
        out = self._assets.fetch_brand_from_site(self.company_id, url)
        if not out.get("success"):
            return self._err("capture_brand_from_site", str(out.get("error"))[:200])
        palette = out.get("palette") or []
        voice = out.get("voice") or []
        self._store_captured_palette(url, palette, voice)
        rows = ([["logo", out.get("logo_source") or "-"]]
                + [["colour", c] for c in palette]
                + [["their words", v[:70]] for v in voice[:5]])
        self._publish_table(f"Brand captured - {url}", ["what", "value"], rows)
        return (
            {"success": True, "site": out.get("site"), "palette": palette,
             "logo_saved": bool(out.get("logo_path")),
             "voice": voice[:8],
             "instruction": (
                 "Say what was found - the logo, the palette in hex, and how many of "
                 "their own sentences were captured. All of it came off their site, so "
                 "use it exactly: their colours, and THEIR WORDS for what they do. Do "
                 "not describe a colour scheme or a positioning line of your own. "
                 "design_creative can now put the real mark on a design.")},
            {"type": "brand_captured", "colors": len(palette), "agent": self.ROLE})

    def _generate_branded_graphic(self, args: dict):
        """Generate a background, then composite the real logo and exact type over it.

        Split in two on purpose. The model is good at a scene and hopeless at a logo: asked
        to render one it produces something the right shape and the wrong everything else.
        So the scene is generated with NO text at all, and the mark and the words - which
        have to be exactly right - are placed by code that can measure them.
        """
        background = (args.get("background") or "").strip()
        headline = (args.get("headline") or "").strip()
        if not background or not headline:
            return self._err("generate_branded_graphic",
                             "I need the background scene and the exact headline")

        logo = self._brand_logo_path()
        if not logo:
            return self._err(
                "generate_branded_graphic",
                "No logo on file for this company. Run capture_brand_from_site with their "
                "website first - a generated logo is always wrong, so this will not "
                "improvise one.")

        platform = (args.get("platform") or "linkedin").strip()
        _, ratio = _PLATFORM_DIMS.get(platform, _PLATFORM_DIMS["general"])
        bg = self._assets.generate_image(
            self.company_id,
            prompt=background,
            platform=platform, style="dark", aspect_ratio=ratio,
            agent_role=self.ROLE, department_id=self._dept_id,
            tags=["branded-background"],
            text_in_image=None,      # the words go on afterwards, sharp and correct
        )
        if not bg.get("success"):
            return self._err("generate_branded_graphic",
                             f"background failed: {str(bg.get('error'))[:160]}")

        out = self._assets.compose_branded_image(
            self.company_id,
            background_path=bg.get("file_path"),
            logo_path=logo,
            kicker=(args.get("kicker") or "").strip(),
            headline=headline,
            subline=(args.get("subline") or "").strip(),
            accent_hex=(args.get("accent_hex") or "#ffffff").strip(),
            agent_role=self.ROLE, department_id=self._dept_id,
        )
        if not out.get("success"):
            return self._err("generate_branded_graphic", str(out.get("error"))[:200])
        self._record_asset(asset_id=out["asset_id"], platform=platform, prompt=headline)
        return (
            {"success": True, "asset_id": out.get("asset_id"),
             "file_path": out.get("file_path"),
             "size": f"{out.get('width')}x{out.get('height')}",
             "logo_used": out.get("logo_used"),
             "instruction": (
                 "The graphic is generated and stored, with the real logo on it. Say what "
                 "it shows and what the headline reads. Do not claim it was posted.")},
            {"type": "branded_graphic", "asset_id": out.get("asset_id"), "agent": self.ROLE})

    def _brand_palette(self) -> list[str]:
        """The brand's hexes, from the identity capture_brand_from_site stored."""
        ident = self._load_brand_identity() or {}
        return [c.get("hex") for c in (ident.get("colors") or [])
                if isinstance(c, dict) and c.get("hex")]

    def _capture_site(self, args: dict):
        """Photograph a live page so a creative can show the real product."""
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("capture_site", "which page? give me the URL")
        if not url.startswith("http"):
            url = "https://" + url
        import uuid as _uuid
        from app.services.content.asset_generation_service import _STORAGE_ROOT
        asset_id = str(_uuid.uuid4())
        dest = _STORAGE_ROOT / self.company_id / f"{asset_id}.png"
        sel = (args.get("selector") or "").strip() or None
        out = self._assets.capture_site(url, dest, selector=sel)
        if not out.get("success"):
            return self._err("capture_site", str(out.get("error"))[:260])
        self._assets._save_to_db(
            asset_id=asset_id, company_id=self.company_id, asset_type="image",
            prompt=f"screenshot of {url}" + (f" [{sel}]" if sel else ""),
            full_prompt="site capture " + url + " " + (sel or "full viewport"),
            platform="web", style="screenshot", dimensions="2880x1800",
            file_path=str(dest), agent_role=self.ROLE, department_id=self._dept_id,
            tags=["screenshot", "site"],
        )
        self._record_asset(asset_id=asset_id, platform="web", prompt=f"screenshot {url}")
        return (
            {"success": True, "asset_id": asset_id, "url": url, "file_path": str(dest),
             "captured": sel or "whole viewport",
             # The menu travels back with the shot. Without it, the only picture an
             # agent knows how to take is the top of the home page - which is how every
             # product post ended up carrying the same frame.
             "sections_on_this_page": out.get("sections") or [],
             "instruction": ("Captured and stored. Pass this asset_id to design_creative "
                             "as screenshot_asset_id, with art_direction 'product' or "
                             "'photo'.\n"
                             "If this brand has already posted this frame, capture again "
                             "with one of the selectors listed above instead - same site, "
                             "a different true picture.")},
            {"type": "site_captured", "asset_id": asset_id, "agent": self.ROLE})

    def _line_reads_generic(self, line: str, *, role: str,
                            above: str = "") -> str | None:
        """Why this one line is filler, or None if it stands up.

        `role` is only there so the reason reads naturally when it reaches the agent.
        """
        said = (self._load_brand_identity() or {}).get("voice") or []
        flat = (line or "").replace("\n", " ").strip()
        if not said or not flat:
            return None
        try:
            out = self.llm_json(
                f"You are reviewing the {role} of a marketing graphic before it is set.\n\n"
                # The supporting line is written as a CONTINUATION of the headline,
                # so on its own it reads like a fragment and gets failed for being
                # one - "each with a contract id, an endpoint and a price" is
                # concrete, and was rejected the moment it was shown without the
                # sentence it finishes. Context restores the reading; the verdict
                # still covers one line only.
                + (f'THE LINE ABOVE IT, context only - do NOT judge it: "{above}"\n'
                   if above else "")
                + f'{role.upper()}, the line to judge: "{flat}"\n\n'
                "HOW THE COMPANY DESCRIBES ITSELF, in its own words:\n"
                + "\n".join(f"- {s}" for s in said[:8])
                # ASK FOR CONCRETENESS, NOT UNIQUENESS. An earlier version asked whether the
                # line could sit on another company's post with the name swapped, and failed
                # everything - including the company's own tagline, which is the copy it was
                # meant to protect. Almost any good line survives a name swap.
                + "\n\nDoes this line name anything CONCRETE - a thing they build, a "
                  "mechanism, who it is for, a number, an outcome - drawn from the "
                  "description above? A line built from their own vocabulary passes, "
                  "including a short brand line, a promise, or a tagline.\n"
                  "Answer generic=true ONLY when it is category words and nothing else: "
                  "the company name plus an announcement, or abstractions like operations, "
                  "solutions, efficiency, transformation, innovation, empowering teams - "
                  "with no noun a reader could point at. A concrete noun counts "
                  "even when it is technical, small, or ordinary.\n"
                  "Be reluctant to fail a line. When in doubt, pass it.\n"
                  'Return JSON: {"generic": true|false, "why": "one short sentence"}',
                max_tokens=200,
            )
        except Exception as e:
            log.debug(f"copy judge unavailable: {e}")
            return None
        if not isinstance(out, dict) or not out.get("generic"):
            return None
        return str(out.get("why") or f"the {role} is category words only")[:200]

    def _copy_reads_generic(self, headline: str, subline: str = "") -> dict | None:
        """Either line failing is a failure. Asked separately - see `_line_reads_generic`."""
        said = (self._load_brand_identity() or {}).get("voice") or []
        if not said:
            return None
        for text, role in ((headline, "headline"), (subline, "supporting line")):
            why = self._line_reads_generic(
                text, role=role, above=headline if role != "headline" else "")
            if why:
                return {"why": why, "their_words": said, "offending": role}
        return None

    def _creative_brief(self, args: dict) -> dict:
        """The Director step. One brief, always the contract shape.

        Pulled out so design_creative can call it without a second tool round-trip -
        a preference the model will skip, a function it cannot.
        """
        from app.services.content.creative_director import direct

        parts = [
            (args.get("content") or "").strip(),
            (args.get("headline") or "").strip(),
            (args.get("subline") or "").strip(),
        ]
        content = "\n".join(p for p in parts if p)
        voice = []
        try:
            voice = list((self._load_brand_identity() or {}).get("voice") or [])
        except Exception:
            voice = []
        site = ""
        try:
            site = (self._company_website() or "").strip()
        except Exception:
            site = ""
        # WHAT THE FOUNDER ACTUALLY SAID. The brief was built from the headline and
        # subline alone, so a request like "a real picture behind the words, not a flat
        # colour" was thrown away before the one component whose job is the picture ever
        # saw it. `_task` is the founder's own turn, set by run().
        return direct(
            content,
            brand_voice=voice,
            palette=self._brand_palette(),
            site_url=site,
            platform=(args.get("platform") or "").strip(),
            request=(args.get("request") or getattr(self, "_task", "") or "").strip(),
            llm_json=self.llm_json,
        )

    def _direct_creative(self, args: dict):
        """The foundation call. Returns the brief; does not render."""
        content = (args.get("content") or args.get("headline") or "").strip()
        if not content:
            return self._err("direct_creative",
                             "give me the content the visual has to serve")
        brief = self._creative_brief(args)
        return (
            {"success": True, **brief,
             "instruction": (
                 "This is the visual brief, not the image. Next: resolve asset_need "
                 "(existing assets → capture_site sections → CSS visual → AI, in that "
                 "order, in code). Then design_creative with this direction and "
                 "composition_params. Do not pick a stock photo.")},
            {"type": "creative_directed", "direction": brief.get("direction"),
             "agent": self.ROLE},
        )

    def _css_visual_bytes(self, *, style: str, width: int, height: int) -> bytes | None:
        """A designed ground from the brand palette. No model, no stock, no cost."""
        try:
            from io import BytesIO
            from app.services.content.brand_canvas import GROUNDS, make_ground
        except Exception as e:
            log.debug(f"css visual unavailable: {e}")
            return None
        kind = style if style in GROUNDS else "gradient"
        try:
            img = make_ground((width, height), self._brand_palette(), style=kind)
            buf = BytesIO()
            img.convert("RGB").save(buf, format="PNG")
            return buf.getvalue()
        except Exception as e:
            log.warning(f"css visual failed: {e}")
            return None

    def _resolve_need(self, need: dict, *, width: int = 1200, height: int = 628,
                      platform: str = "linkedin", only: str = "") -> dict:
        """Walk existing → capture_site → CSS visual → AI. Stock is not a source."""
        from app.services.content.asset_resolver import resolve_asset

        site = str(need.get("url") or "").strip()
        try:
            site = site or (self._company_website() or "").strip()
        except Exception:
            pass

        def find_existing(query: str):
            # SOURCE MATERIAL ONLY. find_assets matches on the prompt text, and every
            # finished creative is stored with its headline as the prompt - so the second
            # post about agents pulled the FIRST POSTER in as its background, type and
            # all. Worse, a render the QA loop rejected stays in the library and was just
            # as eligible. These tags are the things a frame can be built FROM; an
            # art-direction render is a thing already built, and never an ingredient.
            if not (query or "").strip():
                return []
            return self._assets.find_assets(
                self.company_id, query=query,
                tags=["screenshot", "site", "css-visual", "backdrop", "ai-backdrop"],
                limit=20) or []

        def capture_site(*, url: str, selector: str | None):
            if not url:
                return None
            if not url.startswith("http"):
                url = "https://" + url
            import uuid as _uuid
            from app.services.content.asset_generation_service import _STORAGE_ROOT
            asset_id = str(_uuid.uuid4())
            dest = _STORAGE_ROOT / self.company_id / f"{asset_id}.png"
            out = self._assets.capture_site(url, dest, selector=selector)
            if not out.get("success"):
                return None
            self._assets._save_to_db(
                asset_id=asset_id, company_id=self.company_id, asset_type="image",
                prompt=f"screenshot of {url}" + (f" [{selector}]" if selector else ""),
                full_prompt="site capture " + url,
                platform="web", style="screenshot", dimensions=f"{width}x{height}",
                file_path=str(dest), agent_role=self.ROLE, department_id=self._dept_id,
                tags=["screenshot", "site", "resolved"],
            )
            return {"success": True, "asset_id": asset_id, "file_path": str(dest),
                    "path": str(dest), "sections": out.get("sections") or [],
                    "selector": selector}

        def make_css(*, style: str, width: int, height: int, palette):
            raw = self._css_visual_bytes(style=style, width=width, height=height)
            if not raw:
                return None
            saved = self._assets.persist_image_bytes(
                self.company_id, raw,
                prompt=f"css visual / {style}",
                platform=platform, style=f"css-{style}",
                dimensions=f"{width}x{height}",
                agent_role=self.ROLE, department_id=self._dept_id,
                tags=["css-visual", style, "resolved"],
            )
            return saved if saved.get("success") else None

        def generate_ai(*, prompt: str, width: int, height: int):
            if not prompt:
                return None
            hexes = [c for c in (self._brand_palette() or []) if str(c).startswith("#")][:3]
            gen = self._assets.generate_image(
                self.company_id,
                prompt=(
                    f"Abstract {prompt}. Photographic material study, no subject: "
                    "no people, no objects that can be named, no devices, no interface, "
                    "no writing or symbols anywhere in the frame.\n"
                    + (f"Colour is drawn from {', '.join(hexes)}. " if hexes else "")
                    + "Broad shapes, deep shadow, one source of light."
                ),
                platform=platform, style="minimal",
                dimensions=f"{width}x{height}",
                agent_role=self.ROLE, department_id=self._dept_id,
                tags=["resolved", "ai-backdrop"], text_in_image=None,
            )
            return gen if gen.get("success") else None

        return resolve_asset(
            need,
            find_existing=find_existing,
            capture_site=capture_site,
            make_css=make_css,
            generate_ai=generate_ai,
            site_url=site,
            width=width, height=height,
            palette=self._brand_palette(),
            only=only,
        )

    def _resolve_creative_asset(self, args: dict):
        need = args.get("asset_need")
        if not isinstance(need, dict):
            need = {
                "kind": "existing",
                "query": str(args.get("query") or "").strip(),
                "url": str(args.get("url") or "").strip(),
                "section_hint": "",
                "css_style": "gradient",
                "ai_prompt": "",
            }
        platform = (args.get("platform") or "linkedin").strip()
        dims, _ = _PLATFORM_DIMS.get(platform, _PLATFORM_DIMS["general"])
        try:
            w, h = (int(v) for v in str(dims).lower().split("x"))
        except Exception:
            w, h = 1200, 628
        got = self._resolve_need(need, width=w, height=h, platform=platform)
        if got.get("path") or got.get("source") == "none":
            if got.get("path"):
                self._record_asset(
                    asset_id=str(got.get("asset_id") or ""),
                    platform=platform,
                    prompt=f"resolved via {got.get('source')}",
                )
            return (
                {"success": True, **got,
                 "instruction": (
                     f"Resolved from {got.get('source')}. Sources tried, in order: "
                     + " → ".join(got.get("tried") or [])
                     + ". Stock was not a source. Pass path/asset_id to design_creative "
                       "as screenshot_asset_id.")},
                {"type": "asset_resolved", "source": got.get("source"),
                 "agent": self.ROLE},
            )
        return self._err(
            "resolve_creative_asset",
            "nothing resolved: library empty, capture missed, CSS visual failed, "
            "and AI did not run. Stock is not a fallback.",
        )

    def _design_creative(self, args: dict):
        """Render a branded asset as a web page - the path that stops it looking generated.

        Everything that matters is placed rather than prompted: the mark is the real file,
        the words are the exact words, and the arrangement belongs to the direction. A model
        is asked for a photograph or for nothing at all.
        """
        headline = (args.get("headline") or "").strip()
        if not headline:
            return self._err("design_creative", "give me the exact headline")

        logo = self._brand_logo_path()
        if not logo:
            return self._err(
                "design_creative",
                "No logo on file for this company. Run capture_brand_from_site with their "
                "website first - a drawn logo is always wrong, so this will not improvise "
                "one.")

        verdict = self._copy_reads_generic(
            headline, (args.get("subline") or "").strip())
        if verdict and not getattr(self, "_told_to_ground_headline", False):
            self._told_to_ground_headline = True
            return (
                {"not_yet": True,
                 "why": verdict.get("why", ""),
                 "their_words": verdict.get("their_words", [])[:8],
                 # Name the line that actually failed. The judge covers both lines now,
                 # and sending an agent to rewrite the headline when the supporting line
                 # is what broke costs a turn and fixes nothing.
                 "rewrite": verdict.get("offending", "headline"),
                 "instruction": (
                     "Nothing was rendered. The "
                     + verdict.get("offending", "headline")
                     + " is the problem: "
                     + verdict.get("why", "it reads as filler")
                     + "\nTheir own sentences are above. Take the nouns out of them - "
                       "what they build, who it is for, what it actually does - and "
                       "write THAT line from those. Leave the other line alone if it is fine.\n"
                       "Then call this again. If the line genuinely belongs outside "
                       "their language, call again and it will render.")},
                {"type": "note", "tool": "design_creative", "deferred": True})

        # THE DIRECTOR COSTS A CALL, SO IT RUNS ONLY ONCE THE PIECE WILL EXIST. Briefing
        # above the copy gate meant every rejected headline paid for a brief that was
        # thrown away, and the rewrite paid for it again. Nothing before this point needs
        # a direction, so nothing before this point asks for one.
        brief = self._creative_brief({
            "content": (args.get("content") or "").strip() or headline,
            "headline": headline,
            "subline": (args.get("subline") or "").strip(),
            "platform": (args.get("platform") or "").strip(),
        })
        direction = (args.get("art_direction") or brief.get("direction")
                     or "editorial").strip().lower()
        # ENFORCE ON THE VALUE THAT IS ACTUALLY USED. normalize_brief already moves a
        # pictureless direction aside when the founder asked for a picture - and it made
        # no difference, because the tool arg wins on the line above and Jordan had
        # passed "editorial". A rule that binds the brief and not the render binds
        # nothing. The founder's own instruction outranks the agent's argument.
        if (brief.get("asset_need") or {}).get("founder_asked") in (
                "picture", "generated_picture") and direction not in DIRECTIONS_WITH_PICTURE:
            direction = "photo"
        params = args.get("composition_params")
        if not isinstance(params, dict):
            params = brief.get("composition_params") or {}

        shot_path = None
        ref = (args.get("screenshot_asset_id") or "").strip()
        if ref:
            _rec, path, err = self._source_asset(ref)
            if err:
                return self._err("design_creative", err)
            shot_path = str(path)

        platform = (args.get("platform") or "linkedin").strip()
        dims, _ratio = _PLATFORM_DIMS.get(platform, _PLATFORM_DIMS["general"])
        try:
            w, h = (int(v) for v in str(dims).lower().split("x"))
        except Exception:
            w, h = 1200, 628

        # A PICTURE WHEN THERE IS NO SCREENSHOT. Until now the only image this
        # renderer could hold was a capture of a live page, so any post that was not
        # about the UI - a milestone, a hire, a point of view - fell back to type on a
        # gradient, and every one of them looked like the last. The generator was wired
        # up the whole time and simply could not be reached from here.
        #
        # It is asked for MATERIAL, never for a subject. An abstract surface under a
        # scrim with real type over it reads as art direction; a depicted object reads as
        # AI art, which is the thing being avoided. Their own site does exactly this.
        backdrop = (args.get("backdrop") or "").strip()
        if backdrop and not shot_path:
            direction = "photo"
            hexes = [c for c in (self._brand_palette() or []) if str(c).startswith("#")][:3]
            gen = self._assets.generate_image(
                self.company_id,
                prompt=(
                    f"Abstract {backdrop}. Photographic material study, no subject: "
                    "no people, no objects that can be named, no devices, no interface, "
                    "no writing or symbols anywhere in the frame.\n"
                    + (f"Colour is drawn from {', '.join(hexes)}. " if hexes else "")
                    + "It will sit behind headline type under a dark veil, so it must read "
                      "in one glance: broad shapes, deep shadow, one source of light, and "
                      "no fine detail to compete with words. Leave the lower half quiet."
                ),
                platform=platform, style="minimal",
                dimensions=f"{w}x{h}",
                agent_role=self.ROLE, department_id=self._dept_id,
                tags=["backdrop", "generated"], text_in_image=None,
            )
            if not gen.get("success"):
                return self._err(
                    "design_creative",
                    "the backdrop could not be generated: "
                    + str(gen.get("error"))[:180]
                    + " - capture a real page instead, or drop backdrop and this renders "
                      "on the brand gradient.")
            shot_path = gen.get("file_path")
            resolved_source = "ai"
        # The BRIEF is clamped for this too, but the direction actually rendered can
        # differ from the one briefed - a founder naming art_direction overrides it
        # after the fact. So the final direction, not the brief, decides.
        elif not shot_path and direction in DIRECTIONS_WITH_PICTURE:
            need = brief.get("asset_need") or {}
            resolved = self._resolve_need(
                need, width=w, height=h, platform=platform,
                # Told to make it, make it - do not go shopping first.
                only="ai" if need.get("founder_asked") == "generated_picture" else "")
            shot_path = resolved.get("path")
            resolved_source = resolved.get("source") or "none"
        elif not shot_path:
            resolved_source = "not needed - this direction is type on a ground"
        else:
            resolved_source = "provided"

        photo_treatment = None
        if direction == "photo" and shot_path:
            from app.services.content.art_directions import analyze_photo
            photo_treatment = analyze_photo(shot_path)

        def render_once(hint):
            p = self._apply_qa_fix(params, hint) if hint else dict(params or {})
            return self._assets.render_art_direction(
                self.company_id, direction=direction, width=w, height=h,
                palette=self._brand_palette(), logo_path=logo, screenshot_path=shot_path,
                # THE KICKER IS THE BRAND'S NAME, AND THAT IS A FACT ON FILE, NOT
                # SOMETHING TO WRITE. Left to the agent it came back "YOURCOMPANY" -
                # a placeholder set beside the real logo, on an asset meant to ship.
                # Any small label the piece wants is what `eyebrow` is for.
                kicker=(self._company_name() or args.get("kicker") or "").strip(),
                headline=headline, subline=(args.get("subline") or "").strip(),
                footer=(args.get("footer") or "").strip(),
                eyebrow=(args.get("eyebrow") or "").strip(),
                composition_params=p,
                photo_treatment=photo_treatment,
                agent_role=self.ROLE, department_id=self._dept_id,
            )

        last_path = {"p": ""}

        def inspect(asset_id, platform=""):
            return self._inspect_design(
                asset_id or "",
                file_path=last_path["p"],
                intended_platform=platform,
            )

        def render_and_remember(hint):
            result = render_once(hint)
            last_path["p"] = result.get("file_path") or ""
            return result

        loop = self._qa_rerender_loop(
            render_once=render_and_remember,
            inspect=inspect,
            platform=platform,
        )
        out = loop["out"]
        if not out.get("success"):
            return self._err("design_creative", str(out.get("error"))[:220])
        self._record_asset(asset_id=out["asset_id"], platform=platform, prompt=headline)
        qa = loop.get("qa") or {}
        return (
            {"success": True, "asset_id": out.get("asset_id"),
             "art_direction": out.get("direction"), "file_path": out.get("file_path"),
             "size": f"{out.get('width')}x{out.get('height')}",
             "screenshot_used": out.get("screenshot_used"),
             "visual_idea": brief.get("visual_idea"),
             "composition_params": params,
             "asset_source": resolved_source,
             "qa_pass": qa.get("pass"),
             "qa_rerendered": loop.get("rerendered"),
             "instruction": ("Rendered and stored, with the real logo and the exact "
                             "headline. Say which direction it uses and what it reads. "
                             + ("QA failed once; the second render is what shipped."
                                if loop.get("rerendered") else "QA passed; it can ship.")
                             + " Do not claim it was posted.")},
            {"type": "creative_designed", "asset_id": out.get("asset_id"),
             "direction": out.get("direction"), "agent": self.ROLE})

    def _generate_video(self, args: dict):
        """Queue a real video for the founder's approval, then generate it on approval.

        Two things are deliberate here. It refuses BEFORE spending rather than after, so a
        declined clip costs nothing. And it never reports the video as ready while it is
        queued - the whole class of bug fixed across this codebase today was a reply that
        said "done" about work that was waiting.
        """
        concept = (args.get("concept") or "").strip()
        if not concept:
            return self._err("generate_video", "say what the video should show")
        if not self._assets.video_available():
            return self._err(
                "generate_video",
                "No video provider is configured (ZEROG_API_KEY). Offer the storyboard "
                "from create_video_brief instead, and say plainly that no clip can be "
                "produced yet.")

        seconds = max(1, min(int(args.get("seconds") or 5), 15))
        size = (args.get("size") or "720p").strip()
        platform = (args.get("platform") or "general").strip()
        ref_id = (args.get("reference_asset_id") or "").strip()

        # Approved already? Then this call is the execution half.
        approved = bool(args.get("_approved"))
        if not approved:
            from app.services.workflow.approval_service import ApprovalService
            approval = ApprovalService().request_approval(
                company_id=self.company_id,
                title=f"Generate a {seconds}s video for {platform}?",
                type="creative_video_generate",
                payload={"concept": concept[:600], "seconds": seconds, "size": size,
                         "platform": platform, "reference_asset_id": ref_id,
                         "summary": (f"A {seconds}-second {size} clip. Generating it costs "
                                     f"real money per clip, unlike a still.")},
                risk_level="medium",
                created_by=str(self.node.get("role") or "creative_designer"),
            )
            if approval:
                self._queued_tools = (getattr(self, "_queued_tools", None) or set()) | {
                    "generate_video"}
                return (
                    {"queued_for_approval": True, "approval_id": approval.get("id"),
                     "seconds": seconds, "size": size,
                     "instruction": (
                         "NOT generated yet - it is waiting on the founder, because each "
                         "clip costs money to produce. Say exactly that, describe what the "
                         "clip will show, and do not offer a file or a link.")},
                    {"type": "approval_requested", "tool": "generate_video",
                     "seconds": seconds})
            log.warning("video approval could not be created - not generating")
            return self._err("generate_video",
                             "could not queue this for approval, so nothing was generated")

        ref_path = None
        if ref_id:
            try:
                found = self._assets.get_asset(ref_id)
                ref_path = (found or {}).get("file_path")
            except Exception as e:
                log.debug(f"video reference lookup failed: {e}")

        # NO BAKED-IN TEXT, EVER. `_product_grounded_prompt` allows the company name to
        # appear when nothing else is specified - sensible for a still, wrong for a clip.
        # Measured on the first real render: a video made for Agentra ended on a frame
        # reading "Zavorik AI", because this workspace's company lock said the company name
        # was the safe text to use. Text burned into a video cannot be corrected without
        # regenerating it, and captions belong in the post or an editor.
        prompt = (self._product_grounded_prompt(concept)
                  + ". The video contains NO text of any kind at any point: no title card, "
                    "no caption, no company name, no logo, no watermark, no signage. "
                    "Moving imagery only.")
        out = self._assets.generate_video(
            self.company_id, prompt=prompt, seconds=seconds, size=size,
            platform=platform, agent_role=self.ROLE, department_id=self._dept_id,
            tags=["video", platform], reference_image_path=ref_path,
        )
        if not out.get("success"):
            return self._err("generate_video", str(out.get("error"))[:200])
        self._generated_assets.append({
            "asset_id": out.get("asset_id"), "type": "video",
            "file_path": out.get("file_path"), "seconds": out.get("seconds"),
            # The still, so chat and the documents shelf have something to show. A clip
            # that arrives as a filename cannot be reviewed without playing it.
            "poster_path": out.get("poster_path"),
        })
        return (
            {"success": True, "asset_id": out.get("asset_id"),
             "file_path": out.get("file_path"), "seconds": out.get("seconds"),
             "size": out.get("size"), "model": out.get("model"),
             "poster_path": out.get("poster_path"),
             "instruction": ("The clip exists and is stored, with a still frame beside it "
                             "for preview. Say how long it is and what it shows. Do not "
                             "describe shots that are not in the concept.")},
            {"type": "video_generated", "asset_id": out.get("asset_id"),
             "seconds": out.get("seconds"), "agent": self.ROLE},
        )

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
            # What the founder asked to appear, or nothing. The service used to decide this
            # for itself and decided wrong - see _build_image_prompt.
            text_in_image=text_overlay or None,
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
                text_in_image=text_overlay or None,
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
    _TEMPLATE_TYPE = "creative_template"
    _WINNER_TYPE = "winning_creative"

    @staticmethod
    def _json_blob(raw: str) -> dict | None:
        text = raw or ""
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        import json
        try:
            data = json.loads(text[start:end + 1])
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _load_brand_identity(self) -> dict | None:
        import json
        try:
            rows = self._memory.get_by_type(self.company_id, self._BRAND_TYPE, limit=1)
        except Exception:
            rows = None
        if not rows:
            return None
        raw = rows[0].get("content") or ""
        # THE ROW IS A SUMMARY *AND* THE JSON, and this parsed the whole string. Both
        # writers - set_brand_identity and the site capture - store a human-readable line,
        # a newline, then the identity object, so json.loads has never once succeeded here
        # and every caller has been reading None. That is why a stored palette changed
        # nothing about what got generated. `_json_blob` lifts the object out of the text,
        # which is what it exists for.
        data = self._json_blob(raw)
        if data:
            return data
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

    @staticmethod
    def _apply_qa_fix(params: dict, fix) -> dict:
        """Translate a QA verdict into one composition tweak. Never a new direction.

        `fix` is what the vision model actually answered - {legible, balanced} - not a
        sentence to search for words in. Matching substrings against free text passed
        anything the vocabulary happened to miss, silently, which is how a hint like
        "re-render at the intended platform aspect" produced an identical second render.
        """
        p = dict(params or {})
        f = fix if isinstance(fix, dict) else {}
        if f.get("legible") is False:
            p["overlay"] = "band"
            p["text_anchor"] = "bottom-left"
        if f.get("balanced") is False:
            p["figure_scale"] = "compact"
            p["show_nodes"] = "no"
        return p

    def _inspect_design(
        self,
        asset_id: str = "",
        *,
        file_path: str = "",
        intended_platform: str = "",
        vision: bool = True,
    ) -> dict:
        """Measured pass/fail. The loop uses this; the tool wraps it for chat."""
        import os
        from math import gcd
        from pathlib import Path as _P

        rec = None
        aid = (asset_id or "").strip()
        abs_path = _P(file_path) if file_path else None
        if abs_path and not abs_path.is_file():
            abs_path = None
        if aid and abs_path is None:
            try:
                rec = self._assets.get_company_asset(self.company_id, aid)
            except Exception:
                rec = None
            if rec:
                found = self._assets.resolve_asset_file(rec)
                abs_path = found
        if abs_path is None or not _P(abs_path).is_file():
            return {
                "pass": False,
                "failed_checks": ["missing-file"],
                "findings": [],
                "vision_review": "",
                "fix_hint": "missing file",
                "asset_id": aid,
            }

        abs_path = _P(abs_path)
        size_kb = round(os.path.getsize(abs_path) / 1024, 1)
        dims = self._png_dimensions(abs_path)
        stored_dims = (rec or {}).get("dimensions") or ""
        findings: list[dict] = []
        failed: list[str] = []
        if dims:
            w, h = dims
            g = gcd(w, h) or 1
            aspect = f"{w // g}:{h // g}"
            res_ok = min(w, h) >= 600
            findings.append({"check": "resolution", "value": f"{w}x{h}px",
                             "verdict": "ok" if res_ok else "low - may look soft when scaled up"})
            if not res_ok:
                failed.append("resolution")
            findings.append({"check": "aspect_ratio", "value": aspect, "verdict": "measured"})
            intended = (intended_platform or "").strip().lower()
            if intended in _PLATFORM_DIMS:
                # COMPARE THE NUMBERS, NOT HOW THEY ARE WRITTEN. This reduced the real
                # size to integers ("300:157") and string-compared it against the
                # platform label ("1.91:1"). Same ratio, different notation, never
                # equal - so every LinkedIn, Facebook and blog_header creative failed
                # QA, forced a second identical render, and shipped reporting a
                # failure. The dims the renderer actually used are the honest target;
                # the label is only there to be read by a person.
                target_dims, target_label = _PLATFORM_DIMS[intended]
                want = got = 0.0
                try:
                    tw, th = (int(v) for v in str(target_dims).lower().split("x"))
                    want = tw / th if th else 0.0
                except Exception:
                    want = 0.0
                got = w / h if h else 0.0
                match = bool(want) and abs(got - want) / want <= 0.02
                findings.append({"check": f"fit for {intended}",
                                 "value": f"needs {target_label}",
                                 "verdict": "match" if match else
                                            f"mismatch - is {got:.2f}:1"})
                if not match:
                    failed.append("aspect")
            if stored_dims and stored_dims.replace(" ", "") != f"{w}x{h}":
                findings.append({"check": "requested vs actual",
                                 "value": f"asked {stored_dims}, got {w}x{h}",
                                 "verdict": "differs - image model reshapes to its own sizes"})
        else:
            findings.append({"check": "resolution", "value": "unreadable header",
                             "verdict": "not a standard PNG - cannot measure"})
            failed.append("unreadable")
        findings.append({"check": "file_size", "value": f"{size_kb} KB",
                         "verdict": "heavy - consider compressing" if size_kb > 3000 else "ok"})

        vision_txt = ""
        vision_fail = False
        vision_flags: dict = {}
        if vision:
            try:
                import base64
                with open(abs_path, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode()
                from app.core.vision import describe_image
                ident = self._load_brand_identity() if hasattr(self, "_load_brand_identity") else None
                brand_q = ""
                if ident and ident.get("colors"):
                    pal = ", ".join(
                        c.get("hex") for c in ident["colors"]
                        if isinstance(c, dict) and c.get("hex"))
                    brand_q = f" The brand palette is {pal}."
                vision_txt = describe_image(
                    b64,
                    "Design QA. Return JSON only: "
                    '{"pass": true|false, "legible": true|false, "balanced": true|false, '
                    '"issues": ["short strings"]}. pass=false only for unreadable type, '
                    "clipped headlines, or a composition too cluttered to ship."
                    + brand_q)
                blob = self._json_blob(vision_txt) if hasattr(self, "_json_blob") else None
                if isinstance(blob, dict):
                    # KEEP THE STRUCTURE THE MODEL ALREADY RETURNED. These two booleans
                    # were parsed and thrown away, and the fix was then recovered by
                    # grepping the prose for 'legib' and 'clutter' - the same bet as the
                    # word-overlap copy gates, which scored perfectly on their own
                    # examples and were walked past by the next real output.
                    vision_flags = {"legible": blob.get("legible"),
                                    "balanced": blob.get("balanced")}
                if isinstance(blob, dict) and blob.get("pass") is False:
                    vision_fail = True
                    failed.append("vision")
                    issues = blob.get("issues") or []
                    if issues:
                        vision_txt = "; ".join(str(i) for i in issues[:4])
            except Exception as e:
                vision_txt = f"(vision check unavailable: {e})"

        # A RE-RENDER ONLY HELPS WHAT A RE-RENDER CAN CHANGE. Geometry failures come
        # from the size the piece was rendered at; rendering it again at that same size
        # produces the identical file, so the loop used to pay for a second render and a
        # second vision call to reach the same verdict. Those are reported, not retried.
        retryable = vision_fail
        if vision_fail:
            fix = vision_txt or "heavier overlay, type in the quiet region"
        elif "resolution" in failed or "unreadable" in failed:
            fix = "re-render at platform size"
        elif "aspect" in failed:
            fix = "re-render at the intended platform aspect"
        else:
            fix = ""

        return {
            "pass": not failed,
            "failed_checks": failed,
            "findings": findings,
            "vision_review": vision_txt,
            "fix_hint": fix,
            "fix": vision_flags,
            "retryable": retryable,
            "asset_id": aid,
        }

    def _qa_rerender_loop(self, *, render_once, inspect, platform: str = "") -> dict:
        """On a fixable fail: one re-render, then ship. A second fail still ships.

        Never a third, and never a second for a failure a re-render cannot move -
        see `retryable` in `_inspect_design`.
        """
        out = render_once(None)
        qa = inspect(out.get("asset_id") or "", platform)
        attempts = 1
        rerendered = False
        if not qa.get("pass") and qa.get("retryable"):
            out = render_once(qa.get("fix") or qa.get("fix_hint") or "")
            qa = inspect(out.get("asset_id") or "", platform)
            attempts = 2
            rerendered = True
        return {
            "out": out,
            "qa": qa,
            "rerendered": rerendered,
            "qa_attempts": attempts,
        }

    def _design_qa(self, args: dict):
        asset_id = (args.get("asset_id") or "").strip()
        if not asset_id:
            return self._err("design_qa", "asset_id required")
        intended = (args.get("intended_platform") or "").strip().lower()
        qa = self._inspect_design(asset_id, intended_platform=intended)
        if qa.get("failed_checks") == ["missing-file"] and not qa.get("findings"):
            return self._err(
                "design_qa",
                f"No asset {asset_id[:8]} found for this company, or its file is missing.")
        rows = [[f["check"], f["value"], f["verdict"]] for f in qa.get("findings") or []]
        self._publish_table(f"Design QA - {asset_id[:8]}", ["check", "value", "verdict"], rows)
        verdict = "ship" if qa.get("pass") else "fix-once then ship"
        return (
            {"success": True, "asset_id": asset_id,
             "measured": qa.get("findings"), "vision_review": qa.get("vision_review"),
             "pass": qa.get("pass"), "failed_checks": qa.get("failed_checks"),
             "verdict": verdict,
             "instruction": (
                 "Report the measured checks (all from the real file) and the vision review. "
                 + ("Ship it." if qa.get("pass") else
                    "It failed QA. The pipeline re-renders once, then ships - not a loop. "
                    "Say what failed and that the second render is what goes out."))},
            {"type": "design_qa", "asset_id": asset_id[:8], "agent": self.ROLE,
             "pass": qa.get("pass")},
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

    def _adapt_asset_to_platforms(self, args: dict):
        from app.services.content.image_adapt import PLATFORM_DIMS, normalize_platforms

        rec, path, err = self._source_asset(args.get("asset_id") or "")
        if err:
            return self._err("adapt_asset_to_platforms", err)

        platforms = normalize_platforms(args.get("platforms"))
        generated: list[dict] = []
        for p in platforms:
            dims, _aspect = PLATFORM_DIMS.get(p, ("1080x1080", "1:1"))
            result = self._assets.adapt_existing_image(
                self.company_id,
                str(path),
                platform=p,
                dimensions=dims,
                agent_role=self.ROLE,
                department_id=self._dept_id,
                source_asset_id=rec.get("id") or "",
            )
            ok = bool(result.get("success"))
            generated.append({
                "platform": p,
                "success": ok,
                "asset_id": result.get("asset_id", ""),
                "dimensions": dims,
                "file_path": result.get("relative_path") or result.get("file_path") or "",
                "error": result.get("error", ""),
            })
            if ok and result.get("asset_id"):
                self._record_asset(
                    asset_id=result["asset_id"], platform=p,
                    prompt=f"resized {rec.get('id', '')[:8]} → {p}",
                )

        ok_n = sum(1 for g in generated if g.get("success"))
        if ok_n == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "resize failed")
            return self._err("adapt_asset_to_platforms", reason)

        rows = [[g["platform"], g["dimensions"], "Yes" if g["success"] else "No",
                 g.get("asset_id", "")[:8]] for g in generated]
        self._publish_table(
            f"Resized {str(rec.get('id') or '')[:8]}",
            ["platform", "dimensions", "ok", "asset_id"], rows,
        )
        self._auto_save(
            f"Magic-resized asset {str(rec.get('id'))[:8]} to {ok_n}/{len(platforms)} platforms."
        )
        return (
            {"success": True, "source_asset_id": rec.get("id"),
             "generated": ok_n, "of": len(platforms), "assets": generated,
             "instruction": (
                 f"{ok_n} of {len(platforms)} sizes fitted from the original file "
                 f"(not regenerated, not cropped). Name the platforms. If any failed, say which.")},
            {"type": "asset_adapted", "source": rec.get("id"), "generated": ok_n,
             "agent": self.ROLE},
        )

    def _generate_product_mockup(self, args: dict):
        from app.services.content.image_adapt import MOCKUP_DEVICES, normalize_device

        device = normalize_device(args.get("device"))
        scene = (args.get("scene") or "").strip()
        platform = (args.get("platform") or "instagram").strip().lower()
        style = args.get("style") or "photo-realistic"
        shot_id = (args.get("screenshot_asset_id") or "").strip()
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        ref_path = None
        if shot_id:
            rec, path, err = self._source_asset(shot_id)
            if err:
                return self._err("generate_product_mockup", err)
            ref_path = str(path)

        concept = (
            f"{MOCKUP_DEVICES[device]}. "
            f"{('Setting: ' + scene + '. ') if scene else ''}"
            "The device screen/face shows THIS company's actual product, not a generic app."
        )
        prompt = self._product_grounded_prompt(concept)
        if ref_path:
            prompt += (
                " Use the attached screenshot as the EXACT UI on the device screen. "
                "Do not replace it with a different product or invent extra UI chrome."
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
            tags=["mockup", device, platform],
            context=f"Product mockup on {device}",
            text_in_image=None,
            reference_image_path=ref_path,
        )
        if not result.get("success"):
            return self._err(
                "generate_product_mockup",
                str(result.get("error") or "mockup generation failed")[:200],
            )
        self._record_asset(
            asset_id=result["asset_id"], platform=platform,
            prompt=f"{device} mockup",
        )
        self._auto_save(
            f"Product mockup ({device}) for {platform}. Asset {result['asset_id'][:8]}."
        )
        return (
            {"success": True, "device": device, "platform": platform,
             "asset_id": result["asset_id"],
             "file_path": result.get("relative_path") or result.get("file_path"),
             "used_screenshot": bool(ref_path),
             "instruction": (
                 f"Mockup stored: {device} for {platform}. "
                 + ("The attached screenshot is on the screen. "
                    if ref_path else "UI was described from the company profile. ")
                 + "Say the device, not that it was posted.")},
            {"type": "product_mockup", "device": device,
             "asset_id": result["asset_id"], "agent": self.ROLE},
        )

    def _generate_in_style(self, args: dict):
        rec, path, err = self._source_asset(args.get("reference_asset_id") or "")
        if err:
            return self._err("generate_in_style", err)
        concept = (args.get("concept") or "").strip()
        if not concept:
            return self._err("generate_in_style", "concept required — what should the NEW image show?")

        platform = (args.get("platform") or rec.get("platform") or "instagram").strip().lower()
        style = args.get("style") or rec.get("style") or "minimal"
        text_overlay = args.get("text_overlay") or ""
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        prompt = self._product_grounded_prompt(
            concept, text_overlay=text_overlay,
        )
        prompt += (
            " Match the attached reference's visual system exactly: colour palette, "
            "lighting, type scale, crop, and texture. New subject, same language. "
            "Do not copy its words unless text_overlay says to."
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
            tags=["style_lock", platform, rec.get("id", "")[:8]],
            context=f"Style-locked to {rec.get('id', '')[:8]}",
            text_in_image=text_overlay or None,
            reference_image_path=str(path),
        )
        if not result.get("success"):
            return self._err(
                "generate_in_style",
                str(result.get("error") or "style-lock generation failed")[:200],
            )
        self._assets.increment_reuse(rec.get("id") or "")
        self._record_asset(
            asset_id=result["asset_id"], platform=platform, prompt=concept,
        )
        self._auto_save(
            f"Style-locked graphic from {str(rec.get('id'))[:8]}: {concept[:50]}. "
            f"New asset {result['asset_id'][:8]}."
        )
        return (
            {"success": True, "reference_asset_id": rec.get("id"),
             "asset_id": result["asset_id"], "platform": platform,
             "file_path": result.get("relative_path") or result.get("file_path"),
             "instruction": (
                 "New image stored, locked to the reference's look. "
                 "Name both asset ids. Do not claim it was posted.")},
            {"type": "style_locked", "asset_id": result["asset_id"],
             "reference": rec.get("id"), "agent": self.ROLE},
        )

    def _design_infographic(self, args: dict):
        from app.services.content.image_adapt import normalize_infographic_layout

        topic = (args.get("topic") or "").strip()
        points = args.get("points") or []
        if not topic:
            return self._err("design_infographic", "topic required")
        if not isinstance(points, list) or not [p for p in points if str(p).strip()]:
            return self._err(
                "design_infographic",
                "points required — list the facts/steps to show. Invented metrics are a fail.",
            )
        clean_points = [str(p).strip() for p in points if str(p).strip()][:8]
        layout = normalize_infographic_layout(args.get("layout"))
        platform = (args.get("platform") or "instagram").strip().lower()
        style = args.get("style") or "flat-vector"
        try:
            slides_count = min(max(int(args.get("slides_count") or 4), 3), 8)
        except (TypeError, ValueError):
            slides_count = 4
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        layout_guide = {
            "steps": "numbered steps, one beat per slide, big numeral, short label",
            "comparison": "two-column compare, left vs right, equal weight, no winner unless the points say so",
            "stats": "one large number per slide, unit + one-line context. ONLY numbers that appear in points",
            "process": "left-to-right or top-to-bottom flow, arrows, stage names from points",
        }[layout]

        plan = self._llm_json_ctx(
            f"Plan a {slides_count}-frame {layout} infographic on: '{topic}'.\n"
            f"ONLY use these points (do not invent stats or extra claims):\n"
            + "\n".join(f"- {p}" for p in clean_points)
            + f"\nLayout: {layout_guide}\n"
            "Slide 1 = title/hook using the topic. Last slide = one-line takeaway from the points.\n"
            "Return JSON: {\"slides\": [{\"slide_num\": int, \"headline\": str, "
            "\"image_prompt\": str (diagram/infographic scene, NOT a photo), "
            "\"text_overlay\": str (exact words from the points or topic)}]}",
            recall_query=f"infographic {layout} {topic}",
            max_tokens=2400,
        )
        slides = plan.get("slides") or []
        if not slides:
            return self._empty_llm("design_infographic")

        generated: list[dict] = []
        for slide in slides[:slides_count]:
            overlay = (slide.get("text_overlay") or slide.get("headline") or topic)[:80]
            img_prompt = (
                f"Clean {layout} infographic slide, {style}. "
                f"{slide.get('image_prompt') or overlay}. "
                "Diagram/vector, generous whitespace, no photoreal people, no fake logos."
            )
            grounded = self._product_grounded_prompt(img_prompt, text_overlay=overlay)
            result = self._assets.generate_image(
                self.company_id,
                prompt=grounded,
                platform=platform,
                style=style,
                dimensions=dims,
                aspect_ratio=aspect,
                agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["infographic", layout, platform, f"slide_{slide.get('slide_num', 0)}"],
                context=f"Infographic {layout} slide {slide.get('slide_num', '?')}: {topic}",
                text_in_image=overlay,
            )
            generated.append({
                "slide_num": slide.get("slide_num"),
                "headline": slide.get("headline"),
                "text_overlay": overlay,
                "image_generated": result.get("success", False),
                "asset_id": result.get("asset_id", ""),
                "file_path": result.get("relative_path", ""),
            })
            if result.get("success") and result.get("asset_id"):
                self._record_asset(
                    asset_id=result["asset_id"],
                    platform=f"{platform}_infographic_{slide.get('slide_num', '?')}",
                    prompt=overlay,
                )

        ok_n = sum(1 for s in generated if s.get("image_generated"))
        if ok_n == 0:
            return self._err("design_infographic", "no infographic slides generated")
        rows = [[s.get("slide_num"), s.get("headline"), s.get("text_overlay"),
                 "Yes" if s.get("image_generated") else "No",
                 s.get("asset_id", "")[:8]] for s in generated]
        self._publish_table(f"Infographic - {topic[:30]}",
                           ["slide", "headline", "overlay", "image_ok", "asset_id"], rows)
        self._auto_save(
            f"Infographic ({layout}): {topic[:40]} — {ok_n}/{len(generated)} slides."
        )
        return (
            {"success": True, "topic": topic, "layout": layout, "platform": platform,
             "images_generated": ok_n, "total_slides": len(generated),
             "slides": generated[:4],
             "instruction": (
                 f"{ok_n} infographic frames stored for '{topic}' ({layout}). "
                 "Present the headlines. Do not invent extra numbers.")},
            {"type": "infographic_designed", "topic": topic[:40],
             "layout": layout, "slides": len(generated), "agent": self.ROLE},
        )

    def _cutout_product_shot(self, args: dict):
        rec, path, err = self._source_asset(args.get("asset_id") or "")
        if err:
            return self._err("cutout_product_shot", err)
        platform = (args.get("platform") or rec.get("platform") or "general").strip().lower()
        studio = (args.get("studio_hex") or "#F4F1EA").strip()
        if not studio.startswith("#"):
            studio = "#F4F1EA"

        result = self._assets.remove_background(
            self.company_id,
            str(path),
            studio_hex=studio,
            agent_role=self.ROLE,
            department_id=self._dept_id,
            source_asset_id=rec.get("id") or "",
            platform=platform,
        )
        if not result.get("success"):
            return self._err(
                "cutout_product_shot",
                str(result.get("error") or "cutout failed")[:200],
            )
        self._record_asset(
            asset_id=result["asset_id"], platform=platform,
            prompt=f"cutout of {str(rec.get('id'))[:8]}",
        )
        self._auto_save(
            f"Product cutout from {str(rec.get('id'))[:8]} on {studio}. "
            f"New asset {result['asset_id'][:8]}."
        )
        return (
            {"success": True, "source_asset_id": rec.get("id"),
             "asset_id": result["asset_id"],
             "file_path": result.get("relative_path") or result.get("file_path"),
             "studio_hex": studio,
             "instruction": (
                 "Cutout stored on a studio ground. Name the new asset id. "
                 "This is a still for ads/catalog, not a post.")},
            {"type": "product_cutout", "asset_id": result["asset_id"],
             "source": rec.get("id"), "agent": self.ROLE},
        )

    def _edit_image(self, args: dict):
        rec, path, err = self._source_asset(args.get("asset_id") or "")
        if err:
            return self._err("edit_image", err)
        instruction = (args.get("instruction") or "").strip()
        if len(instruction) < 8:
            return self._err(
                "edit_image",
                "instruction too vague - say what to change on this file "
                "(background, object, colour), not 'make it better'.",
            )
        platform = (args.get("platform") or rec.get("platform") or "general").strip().lower()
        overlay = (args.get("text_overlay") or "").strip()
        dims, aspect = _PLATFORM_DIMS.get(platform, (
            rec.get("dimensions") or "1080x1080", "1:1"))
        if "x" not in str(dims):
            dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))

        prompt = self._product_grounded_prompt(
            f"Edit the attached image. {instruction}. Keep the same subject and brand. "
            "Do not add a new product category.",
            text_overlay=overlay,
        )
        result = self._assets.generate_image(
            self.company_id, prompt=prompt, platform=platform,
            style=rec.get("style") or "minimal",
            dimensions=dims, aspect_ratio=aspect,
            agent_role=self.ROLE, department_id=self._dept_id,
            tags=["edit", platform, str(rec.get("id") or "")[:8]],
            context=f"Edit of {rec.get('id')}",
            text_in_image=overlay or None,
            reference_image_path=str(path),
        )
        if not result.get("success"):
            return self._err("edit_image", str(result.get("error") or "edit failed")[:200])
        self._assets.increment_reuse(rec.get("id") or "")
        self._record_asset(asset_id=result["asset_id"], platform=platform, prompt=instruction)
        self._auto_save(f"Edited {str(rec.get('id'))[:8]}: {instruction[:80]}. New {result['asset_id'][:8]}.")
        return (
            {"success": True, "source_asset_id": rec.get("id"),
             "asset_id": result["asset_id"],
             "file_path": result.get("relative_path") or result.get("file_path"),
             "instruction": (
                 "New file stored; original kept. Name both ids. Describe only the "
                 "change that was asked for.")},
            {"type": "image_edited", "asset_id": result["asset_id"],
             "source": rec.get("id"), "agent": self.ROLE},
        )

    def _list_templates_raw(self) -> list[dict]:
        try:
            rows = self._memory.get_by_type(self.company_id, self._TEMPLATE_TYPE, limit=40)
        except Exception:
            rows = []
        out = []
        for r in rows or []:
            data = self._json_blob(r.get("content") or "")
            if data and data.get("name"):
                out.append(data)
        return out

    def _save_creative_template(self, args: dict):
        import json
        name = (args.get("name") or "").strip().lower().replace(" ", "-")
        bg = (args.get("background_prompt") or "").strip()
        if not name or not bg:
            return self._err("save_creative_template", "name and background_prompt required")
        kind = (args.get("kind") or "social_post").strip().lower()
        if kind not in ("social_post", "ad", "thumbnail", "story"):
            kind = "social_post"
        platform = (args.get("platform") or "linkedin").strip().lower()
        ref = (args.get("reference_asset_id") or "").strip()
        if ref:
            rec, _path, err = self._source_asset(ref)
            if err:
                return self._err("save_creative_template", err)
            ref = rec.get("id") or ref
        tpl = {
            "name": name, "kind": kind, "platform": platform,
            "style": (args.get("style") or "bold").strip(),
            "background_prompt": bg,
            "reference_asset_id": ref,
        }
        self._memory.save(
            self.company_id, self._TEMPLATE_TYPE, title=f"Template {name}",
            content=json.dumps(tpl), source="creative_designer", permanent=True,
        )
        self._publish_table(f"Template saved - {name}",
                            ["field", "value"],
                            [[k, str(v)[:80] or "-"] for k, v in tpl.items()])
        return (
            {"success": True, "template": tpl,
             "instruction": (
                 f"Template '{name}' is stored. Next fill uses apply_creative_template "
                 "with a headline. Not a slide deck.")},
            {"type": "template_saved", "name": name, "agent": self.ROLE},
        )

    def _list_creative_templates(self, args: dict):
        tpls = self._list_templates_raw()
        if not tpls:
            return (
                {"success": True, "count": 0, "templates": [],
                 "instruction": "No templates on file yet. save_creative_template first."},
                {"type": "templates_listed", "count": 0, "agent": self.ROLE},
            )
        rows = [[t.get("name"), t.get("kind"), t.get("platform"), t.get("style")]
                for t in tpls]
        self._publish_table("Creative templates", ["name", "kind", "platform", "style"], rows)
        return (
            {"success": True, "count": len(tpls),
             "names": [t.get("name") for t in tpls],
             "instruction": "List the template names. Ask which to apply, or apply if they named one."},
            {"type": "templates_listed", "count": len(tpls), "agent": self.ROLE},
        )

    def _apply_creative_template(self, args: dict):
        name = (args.get("name") or "").strip().lower().replace(" ", "-")
        headline = (args.get("headline") or "").strip()
        if not name or not headline:
            return self._err("apply_creative_template", "name and headline required")
        tpl = next((t for t in self._list_templates_raw() if t.get("name") == name), None)
        if not tpl:
            return self._err(
                "apply_creative_template",
                f"No template named '{name}'. list_creative_templates to see what exists.",
            )
        platform = tpl.get("platform") or "linkedin"
        style = tpl.get("style") or "bold"
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))
        kicker = (args.get("kicker") or "").strip()
        subline = (args.get("subline") or "").strip()
        overlay = "\n".join(x for x in (kicker, headline, subline) if x)
        ref_path = None
        if tpl.get("reference_asset_id"):
            _rec, path, err = self._source_asset(tpl["reference_asset_id"])
            if not err:
                ref_path = str(path)

        logo = self._brand_logo_path()
        if logo:
            bg = self._assets.generate_image(
                self.company_id,
                prompt=tpl.get("background_prompt") or "clean branded background",
                platform=platform, style=style, aspect_ratio=aspect,
                dimensions=dims, agent_role=self.ROLE, department_id=self._dept_id,
                tags=["template-bg", name], text_in_image=None,
                reference_image_path=ref_path,
            )
            if not bg.get("success"):
                return self._err("apply_creative_template",
                                 str(bg.get("error") or "background failed")[:200])
            out = self._assets.compose_branded_image(
                self.company_id, background_path=bg.get("file_path"),
                logo_path=logo, kicker=kicker, headline=headline, subline=subline,
                agent_role=self.ROLE, department_id=self._dept_id,
            )
            if not out.get("success"):
                return self._err("apply_creative_template", str(out.get("error"))[:200])
            self._record_asset(asset_id=out["asset_id"], platform=platform, prompt=headline)
            return (
                {"success": True, "template": name, "asset_id": out["asset_id"],
                 "file_path": out.get("file_path"),
                 "instruction": f"Filled template '{name}' with the real logo. Headline: {headline[:80]}."},
                {"type": "template_applied", "name": name, "asset_id": out["asset_id"],
                 "agent": self.ROLE},
            )

        prompt = self._product_grounded_prompt(
            tpl.get("background_prompt") or "", text_overlay=overlay,
        )
        result = self._assets.generate_image(
            self.company_id, prompt=prompt, platform=platform, style=style,
            dimensions=dims, aspect_ratio=aspect, agent_role=self.ROLE,
            department_id=self._dept_id, tags=["template", name, platform],
            text_in_image=overlay, reference_image_path=ref_path,
        )
        if not result.get("success"):
            return self._err("apply_creative_template",
                             str(result.get("error") or "generate failed")[:200])
        self._record_asset(asset_id=result["asset_id"], platform=platform, prompt=headline)
        return (
            {"success": True, "template": name, "asset_id": result["asset_id"],
             "file_path": result.get("relative_path") or result.get("file_path"),
             "instruction": f"Filled template '{name}'. Headline: {headline[:80]}."},
            {"type": "template_applied", "name": name, "asset_id": result["asset_id"],
             "agent": self.ROLE},
        )

    def _generate_creative_concepts(self, args: dict):
        brief = (args.get("brief") or "").strip()
        if not brief:
            return self._err("generate_creative_concepts", "brief required")
        platform = (args.get("platform") or "linkedin").strip().lower()
        try:
            count = min(max(int(args.get("count") or 4), 3), 5)
        except (TypeError, ValueError):
            count = 4
        previews = bool(args.get("generate_previews"))
        winners = ""
        try:
            wrows = self._memory.get_by_type(self.company_id, self._WINNER_TYPE, limit=5)
            bits = [(r.get("content") or "")[:180] for r in (wrows or [])]
            if bits:
                winners = "Bias toward what already worked:\n" + "\n".join(f"- {b}" for b in bits)
        except Exception:
            pass
        plan = self._llm_json_ctx(
            f"Propose {count} DISTINCT visual concepts for {platform}.\n"
            f"Brief: {brief}\n{winners}\n"
            "Each concept: a different composition (not three colours of the same shot).\n"
            "Return JSON: {\"concepts\": [{\"id\": str, \"angle\": str, \"composition\": str, "
            "\"why\": str, \"image_prompt\": str}]}\n"
            "No slide decks. No invented performance claims.",
            recall_query=f"visual concepts {brief[:40]}",
            max_tokens=2000,
        )
        concepts = plan.get("concepts") or []
        if not concepts:
            return self._empty_llm("generate_creative_concepts")
        concepts = concepts[:count]
        rows = [[c.get("id") or i + 1, c.get("angle"), c.get("composition"), c.get("why")]
                for i, c in enumerate(concepts)]
        self._publish_table(f"Concepts - {brief[:30]}",
                            ["id", "angle", "composition", "why"], rows)

        preview_assets = []
        if previews:
            dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))
            for c in concepts[:3]:
                prompt = self._product_grounded_prompt(c.get("image_prompt") or c.get("angle") or brief)
                result = self._assets.generate_image(
                    self.company_id, prompt=prompt, platform=platform, style="bold",
                    dimensions=dims, aspect_ratio=aspect, agent_role=self.ROLE,
                    department_id=self._dept_id, tags=["concept_preview", platform],
                    text_in_image=None,
                )
                if result.get("success"):
                    self._record_asset(
                        asset_id=result["asset_id"], platform=platform,
                        prompt=str(c.get("angle") or "")[:80],
                    )
                    preview_assets.append({
                        "concept": c.get("id") or c.get("angle"),
                        "asset_id": result["asset_id"],
                    })

        self._auto_save(f"{len(concepts)} visual concepts for: {brief[:60]}.")
        return (
            {"success": True, "brief": brief, "platform": platform,
             "concepts": concepts, "previews": preview_assets,
             "instruction": (
                 f"{len(concepts)} concepts on the table. Ask the founder which angle to "
                 "produce as finals. Do not claim a winner. "
                 + (f"{len(preview_assets)} preview files stored." if preview_assets
                    else "No preview files — this was direction only."))},
            {"type": "concepts_proposed", "count": len(concepts), "agent": self.ROLE},
        )

    def _generate_creative_variations(self, args: dict):
        concept = (args.get("concept") or "").strip()
        asset_id = (args.get("asset_id") or "").strip()
        if not concept and not asset_id:
            return self._err(
                "generate_creative_variations",
                "give a concept or an asset_id to vary — not both empty.",
            )
        try:
            n = min(max(int(args.get("count") or 3), 2), 4)
        except (TypeError, ValueError):
            n = 3
        ref_path = None
        rec = None
        if asset_id:
            rec, path, err = self._source_asset(asset_id)
            if err:
                return self._err("generate_creative_variations", err)
            ref_path = str(path)
            concept = concept or (rec.get("prompt") or "variation of existing creative")
        platform = (args.get("platform") or (rec or {}).get("platform") or "instagram").strip().lower()
        style = args.get("style") or (rec or {}).get("style") or "bold"
        overlay = (args.get("text_overlay") or "").strip()
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1080x1080", "1:1"))
        labels = ["A — crop/energy", "B — colour emphasis", "C — type/hierarchy", "D — quieter alt"]
        generated = []
        for i in range(n):
            label = labels[i]
            prompt = self._product_grounded_prompt(
                f"Variation {label} of: {concept}. Same product, different treatment.",
                text_overlay=overlay,
            )
            result = self._assets.generate_image(
                self.company_id, prompt=prompt, platform=platform, style=style,
                dimensions=dims, aspect_ratio=aspect, agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["variation", platform, f"var_{label[0].lower()}"],
                text_in_image=overlay or None,
                reference_image_path=ref_path,
            )
            generated.append({
                "variation": label[0],
                "success": result.get("success", False),
                "asset_id": result.get("asset_id", ""),
                "error": result.get("error", ""),
            })
            if result.get("success") and result.get("asset_id"):
                self._record_asset(
                    asset_id=result["asset_id"], platform=platform, prompt=label,
                )
        ok = sum(1 for g in generated if g.get("success"))
        if ok == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "generation failed")
            return self._err("generate_creative_variations", reason)
        if rec:
            self._assets.increment_reuse(rec.get("id") or "")
        rows = [[g["variation"], "Yes" if g["success"] else "No", g.get("asset_id", "")[:8]]
                for g in generated]
        self._publish_table(f"Variations - {concept[:30]}",
                            ["var", "ok", "asset_id"], rows)
        return (
            {"success": True, "generated": ok, "of": n, "assets": generated,
             "instruction": f"{ok} variations stored. Present the letters, do not pick a winner."},
            {"type": "variations_generated", "generated": ok, "agent": self.ROLE},
        )

    def _optimize_thumbnail(self, args: dict):
        headline = (args.get("headline") or "").strip()
        if not headline:
            return self._err("optimize_thumbnail", "headline required — exact words on the thumb")
        platform = (args.get("platform") or "youtube_thumbnail").strip().lower()
        if platform in ("youtube", "yt", "thumb", "thumbnail"):
            platform = "youtube_thumbnail"
        if platform not in ("youtube_thumbnail", "linkedin"):
            platform = "youtube_thumbnail"
        try:
            n = min(max(int(args.get("variations") or 2), 2), 3)
        except (TypeError, ValueError):
            n = 2
        subject = (args.get("subject") or "").strip() or "the product, large in frame"
        ref_path = None
        if args.get("reference_asset_id"):
            _rec, path, err = self._source_asset(args.get("reference_asset_id") or "")
            if err:
                return self._err("optimize_thumbnail", err)
            ref_path = str(path)
        dims, aspect = _PLATFORM_DIMS.get(platform, ("1280x720", "16:9"))
        treatments = [
            "face or product fills 40%+ of frame, high contrast, headline in the upper third",
            "darker backdrop, brighter subject, headline larger, fewer elements",
            "tighter crop, complementary accent colour, same exact headline",
        ]
        generated = []
        for i in range(n):
            prompt = self._product_grounded_prompt(
                f"Click-worthy {platform} thumbnail. Subject: {subject}. "
                f"{treatments[i]}. No tiny text. No fake UI chrome.",
                text_overlay=headline,
            )
            result = self._assets.generate_image(
                self.company_id, prompt=prompt, platform=platform, style="bold",
                dimensions=dims, aspect_ratio=aspect, agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["thumbnail", platform, f"opt_{i + 1}"],
                text_in_image=headline, reference_image_path=ref_path,
            )
            generated.append({
                "variant": i + 1,
                "success": result.get("success", False),
                "asset_id": result.get("asset_id", ""),
                "error": result.get("error", ""),
            })
            if result.get("success") and result.get("asset_id"):
                self._record_asset(
                    asset_id=result["asset_id"], platform=platform, prompt=headline,
                )
        ok = sum(1 for g in generated if g.get("success"))
        if ok == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "thumbnail failed")
            return self._err("optimize_thumbnail", reason)
        rows = [[g["variant"], "Yes" if g["success"] else "No", g.get("asset_id", "")[:8]]
                for g in generated]
        self._publish_table(f"Thumbnails - {headline[:28]}",
                            ["variant", "ok", "asset_id"], rows)
        return (
            {"success": True, "headline": headline, "platform": platform,
             "generated": ok, "assets": generated,
             "instruction": (
                 f"{ok} thumbnail variants with the exact headline. "
                 "This is not a slide. Do not invent CTR.")},
            {"type": "thumbnails_optimized", "generated": ok, "agent": self.ROLE},
        )

    def _campaign_creative_package(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        message = (args.get("message") or "").strip()
        if not campaign or not message:
            return self._err("campaign_creative_package", "campaign and message required")
        style = (args.get("style") or "").strip() or "bold"
        brand_suffix = self._brand_prompt_suffix()
        slots = [
            ("linkedin", "linkedin"),
            ("instagram", "instagram"),
            ("instagram_story", "instagram_story"),
            ("ad_square", "instagram"),
            ("youtube_thumbnail", "youtube_thumbnail"),
        ]
        generated = []
        for slot, plat in slots:
            dims, aspect = _PLATFORM_DIMS.get(plat, ("1080x1080", "1:1"))
            overlay = message if slot in ("ad_square", "youtube_thumbnail", "linkedin") else ""
            prompt = self._product_grounded_prompt(
                f"Campaign '{campaign}' still for {slot}. {message}.{brand_suffix} "
                "Same visual system as the rest of the pack.",
                text_overlay=overlay,
            )
            result = self._assets.generate_image(
                self.company_id, prompt=prompt, platform=plat, style=style,
                dimensions=dims, aspect_ratio=aspect, agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["campaign_package", campaign[:30], slot],
                text_in_image=overlay or None,
            )
            generated.append({
                "slot": slot, "platform": plat,
                "success": result.get("success", False),
                "asset_id": result.get("asset_id", ""),
                "error": result.get("error", ""),
            })
            if result.get("success") and result.get("asset_id"):
                self._record_asset(
                    asset_id=result["asset_id"], platform=plat, prompt=f"{campaign} {slot}",
                )

        if args.get("include_mockup"):
            mock, action = self._generate_product_mockup({
                "device": "iphone", "platform": "instagram", "style": "photo-realistic",
            })
            generated.append({
                "slot": "iphone_mockup",
                "platform": "instagram",
                "success": bool(mock.get("success")),
                "asset_id": mock.get("asset_id", ""),
                "error": mock.get("error", ""),
            })

        ok = sum(1 for g in generated if g.get("success"))
        if ok == 0:
            reason = next((g["error"] for g in generated if g.get("error")), "package failed")
            return self._err("campaign_creative_package", reason)
        rows = [[g["slot"], g["platform"], "Yes" if g["success"] else "No",
                 g.get("asset_id", "")[:8]] for g in generated]
        self._publish_table(f"Campaign pack - {campaign[:30]}",
                            ["slot", "platform", "ok", "asset_id"], rows)
        self._auto_save(f"Campaign package '{campaign}': {ok}/{len(generated)} stills. {message[:60]}.")
        return (
            {"success": True, "campaign": campaign, "generated": ok, "of": len(generated),
             "assets": generated,
             "instruction": (
                 f"{ok} of {len(generated)} pack slots stored. Name the misses. "
                 "Not a slide deck — stills for Quinn/Logan. Suggest design_qa before ship.")},
            {"type": "campaign_package", "campaign": campaign[:30], "generated": ok,
             "agent": self.ROLE},
        )

    def _note_winning_creative(self, args: dict):
        rec, _path, err = self._source_asset(args.get("asset_id") or "")
        if err:
            return self._err("note_winning_creative", err)
        why = (args.get("why") or "").strip()
        if len(why) < 8:
            return self._err("note_winning_creative", "say WHY it worked — not just 'it did well'")
        metric = (args.get("metric") or "").strip()
        import json
        blob = {
            "asset_id": rec.get("id"),
            "platform": rec.get("platform"),
            "why": why,
            "metric": metric,
            "prompt": (rec.get("prompt") or "")[:200],
        }
        self._memory.save(
            self.company_id, self._WINNER_TYPE,
            title=f"Winning creative {str(rec.get('id'))[:8]}",
            content=json.dumps(blob), source="creative_designer", permanent=True,
        )
        self._assets.increment_reuse(rec.get("id") or "")
        rows = [["asset", str(rec.get("id"))[:8]], ["platform", rec.get("platform") or "-"],
                ["why", why[:80]], ["metric", metric or "(none given — do not invent one)"]]
        self._publish_table("Winning creative noted", ["field", "value"], rows)
        return (
            {"success": True, "asset_id": rec.get("id"), "why": why,
             "instruction": (
                 "Stored as a winner for future concepts. Repeat the why. "
                 "Do not add a CTR unless the founder gave metric.")},
            {"type": "winner_noted", "asset_id": rec.get("id"), "agent": self.ROLE},
        )

    def _creative_performance(self, args: dict):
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
                   .order("reuse_count", desc=True).limit(40).execute())
            assets = res.data or []
        except Exception:
            assets = []
        winners = []
        try:
            wrows = self._memory.get_by_type(self.company_id, self._WINNER_TYPE, limit=10)
            for r in wrows or []:
                data = self._json_blob(r.get("content") or "") or {}
                if data:
                    winners.append(data)
        except Exception:
            pass
        rows = [["Live CTR / likes", "not here",
                 "Quinn (organic) or Logan/Kai (ads) hold platform numbers"]]
        for a in assets[:8]:
            rows.append([
                str(a.get("id") or "")[:8],
                a.get("platform") or "-",
                f"reuse {a.get('reuse_count') or 0}",
            ])
        for w in winners[:5]:
            rows.append([
                str(w.get("asset_id") or "")[:8] + " (winner)",
                w.get("platform") or "-",
                (w.get("metric") or w.get("why") or "")[:40],
            ])
        self._publish_table(f"Creative signals - {days}d",
                            ["asset", "platform", "signal"], rows)
        return (
            {"success": True, "days": days, "assets_seen": len(assets),
             "winners_on_file": len(winners),
             "instruction": (
                 "Report reuse and founder-marked winners only. "
                 "Say plainly that likes/CTR are not on this table.")},
            {"type": "creative_performance", "assets": len(assets), "agent": self.ROLE},
        )

    def _analyze_competitor_visual(self, args: dict):
        url = (args.get("image_url") or "").strip()
        asset_id = (args.get("asset_id") or "").strip()
        competitor = (args.get("competitor") or "").strip() or "the competitor"
        image_arg = None
        if asset_id:
            rec, path, err = self._source_asset(asset_id)
            if err:
                return self._err("analyze_competitor_visual", err)
            b64 = base64.b64encode(path.read_bytes()).decode("ascii")
            image_arg = f"data:image/png;base64,{b64}"
        elif url.startswith("http://") or url.startswith("https://"):
            image_arg = url
        else:
            return self._err(
                "analyze_competitor_visual",
                "give image_url (https) or an asset_id of a saved screenshot.",
            )
        from app.core.vision import describe_image
        q = (
            f"This is a marketing visual from {competitor}. Describe layout, type hierarchy, "
            "colour, what's in the focal point, and 3 lessons OUR brand could apply WITHOUT "
            "copying their logo, product shot, slogan, or distinctive illustration. "
            "If you cannot see the image, say so. No slide-deck outline."
        )
        desc = describe_image(image_arg, q)
        if not desc or desc.startswith("["):
            return self._err("analyze_competitor_visual", desc or "vision unavailable")
        self._publish_table(
            f"Competitor visual - {competitor[:24]}",
            ["note"], [[desc[:900]]],
        )
        self._auto_save(f"Competitor visual notes ({competitor}): {desc[:240]}")
        return (
            {"success": True, "competitor": competitor, "analysis": desc[:1500],
             "instruction": (
                 "Summarise layout lessons. Explicitly: we will not copy their mark or slogan. "
                 "Offer one original graphic next, not a clone.")},
            {"type": "competitor_visual", "competitor": competitor[:40], "agent": self.ROLE},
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
