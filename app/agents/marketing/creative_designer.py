"""Jordan - Creative Designer.

Produces visual assets: social media graphics, blog header images, ad creatives,
video thumbnails, carousel slides, infographics, short-form video briefs, platform
resizes, product mockups, style-locked variants, and studio product cutouts.
Uses Gemini Imagen for AI image generation; resize is a real crop, not a redraw.
All generated assets are stored and tracked for reuse across the team.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.brief_checks import vague_visual_request
from app.agents.marketing.content_base import ContentBaseAgent
from app.services.content.art_directions import (DIRECTIONS_PICTURE_LED,
                                                 DIRECTIONS_WITH_PICTURE)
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
            "(design_creative for a branded social image when the renderer is available; "
            "generate_branded_graphic if it is unavailable; design_carousel for a carousel) NOW to "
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
            "An image with NO text at all (the founder said no text, or it is a plain "
            "background) is generate_scene_image - it needs no headline and no logo, so "
            "never stop to ask for one.\n"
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
            "- When the founder did not describe the picture, INVENT it from the copy and "
            "the brand via direct_creative. Asking them what it should show is failing the job.\n"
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
                 "generate_scene_image", "find_existing_assets"),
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
                # generate_scene_image in both: a picture with no words is a graphic,
                # and "our LinkedIn image, no text" opens BRAND. Listed in neither, it was
                # scoped out of every run - Jordan never saw it and described an image
                # at a path that did not exist, twice.
                ("design_carousel", "generate_branded_graphic",
                 "design_creative", "capture_site", "generate_scene_image",
                 "find_existing_assets"),
            ),
            "VIDEO": (
                "moving pictures - an actual generated clip, the storyboard and shot list "
                "behind one, and the thumbnail that fronts it",
                ("generate_video", "create_video_brief", "find_existing_assets"),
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
                ("adapt_asset_to_platforms", "edit_image", "find_existing_assets"),
            ),
            "SET": (
                "a whole campaign's creative at once, sized and consistent across every "
                "placement, rather than one asset at a time",
                ("campaign_creative_set", "find_existing_assets"),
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
                ("generate_creative_concepts", "find_existing_assets"),
            ),
            "LIBRARY": (
                "the asset library and brand rules that keep creative on-brand and reused "
                "- find existing assets, resolve the Director's asset_need in code "
                "(existing → capture_site → CSS visual → AI, never stock), set the "
                "visual identity, and QA a generated file before it ships",
                ("find_existing_assets", "capture_brand_from_site", "design_qa"),
            ),
            # REPORT folded into LEARN. It held one tool after the trim, and a family
            # that opens to a single tool is a routing decision with nothing to decide.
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
                "have not got - otherwise every graphic is a guess in the wrong colours. "
                "Leave url empty for our own company: it is on file and reading it from "
                "there is always right.",
                {"url": {"type": "string",
                         "description": "Optional. Leave it out for our own company - the "
                                        "website on file is used. Never guess a domain."},
                 "other_company": {"type": "boolean",
                                   "description": "true only when reading a DIFFERENT "
                                                  "brand on purpose, e.g. a competitor."}},
                [],
            ),
            tool(
                "generate_scene_image",
                "A picture with NO words, logo or text of any kind - a scene, photo or "
                "illustration for a post whose words live in the caption. Use this whenever "
                "the founder asks for an image with no text, or for a plain background or "
                "texture. It needs no headline and no logo. Anything that should carry a "
                "headline or the brand's mark is design_creative instead.",
                {
                    "scene": {"type": "string",
                              "description": "What the picture shows: subject, setting, "
                                             "mood, composition. Never words to render."},
                    "platform": {"type": "string",
                                 "description": "linkedin (default), instagram, "
                                                "instagram_story, twitter, facebook, "
                                                "blog_header"},
                    "style": {"type": "string",
                              "description": "Optional: photo-realistic, illustrated, "
                                             "3d-render, flat-vector, minimal"},
                },
                ["scene"],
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
                                                  "The brand's own colours are added for "
                                                  "you - do not restate them. No text in "
                                                  "it, and no subject where the type goes."},
                    "style": {"type": "string",
                              "description": "Visual treatment: gradient (default), "
                                             "3d-render, minimal, bold, dark. Pick 'dark' "
                                             "only for a brand that is actually dark."},
                    "layout": {"type": "string",
                               "description": "announcement (default), split, quote, stat "
                                              "or photo. Decides where the type sits, and "
                                              "the background is generated to leave that "
                                              "area clear."},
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
                    "style_from": {"type": "string",
                                   "description": "Asset id of a creative the founder "
                                                  "already approved. The new picture is "
                                                  "generated to match its palette, "
                                                  "lighting and depth of field, so a set "
                                                  "of posts looks like a set. Only "
                                                  "affects a MADE picture."},
                    "request": {"type": "string",
                                "description": "The FOUNDER's own words about the PICTURE, "
                                               "when they said any - 'a real photo behind "
                                               "the words', 'no picture, just type', 'make "
                                               "the image, do not use a screenshot'. Leave "
                                               "it out otherwise. Asking for a graphic is "
                                               "not saying anything about the picture, so "
                                               "do not put your own brief here: an empty "
                                               "request lets the creative director choose, "
                                               "which is what gives a set of posts "
                                               "different-looking creatives."},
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
                                                "post is not about the UI, describe the "
                                                "picture to generate and sit the type "
                                                "on. A material and a light is the "
                                                "safest kind - it never dates and never "
                                                "reads as stock - but a scene is allowed "
                                                "when the post genuinely calls for one. "
                                                "The one hard rule is NO WRITING in it: "
                                                "the headline is composited on top "
                                                "afterwards and generated letters "
                                                "collide with it. "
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
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "design_carousel": self._design_carousel,
            "create_video_brief": self._create_video_brief,
            "generate_video": self._generate_video,
            "design_creative": self._design_creative,
            "capture_site": self._capture_site,
            "capture_brand_from_site": self._capture_brand_from_site,
            "generate_branded_graphic": self._generate_branded_graphic,
            "generate_scene_image": self._generate_scene_image,
            "find_existing_assets": self._find_existing_assets,
            "design_qa": self._design_qa,
            "campaign_creative_set": self._campaign_creative_set,
            "adapt_asset_to_platforms": self._adapt_asset_to_platforms,
            "edit_image": self._edit_image,
            "generate_creative_concepts": self._generate_creative_concepts,
            "note_winning_creative": self._note_winning_creative,
            "creative_performance": self._creative_performance,
            "analyze_competitor_visual": self._analyze_competitor_visual,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Tool implementations ───────────────────────────────────────────────────

    #: Tools that produce an image and cannot composite a logo onto it.
    _UNBRANDED_IMAGE_TOOLS = ("design_carousel", "campaign_creative_set")

    #: The founder asking for a picture with no words on it.
    _NO_TEXT_RE = re.compile(
        r"\b(?:no|without|zero|free of)\s+(?:any\s+)?(?:text|words?|copy|typography|"
        r"lettering|headlines?|captions?)\b|\btext[- ]?free\b|\btext[- ]?less\b"
        r"|\btext\s+(?:mat|nahi|nahin)\b",
        re.I)
    #: Tools that cannot make a picture without a headline.
    _HEADLINE_TOOLS = ("generate_branded_graphic", "design_creative")

    def _wants_no_text(self, args: dict) -> bool:
        blob = " ".join(str(v) for v in (
            getattr(self, "_task", "") or "", args.get("background"), args.get("brief"),
            args.get("concept")) if v)
        return bool(self._NO_TEXT_RE.search(blob))

    def _before_dispatch(self, name: str, args: dict):
        # NO TEXT MEANS NO HEADLINE AND NO LOGO. With generate_scene_image in the list,
        # asked for "one LinkedIn image, no text", Jordan still reached for the branded
        # path, found no logo on file and asked the founder to send one - for a picture
        # that was never going to carry a mark. The brief is not where this is decided.
        if name in self._HEADLINE_TOOLS and self._wants_no_text(args):
            return (
                {"not_yet": True, "use_instead": "generate_scene_image",
                 "instruction": (
                     "Nothing was generated. The brief asks for an image with NO text, "
                     "so it needs no headline and no logo. Call generate_scene_image "
                     "RIGHT NOW with the scene (subject, setting, mood). Do not ask the "
                     "founder for a logo, a headline or permission.")},
                {"type": "note", "tool": name, "deferred": True})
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
            # THIS IS WHERE THE TWO COMPOSERS ARE CHOSEN BETWEEN. The renderer
            # (design_creative -> render_art_direction) wins when chromium is up;
            # the PIL composer (generate_branded_graphic -> compose_branded_image)
            # is what runs when it is not. Both are real and neither is dead code.
            #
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
        """The logo file for this company - re-read off our own site if it has gone.

        The logo is a FILE on the server's disk while the colours are rows in the
        database. On a host that starts every deploy on a fresh disk, the colours captured
        at onboarding survived and the logo did not - and because onboarding skips a
        capture when colours exist, nothing ever read it again. Jordan then told the
        founder "the logo isn't on file, please send it" for a site we had already read.
        So a missing file is re-fetched once per run from the website on record.
        """
        from pathlib import Path as _P
        try:
            from app.services.content.asset_generation_service import _STORAGE_ROOT
            p = _STORAGE_ROOT / self.company_id / "brand" / "logo.png"
        except Exception as e:
            log.debug(f"logo lookup failed: {e}")
            return None
        if _P(p).exists():
            return str(p)
        if getattr(self, "_logo_refetch_tried", False):
            return None
        self._logo_refetch_tried = True
        try:
            site = (self._company_website() or "").strip()
            if site:
                log.info(f"logo missing on disk for {self.company_id} - re-reading {site}")
                self._assets.fetch_brand_from_site(self.company_id, site)
        except Exception as e:
            log.warning(f"logo re-fetch failed: {e}")
        return str(p) if _P(p).exists() else None

    def _store_captured_palette(self, url: str, palette: list,
                                voice: list | None = None, *,
                                ground: str = "", ink: str = "",
                                font: str = "", terms: list | None = None,
                                facts: list | None = None) -> None:
        """Write a captured palette into the brand memory every generator already reads.

        Captured but not stored, the colours lived only in this tool's return value - so on
        the next turn Jordan had the real logo and invented the colours to go with it,
        briefing #0A74DA and #00C1D4 for a brand whose site is violet. This puts them in the
        same place `set_brand_identity` writes to, which is where the design prompts look.
        """
        if not palette and not voice and not ground:
            return
        import json as _json
        # `use` says what a colour is FOR, and it was written empty every time - which is
        # how a list of three violets reached a design prompt with nothing marked as the
        # surface. The ground goes first because it is most of what a reader sees.
        colors = []
        if ground:
            colors.append({"name": "ground", "hex": ground, "use": "background"})
        if ink:
            colors.append({"name": "ink", "hex": ink, "use": "text"})
        colors += [{"name": "", "hex": c, "use": "accent"} for c in palette]
        # WHAT WAS ALREADY KNOWN IS NOT LOST BY LOOKING AGAIN. This object is rebuilt
        # from scratch every capture, so anything a capture cannot see - a visual
        # vocabulary, an imagery note - disappears the next time anyone re-reads the
        # site. Carried forward unless this capture has something better.
        prior = self._load_brand_identity() or {}
        identity = {
            "colors": colors,
            "typography": ([{"name": font, "use": "headline and body"}] if font else []),
            "logo_rules": (f"Real logo on file, captured from {url}. Composite the file - "
                           f"never let a model draw it."),
            "imagery_style": prior.get("imagery_style") or "",
            "visual_vocabulary": prior.get("visual_vocabulary") or [],
        }
        # THEIR OWN NOUNS. Short by nature - "Deploy Studio", "MCP Protocol", "iNFT Asset
        # Standard" - and invisible to a reader that starts at eighteen characters, so
        # until now the system knew what a company sounded like and not what it made.
        if terms:
            identity["terms"] = list(terms)[:40]
        elif prior.get("terms"):
            identity["terms"] = prior["terms"]
        # NUMBERS WITH A DATE ON THEM. "7 Live Agents" is a fact while it is current: a
        # card went out saying seven after the real count had moved to six, because the
        # only place a number could come from was whoever wrote the headline.
        if facts:
            from datetime import date as _date
            identity["facts"] = {"read_on": _date.today().isoformat(),
                                 "source": url, "figures": list(facts)[:12]}
        elif prior.get("facts"):
            identity["facts"] = prior["facts"]
        # THE WORDS TRAVEL WITH THE COLOURS. Captured and dropped, they changed nothing:
        # with the logo and palette on file, a post for an on-chain agent marketplace still
        # came back saying "AI-Powered Operations". A model writes the genre it recognises
        # unless the company's own nouns are in front of it, and this memory is what every
        # generator reads before it writes.
        identity["voice"] = list(voice or [])[:10]
        fact_line = ""
        if identity.get("facts", {}).get("figures"):
            fact_line = "\nWHAT THEIR OWN PAGE SAYS TODAY (read " + \
                identity["facts"]["read_on"] + " - quote these, never a remembered " \
                "number): " + ", ".join(
                    f"{f.get('value')} {f.get('label')}"
                    for f in identity["facts"]["figures"][:8]
                    if isinstance(f, dict))
        term_line = ("\nTHEIR OWN NOUNS: " + ", ".join(identity["terms"][:24])
                     if identity.get("terms") else "")
        summary = (f"Brand visual identity (read from {url})"
                   + (f"\nGROUND (what their pages sit on): {ground}" if ground else "")
                   + (f"\nINK (their body text): {ink}" if ink else "")
                   + (f"\nTYPEFACE: {font}" if font else "")
                   + f"\nACCENTS: {', '.join(palette)}"
                   + term_line + fact_line)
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

    @staticmethod
    def _same_site(a: str, b: str) -> bool:
        """Same host, ignoring scheme, www and any path."""
        def host(u: str) -> str:
            u = (u or "").strip().lower()
            u = u.split("//", 1)[-1].split("/", 1)[0].split("?", 1)[0]
            return u[4:] if u.startswith("www.") else u
        ha, hb = host(a), host(b)
        return bool(ha) and ha == hb

    def _style_reference(self, asset_id: str) -> tuple[str, str]:
        """A picture to match, and an error if the one named cannot be matched.

        Returns (path, error). Given a finished creative it follows the `backdrop:` tag
        to the clean layer underneath, because the creative itself has the logo and the
        headline burned into it - used as a reference, both are redrawn into the new
        picture and the real logo then lands on top of a painted copy of itself.
        """
        aid = (asset_id or "").strip()
        if not aid:
            return "", ""
        rec, path, err = self._source_asset(aid)
        if err:
            return "", err
        tags = [str(x) for x in ((rec or {}).get("tags") or [])]
        backdrop = next((x.split(":", 1)[1] for x in tags if x.startswith("backdrop:")), "")
        if backdrop:
            _r2, p2, e2 = self._source_asset(backdrop)
            if not e2 and p2:
                return str(p2), ""
        if "art-direction" in tags or "branded" in tags:
            return "", (
                f"{aid[:8]} is a finished creative - its logo and headline are part of "
                f"the picture, so matching it would redraw them. Point style_from at a "
                f"piece rendered since backdrops started being recorded, or leave it out.")
        return str(path), ""

    def _is_site_capture(self, path: str) -> bool:
        """Whether this file is a photograph of a web page rather than a picture.

        Asked of the stored record, not of the pixels: a capture is written with
        platform "web" and a prompt that says where it came from, and both are facts
        rather than guesses about what an image contains.
        """
        try:
            from app.services.content.asset_generation_service import AssetGenerationService
            rows = AssetGenerationService()._db.table("creative_assets").select(
                "platform,full_prompt,prompt").eq(
                "file_path", str(path)).limit(1).execute().data or []
        except Exception as e:
            log.debug(f"could not identify the image: {e}")
            return False
        for r in rows:
            if str(r.get("platform") or "").strip().lower() == "web":
                return True
            blob = f"{r.get('full_prompt') or ''} {r.get('prompt') or ''}".lower()
            if "site capture" in blob or "screenshot of http" in blob:
                return True
        return False

    def _capture_brand_from_site(self, args: dict):
        """Take the logo and palette off the company's own site.

        The URL defaults to ours and is checked against ours. Asked to design for a
        company whose website is on file, this was called with
        https://www.examplecompany.com - invented, because the argument was required and
        nothing supplied the real one. The capture failed, the designer had no brand, and
        the piece fell through to a direction that laid our headline over a screenshot.
        """
        url = (args.get("url") or "").strip()
        ours = ""
        try:
            ours = (self._company_website() or "").strip()
        except Exception as e:
            log.debug(f"company website unavailable: {e}")
        if not url and ours:
            url = ours
        if not url:
            return self._err("capture_brand_from_site", "which site? give me the URL")
        if ours and not args.get("other_company") and not self._same_site(url, ours):
            return self._err(
                "capture_brand_from_site",
                f"{url} is not this company's site - ours is {ours}, and calling this "
                f"with no url reads it. Pass other_company=true only when a different "
                f"brand is genuinely the point, such as a competitor teardown.")
        out = self._assets.fetch_brand_from_site(self.company_id, url)
        if not out.get("success"):
            return self._err("capture_brand_from_site", str(out.get("error"))[:200])
        palette = out.get("palette") or []
        voice = out.get("voice") or []
        ground, ink = out.get("ground") or "", out.get("ink") or ""
        self._store_captured_palette(url, palette, voice, ground=ground, ink=ink,
                                     font=out.get("font") or "",
                                     terms=out.get("terms") or [],
                                     facts=out.get("facts") or [])
        # THE ONE STEP THAT IS UNDERSTANDING RATHER THAN READING, and it runs here so it
        # runs once: their ideas paired with the forms that stand for them. Stored, then
        # every brief for this company is built from the same grammar. A vocabulary
        # derived per image would be a different opinion each time.
        try:
            vocab = self._derive_visual_vocabulary()
            if vocab:
                self._merge_brand_identity({"visual_vocabulary": vocab})
        except Exception as e:
            log.warning(f"visual vocabulary step skipped: {e}")
        imagery = self._derive_imagery_style(url)
        if imagery:
            self._merge_brand_identity({"imagery_style": imagery})
        rows = ([["logo", out.get("logo_source") or "-"]]
                + ([["ground", ground]] if ground else [])
                + ([["ink", ink]] if ink else [])
                + ([["typeface", out.get("font")]] if out.get("font") else [])
                + [["colour", c] for c in palette]
                + [["their words", v[:70]] for v in voice[:5]])
        self._publish_table(f"Brand captured - {url}", ["what", "value"], rows)
        return (
            {"success": True, "site": out.get("site"), "palette": palette,
             "ground": ground, "ink": ink, "typeface": out.get("font") or "",
             "logo_saved": bool(out.get("logo_path")),
             "voice": voice[:8],
             "instruction": (
                 "Say what was found - the logo, the palette in hex, and how many of "
                 "their own sentences were captured. All of it came off their site, so "
                 "use it exactly: their colours, and THEIR WORDS for what they do. Do "
                 "not describe a colour scheme or a positioning line of your own. "
                 "design_creative can now put the real mark on a design.")},
            {"type": "brand_captured", "colors": len(palette), "agent": self.ROLE})

    def _generate_scene_image(self, args: dict):
        """A picture with no words on it, for a post whose words are in the caption.

        Every single-image tool Jordan had left asked for a headline. Told "one LinkedIn
        image, no text in the image", he stopped and asked the founder whether he could
        make up a placeholder headline - and that question went out as the post preview.
        The generator already has a no-text prompt (text_in_image=None); nothing reached it.
        """
        scene = (args.get("scene") or "").strip()
        if not scene:
            return self._err("generate_scene_image", "say what the picture should show")
        platform = (args.get("platform") or "linkedin").strip().lower()
        if platform not in _PLATFORM_DIMS:
            platform = "linkedin" if "linkedin" in platform else "general"
        _, ratio = _PLATFORM_DIMS[platform]
        asked_style = (args.get("style") or "").strip() or "general"
        palette = self._brand_palette()
        # ONE SECOND LOOK, WITH THE CRITIC'S WORDS. QA already names what is wrong with a
        # render ("generic AI tropes; floating glowing graphics") and that verdict used to
        # be the end of it - the founder got the rejected picture and an offer to redo it.
        # The critique is exactly the brief a redo needs, so it goes back to the art
        # director once. Once: a second rejection is a judgement call for the founder.
        rejected = ""
        for attempt in range(2):
            directed = self._art_direct_scene(scene, platform, rejected=rejected)
            prompt = directed.get("image_prompt") or scene
            style = asked_style if asked_style != "general" else (directed.get("style")
                                                                  or "general")
            if palette:
                prompt += (" Lean on this brand's own colours: " + ", ".join(palette[:3]) + ".")
            # NO ROBOTS. Asked for "founders delegating work to AI employees", the model
            # drew a woman at a desk beside a chrome humanoid robot - the stock picture of
            # AI that every company in the category already posts, and nothing to do with
            # how we show our own AI employees. The work is shown by what it produces.
            prompt += (" Never depict AI as a robot, android, humanoid machine, hologram, "
                       "glowing brain or circuitry. Show AI's part through its effect: work "
                       "visibly organised and moving, a calm person with time back, real "
                       "results on a screen seen at an angle so nothing on it is legible.")
            out = self._assets.generate_image(
                self.company_id,
                prompt=prompt, platform=platform, style=style, aspect_ratio=ratio,
                agent_role=self.ROLE, department_id=self._dept_id,
                tags=["scene", platform],
                text_in_image=None,      # the prompt then says: no text of any kind
            )
            if not out.get("success"):
                return self._err(
                    "generate_scene_image",
                    "Image generation failed. Quote this to the founder exactly, provider "
                    "by provider - it names what to fix: " + str(out.get("error"))[:600])
            self._fit_to_platform(out.get("file_path") or "", platform)
            qa = self._inspect_design(
                out.get("asset_id") or "", file_path=out.get("file_path") or "",
                intended_platform=platform, text_free=True)
            if qa.get("pass") or not directed or attempt:
                break
            rejected = str(qa.get("vision_review") or "").strip()[:400]
            if not rejected:
                break
        # SHOWN EITHER WAY. Recorded only on a QA pass, a failed check left the founder
        # with nothing on screen, and Jordan filled the gap by describing an image at a
        # path that did not exist. The picture goes up; the QA verdict goes beside it.
        # ONE PICTURE PER ASK. Re-rolling after a QA note, one request for "one LinkedIn
        # image" reached the founder as a four-slide carousel. A later render replaces
        # the earlier one on screen; the earlier files stay in the library.
        earlier = set(getattr(self, "_scene_asset_ids", None) or ())
        if earlier:
            self._generated_assets[:] = [
                a for a in self._generated_assets if a.get("asset_id") not in earlier]
        self._scene_asset_ids = earlier | {out["asset_id"]}
        self._record_asset(asset_id=out["asset_id"], platform=platform, prompt=scene)
        return (
            {"success": True, "asset_id": out.get("asset_id"),
             "file_path": out.get("file_path"), "platform": platform,
             "concept": directed.get("concept") or "",
             "qa_pass": qa.get("pass"),
             "qa_issues": qa.get("vision_review") if not qa.get("pass") else "",
             "instruction": (
                 "The image is generated and stored, with no text on it. Say in one line "
                 "what it shows and, if a concept is given, the idea behind it. "
                 + ("QA passed; it can go with the post. " if qa.get("pass") else
                    "QA flagged it; show it, name the issue in one line, and offer to "
                    "redo it. Do NOT generate another one unless the founder asks. ")
                 + "Do not claim it was posted, and do not paste its URL or asset id - "
                   "the picture itself is shown below your reply.")},
            {"type": "scene_image",
             "asset_id": out.get("asset_id") if qa.get("pass") else None,
             "qa_pass": qa.get("pass"), "agent": self.ROLE})

    #: Styles _build_image_prompt knows how to describe; anything else is dropped.
    _SCENE_STYLES = ("photo-realistic", "illustrated", "3d-render", "flat-vector", "minimal",
                     "bold", "dark", "gradient", "playful", "corporate")

    def _art_direct_scene(self, scene: str, platform: str, *, rejected: str = "") -> dict:
        """Turn a topic into a picture only THIS company could post.

        The scene Jordan wrote went to the image model as-is, with three hex codes on the
        end. Asked for "why founders should delegate to AI employees" it drew a man in a
        blazer at a monitor of glowing dashboards - the first picture anyone in the
        category reaches for, fit for any competitor's feed, and saying nothing that the
        company itself says. The strategy, the site's own sentences and the imagery
        direction were all on file; none of it reached the picture. This step is where
        they do. Never raises: with no answer, the scene goes through as written.
        """
        try:
            self._emit_orch(event="activity",
                            message=f"{self.node.get('name') or 'Jordan'} (creative designer): "
                                    "art-directing the image")
        except Exception:
            pass
        # The brand's own forms for its own ideas, derived once from the site and kept in
        # the identity. Read whole from the identity: through memory recall they arrive
        # clipped to a snippet, which is how the art director never saw them.
        vocab_block = ""
        try:
            ident = self._load_brand_identity() or {}
            imagery = (ident.get("imagery_style") or "").strip()
            if imagery:
                vocab_block += ("THIS BRAND'S IMAGERY DIRECTION - read off its own site. It "
                                "decides how the picture is rendered; follow it over the image "
                                "model's default photographic look:\n" + imagery + "\n\n")
            vocab = ident.get("visual_vocabulary") or []
            lines = [f"- {v.get('idea')}: {v.get('form')}" for v in vocab
                     if isinstance(v, dict) and v.get("idea") and v.get("form")]
            if lines:
                vocab_block += ("THIS BRAND'S VISUAL VOCABULARY - the forms it has chosen for "
                               "its own ideas. When the request touches one of these ideas, "
                               "build the picture from its form:\n" + "\n".join(lines[:10])
                               + "\n\n")
        except Exception:
            pass
        redo = (f"A FIRST RENDER WAS REJECTED BY REVIEW: {rejected}\nDo not make a variant "
                "of it. Take a different idea that avoids what the reviewer named.\n\n"
                if rejected else "")
        try:
            data = self._llm_json_ctx(
                "You are the art director for this company. Below is a request for an image "
                "with no text in it. Decide what the picture shows.\n\n"
                f"REQUEST: {scene}\nPLACEMENT: {platform} feed\n\n"
                + vocab_block + redo +
                "Principles:\n"
                "- The request is usually a topic, not a picture. Find the image that makes "
                "THIS company's point of view on that topic visible - what it claims, in the "
                "strategy and its own sentences above, that others in its category do not.\n"
                "- Ownership test: if a competitor posted this image, would it fit their feed "
                "just as well? Then it is stock. Rework it until the answer is no.\n"
                "- The first depiction anyone would reach for is the one every feed already "
                "has. Prefer an idea - a visual metaphor, a telling moment, a contrast - over "
                "a literal illustration of the topic.\n"
                "- One subject, one idea, readable at thumbnail size while scrolling.\n"
                "- The brand's imagery direction and palette are the visual language: mood, "
                "light, materials, style - not a tint laid over a generic scene.\n"
                "- Nothing that pretends to be the real product: no invented screens, "
                "dashboards or UI passed off as theirs. No words, letters, numbers or logos.\n"
                "- Show the work through physical, believable things. Beams, pulses, glows "
                "and floating diagrams standing in for software are the look that review "
                "rejects as generic.\n"
                "- The imagery direction describes a look to carry into a full-frame picture. "
                "Interface details it mentions (how a site crops a headshot, its cards) are "
                "not a frame for the image.\n"
                "- If the request already describes the picture exactly, keep its subject and "
                "only direct how it is shot.\n\n"
                "Return JSON: {\"concept\": \"the idea in one plain sentence\", "
                "\"image_prompt\": \"what the image model should draw: subject, setting, "
                "composition, lighting, style - 60 to 110 words\", "
                f"\"style\": \"one of {', '.join(self._SCENE_STYLES)}\"}}",
                recall_query=f"brand positioning visual identity {scene[:60]}",
                max_tokens=700,
                critique_copy=False,
            ) or {}
        except Exception as e:
            log.info(f"art direction skipped: {e}")
            return {}
        prompt = str(data.get("image_prompt") or "").strip()
        if len(prompt) < 40:
            return {}
        style = str(data.get("style") or "").strip().lower()
        return {"image_prompt": prompt[:1200],
                "concept": str(data.get("concept") or "").strip()[:240],
                "style": style if style in self._SCENE_STYLES else ""}

    @staticmethod
    def _fit_to_platform(file_path: str, platform: str) -> None:
        """Centre-crop to the platform's exact size and save as a real PNG, in place.

        The image models only draw a fixed set of ratios - LinkedIn's 1.91:1 comes back
        as 16:9 - and some return JPEG bytes under our .png name. QA then failed every
        LinkedIn scene on aspect, or read the file as unreadable, and nothing was shown.
        """
        if not file_path or platform not in _PLATFORM_DIMS:
            return
        try:
            from PIL import Image
            tw, th = (int(v) for v in _PLATFORM_DIMS[platform][0].split("x"))
            with Image.open(file_path) as im:
                im = im.convert("RGB")
                w, h = im.size
                want = tw / th
                if w / h > want:
                    nw = round(h * want)
                    box = ((w - nw) // 2, 0, (w - nw) // 2 + nw, h)
                else:
                    nh = round(w / want)
                    box = (0, (h - nh) // 2, w, (h - nh) // 2 + nh)
                im.crop(box).resize((tw, th), Image.LANCZOS).save(file_path, format="PNG")
        except Exception as e:
            log.warning(f"could not fit {file_path} to {platform}: {e}")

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
        # Chosen once and used by both passes: the background has to be told what the
        # composer is about to do to it.
        layout = (args.get("layout") or "announcement").strip()
        style = (args.get("style") or "").strip() or "general"

        # THE BRAND'S OWN COLOURS, NOT A FIXED MOOD. style was pinned to "dark" here,
        # which appends "dark background, moody lighting, dramatic shadows" to the
        # prompt - and that then argued with the brand hexes in the same prompt and won:
        # a company whose identity is pale lavender got a crimson scene in deep shadow.
        # The palette capture_brand_from_site already stored is ordered strongest first,
        # so the leading few are the colours the site actually repeats.
        palette = self._brand_palette()
        scene = background
        if palette:
            scene += (" Use this brand's own colours and no others: "
                      + ", ".join(palette[:3]) + ".")
        # AND THE BACKGROUND IS TOLD WHERE THE WORDS WILL GO - see brand_layouts. Without
        # it both passes draw into the same rectangle and the headline lands on top of
        # the subject.
        from app.services.content.brand_layouts import clear_zone_note
        scene += " " + clear_zone_note(layout)

        bg = self._assets.generate_image(
            self.company_id,
            prompt=scene,
            platform=platform, style=style, aspect_ratio=ratio,
            agent_role=self.ROLE, department_id=self._dept_id,
            tags=["branded-background"],
            text_in_image=None,      # the words go on afterwards, sharp and correct
        )
        if not bg.get("success"):
            return self._err("generate_branded_graphic",
                             f"background failed: {str(bg.get('error'))[:160]}")

        surface = self._brand_surface()
        out = self._assets.compose_branded_image(
            self.company_id,
            background_path=bg.get("file_path"),
            logo_path=logo,
            layout=layout,
            palette=palette,
            # What their own pages are painted, so the card looks like it came from the
            # same company as the site rather than from a house style.
            ground_hex=surface.get("ground") or "",
            ink_hex=surface.get("ink") or "",
            kicker=(args.get("kicker") or "").strip(),
            headline=headline,
            subline=(args.get("subline") or "").strip(),
            accent_hex=(args.get("accent_hex") or "#ffffff").strip(),
            agent_role=self.ROLE, department_id=self._dept_id,
        )
        if not out.get("success"):
            return self._err("generate_branded_graphic", str(out.get("error"))[:200])
        qa = self._inspect_design(
            out.get("asset_id") or "", file_path=out.get("file_path") or "",
            intended_platform=platform)
        if qa.get("pass"):
            self._record_asset(asset_id=out["asset_id"], platform=platform, prompt=headline)
        return (
            {"success": True, "asset_id": out.get("asset_id"),
             "file_path": out.get("file_path"),
             "size": f"{out.get('width')}x{out.get('height')}",
             "logo_used": out.get("logo_used"),
             "qa_pass": qa.get("pass"),
             "qa_issues": qa.get("vision_review") if not qa.get("pass") else "",
             "instruction": (
                 "The graphic is generated and stored, with the real logo on it. Say what "
                 "it shows and what the headline reads. "
                 + ("QA passed; it can ship. " if qa.get("pass") else
                    "QA failed; treat this as a preview and revise before publishing. ")
                 + "Do not claim it was posted.")},
            {"type": "branded_graphic",
             "asset_id": out.get("asset_id") if qa.get("pass") else None,
             "qa_pass": qa.get("pass"), "agent": self.ROLE})

    def _brand_palette(self) -> list[str]:
        """The brand's ACCENTS, from the identity capture_brand_from_site stored.

        Accents, not every colour on file: the ground and the ink are now stored here too,
        and callers slice the front of this list into image prompts and canvases. A ground
        arriving where an accent is expected is how a background colour becomes the colour
        of the subject. Captures made before colours carried a role have none marked, and
        for those this returns the whole list exactly as it always did.
        """
        ident = self._load_brand_identity() or {}
        colors = [c for c in (ident.get("colors") or [])
                  if isinstance(c, dict) and c.get("hex")]
        accents = [c["hex"] for c in colors if c.get("use") == "accent"]
        return accents or [c["hex"] for c in colors]

    def _brand_surface(self) -> dict:
        """The ground and the ink, when the capture recorded which was which.

        Older captures stored every colour with an empty `use`, so this comes back empty
        for them rather than guessing - a wrong ground is worse than none, because it is
        applied with confidence.
        """
        ident = self._load_brand_identity() or {}
        out: dict = {}
        for c in (ident.get("colors") or []):
            if not isinstance(c, dict) or not c.get("hex"):
                continue
            if c.get("use") == "background" and "ground" not in out:
                out["ground"] = c["hex"]
            elif c.get("use") == "text" and "ink" not in out:
                out["ink"] = c["hex"]
        fonts = [t.get("name") for t in (ident.get("typography") or [])
                 if isinstance(t, dict) and t.get("name")]
        if fonts:
            out["font"] = fonts[0]
        return out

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
        # WHAT THE FOUNDER ACTUALLY SAID - AND ONLY THAT. A request like "a real picture
        # behind the words, not a flat colour" has to reach the one component whose job
        # is the picture, so there is a channel for it.
        #
        # `_task` is the brief this piece was commissioned with, and it is the ONLY place
        # a founder's picture instruction survives when it arrives through a delegation:
        # told in detail to make "a packed launch crowd at night, confetti, a violet
        # skyline", the description reached Alex's task, reached Jordan's task, and then
        # stopped - because nothing carried it into the tool call and the Director was
        # handed an empty request.
        #
        # It was removed once, for the opposite failure: read as the founder's own words,
        # the director's ordinary sub-task ("Create branded image for the X post") became
        # a demand for a photograph, every direction collapsed to `photo`, and three posts
        # came back as one screenshot. That was a gap in the Director's brief rather than
        # a reason to withhold the text - it now knows that asking for a graphic says
        # nothing about the picture, while a description of a scene says everything. So
        # the text goes back, and the component whose job this is decides what it means.
        # An explicit `request` argument still wins when a caller has the founder's words.
        surface = self._brand_surface()
        return direct(
            content,
            brand_voice=voice,
            palette=self._brand_palette(),
            ground=surface.get("ground") or "",
            ink=surface.get("ink") or "",
            typeface=surface.get("font") or "",
            # WHAT THE COMPANY WAS UNDERSTOOD TO BE, read once at signup and carried into
            # every brief since - see _derive_visual_vocabulary.
            vocabulary=(self._load_brand_identity() or {}).get("visual_vocabulary") or [],
            figures=self._dated_figures(),
            # THE STRATEGY THE WRITERS ALREADY HAVE. Jordan's own prompt carries it and
            # the Director's did not, so the picture could be right about the product and
            # silent about why the company exists.
            stands_for=self._stands_for(),
            site_url=site,
            platform=(args.get("platform") or "").strip(),
            request=(args.get("request") or getattr(self, "_task", "") or "").strip(),
            llm_json=self.llm_json,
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
                      platform: str = "linkedin", only: str = "",
                      style_ref: str = "") -> dict:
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
            from app.core.config import IMAGE_PROVIDER
            from app.services.content.asset_generation_service import (
                AssetGenerationService,
            )
            # 0G engraves letters even when the prompt forbids them. Live: two extra
            # generates plus vision QA timed out the founder stream. CSS ground is
            # next in the resolver and is the card that actually looks like the brand.
            drawn = AssetGenerationService._resolve_image_provider()
            if IMAGE_PROVIDER == "zerog" or drawn == "zerog":
                log.info("skipping 0G photo backdrop - it letters the frame; CSS ground next")
                return None
            hexes = [c for c in (self._brand_palette() or []) if str(c).startswith("#")][:3]

            # A BODY DESCRIBED AS A MATERIAL. The brief that produced a human figure on a
            # card about software said "polished glass-like humanoid form" in MATERIAL,
            # three lines above "no figures of any kind" - and the generator followed the
            # specific instruction over the generic one, which is the right way to read a
            # contradiction. Caught in the words, before an image is paid for; the vision
            # check below still covers a figure that arrives unannounced.
            if not need.get("people"):
                from app.services.content.brand_fidelity import figure_words_in
                named_body = figure_words_in(prompt)
                if named_body:
                    log.warning(f"brief asks for {named_body} while people is false - "
                                f"rewriting it as an object")
                    prompt = (
                        f"{prompt}\n"
                        f"CORRECTION: the description above names {', '.join(named_body)}. "
                        f"There is to be no body, no figure and nothing humanoid in this "
                        f"frame. Draw the same idea as an OBJECT or a MATERIAL - a form, a "
                        f"structure, a surface - with no anatomy of any kind.")

            # A SURFACE THAT WANTS LETTERING. The briefs got specific about what each
            # company actually makes - which is the point - and specific subjects come
            # with screens on them: "a screen glowing with payroll data", "a sensor
            # panel displaying a live readout". The frame forbids characters because no
            # generator can spell them, so the machine stays and the glass goes dark.
            from app.services.content.brand_fidelity import lettered_surface_words_in
            lettered = lettered_surface_words_in(prompt)
            if lettered:
                log.warning(f"brief names {lettered} in a frame that carries no letters - "
                            f"keeping the object, emptying the surface")
                prompt = (
                    f"{prompt}\n"
                    f"CORRECTION: the description above names {', '.join(lettered)}. "
                    f"NOTHING in this frame may signify - it may only exist. A screen is "
                    f"dark or shows one field of colour; a panel is blank; a surface is "
                    f"unmarked. Anything named as an icon, symbol or glyph becomes a "
                    f"plain physical form with no meaning attached - a shape, a volume, "
                    f"a material - never a mark that stands for something, because that "
                    f"is drawn as broken type. Keep the objects themselves; they belong "
                    f"in the frame. The words for this piece are set in real type "
                    f"afterwards.")

            # SAID FOR THIS PICTURE, NOT ONCE IN THE BRIEF. The rule about varying what
            # sits inside a repeated container is in the Director's own instructions and
            # the last generation ignored it - seven identical modules for a registry of
            # different agents, which reads as servers. The corrections that hold are the
            # ones appended here, against this subject.
            if need.get("distinct_set"):
                prompt = (
                    f"{prompt}\n"
                    f"THESE ARE DIFFERENT THINGS, NOT ONE THING REPEATED. The housing or "
                    f"arrangement stays regular - same frame, same spacing, same light - "
                    f"and each occupant is VISIBLY its own: vary the profile, the "
                    f"proportion, the surface, the finish. One ribbed, one smooth, one "
                    f"faceted, one rounded. Identical copies read as infrastructure; "
                    f"these are meant to read as a set of distinct things held in one "
                    f"system.")

            def _ask(extra: str = ""):
                return self._backdrop(
                    prompt=prompt, width=width, height=height, hexes=hexes,
                    platform=platform, style_ref=style_ref,
                    allow_people=bool(need.get("people")), extra=extra)

            gen = _ask()
            if not (gen and gen.get("success") and hexes):
                return gen if (gen and gen.get("success")) else None

            # THE PALETTE WAS BRIEFED AND NEVER VERIFIED. The brief for a violet brand
            # said "Colour is drawn from #6f35b2, #ac64f7" and a cobalt disc came back;
            # the only check that reads the pixels asks whether visible TEXT names
            # another company. See brand_fidelity - it is arithmetic on the pixels, costs
            # no call, and declines to judge a piece with no large coloured area, since a
            # cream ground with dark type is right and its only saturated pixels are the
            # mark.
            from app.services.content.brand_fidelity import (colour_note,
                                                              colour_verdict,
                                                              has_lettering,
                                                              has_people)

            # A WORD NOBODY WROTE. Three layers forbid lettering - the brief at length,
            # the backdrop prompt in one line, the vocabulary filtered for anything that
            # could carry type - and a card still came back with "Muia Coct" across the
            # top, after a badge reading "ac64f" and a disc stamped B. Every layer said
            # it; nothing looked. This looks, and it runs before the figure check because
            # a figure is off-brand while a nonsense word is simply broken.
            lettered = has_lettering(gen.get("file_path") or "")
            if lettered:
                if (gen.get("provider") or "").lower() == "zerog":
                    log.error("0G backdrop came back lettered - skipping retry, "
                              "falling back to a designed ground")
                    return None
                log.warning("backdrop came back with lettering in it - asking once more "
                            "without it")
                again = _ask("THE LAST ATTEMPT PUT WRITING IN THE FRAME - letters, a "
                             "word or a number, which came out as nonsense because no "
                             "generator can spell. There must be NO type anywhere: not "
                             "on the object, not on a surface, not floating, not partial "
                             "or cut off at an edge. Only material, structure and light.")
                if again and again.get("success"):
                    if has_lettering(again.get("file_path") or "") is not True:
                        gen = again
                    else:
                        log.error("lettering again on the second attempt - refusing the "
                                  "backdrop, falling back to a designed ground")
                        return None
                else:
                    return None
            elif lettered is None:
                log.info("lettering check unavailable for this backdrop")

            # A PERSON NOBODY ASKED FOR. The prompt forbids figures in as many words and
            # this generator drew a translucent human body on a card about software -
            # the same way it letters a hex into a frame that forbids writing. Stated
            # twice already; checking the result is what worked for colour.
            if not need.get("people"):
                found = has_people(gen.get("file_path") or "")
                if found:
                    log.warning("backdrop came back with a human figure in it - "
                                "asking once more without one")
                    again = _ask("THE LAST ATTEMPT PUT A HUMAN FIGURE IN THE FRAME. "
                                 "There must be no body, no silhouette, no hands, no "
                                 "humanoid or android form of any kind. Draw the OBJECT "
                                 "or the material, alone.")
                    if again and again.get("success"):
                        if has_people(again.get("file_path") or "") is not True:
                            gen = again
                        else:
                            log.error("a figure again on the second attempt - refusing "
                                      "the backdrop, falling back to a designed ground")
                            return None
                    else:
                        return None
                elif found is None:
                    # Could not look. Says so rather than passing it as clean.
                    log.info("people check unavailable for this backdrop")

            verdict = colour_verdict(gen.get("file_path") or "", hexes)
            if verdict and verdict.get("off_brand"):
                log.warning(
                    f"backdrop came back {verdict['degrees_off']}deg off the brand "
                    f"(hue {verdict['hue']}, {int(verdict['share'] * 100)}% of frame) - "
                    f"asking once more")
                again = _ask(colour_note(verdict, hexes))
                if again and again.get("success"):
                    second = colour_verdict(again.get("file_path") or "", hexes)
                    # Keep whichever landed closer; a newer miss is not an improvement.
                    if (not second or not second.get("off_brand")
                            or second["degrees_off"] < verdict["degrees_off"]):
                        gen, verdict = again, second
                    else:
                        log.info("second attempt was no closer - keeping the first")
                if verdict and verdict.get("off_brand"):
                    # REFUSED, NOT SHIPPED. Asked twice with the miss quoted back, the
                    # generator returned a blue bottle for a violet brand and the photo
                    # direction bled it to all four edges, taking the brand's cream ground
                    # with it. Returning nothing sends this to the designed-ground path -
                    # the one that made the cards that actually look like the company -
                    # which the resolver already falls to when no image is produced.
                    log.error(
                        f"backdrop refused: {verdict['degrees_off']}deg off the brand "
                        f"after two attempts (hue {verdict['hue']}, "
                        f"{int(verdict['share'] * 100)}% of frame). Falling back to a "
                        f"designed ground - the generator would not honour the palette.")
                    return None
            # A FRAME WITH NOTHING IN IT IS NOT A BACKDROP. After the people check threw
            # out the first render, the fallback provider returned a near-flat brown field
            # (35 KB at 2400px); it passed every check above because a blank frame has no
            # figure and no wrong hue, and it shipped as half of the card - a blurred brown
            # panel beside the headline. Measured, not judged: too little variation means
            # nothing was drawn, and the designed ground is the better half.
            if gen.get("success") and self._nearly_blank(gen.get("file_path") or ""):
                log.error("backdrop came back nearly blank - falling back to a designed ground")
                return None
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


    @staticmethod
    def _nearly_blank(path: str) -> bool:
        """True when an image is close to a flat field - no subject, no texture.

        Detail measured on a small greyscale copy: the mean absolute difference between
        neighbouring pixels. A photograph or illustration has edges everywhere; a smooth
        gradient or an empty field has almost none. Never raises; unreadable is not blank.
        """
        try:
            from PIL import Image
            with Image.open(path) as im:
                g = im.convert("L").resize((96, 64))
                px = list(g.getdata())
            w = 96
            diffs = [abs(px[i] - px[i + 1]) for i in range(len(px) - 1) if (i + 1) % w]
            diffs += [abs(px[i] - px[i + w]) for i in range(len(px) - w)]
            return (sum(diffs) / max(1, len(diffs))) < 1.5
        except Exception:
            return False

    @staticmethod
    def _palette_words(hexes: list) -> str:
        """The palette as words. NEVER as hex.

        A backdrop came back with "AC64F" lettered across it in the same prompt that
        forbids writing: the generator read "#ac64f7" as a string to draw. It does not
        honour hex as colour either - measured 51.8 and 39.8 degrees off, twice running -
        so the code is pure harm here. Words are the form it can follow, and no word in
        the prompt looks like something to letter.

        Hex stays everywhere it IS honoured: the drawn grounds, the HTML directions, the
        composed cards. Those are code reading a colour, not a model reading a prompt.
        """
        from app.services.content.brand_fidelity import palette_words
        return palette_words(hexes)

    def _backdrop(self, *, prompt: str, width: int, height: int, hexes: list,
                  platform: str, style_ref: str | None, allow_people: bool,
                  extra: str = "") -> dict | None:
        """Generate one background. `extra` is appended when asking a second time.

        Written once and called twice on purpose: a retry that rebuilds the prompt from
        memory is a second prompt, and the two drift.
        """
        from app.core.config import IMAGE_PROVIDER
        from app.services.content.asset_generation_service import AssetGenerationService
        drawn = AssetGenerationService._resolve_image_provider()
        if IMAGE_PROVIDER == "zerog" or drawn == "zerog":
            log.info("skipping 0G _backdrop - it letters, and the 180s HTTP hang "
                     "blocks the founder stream")
            return None
        return self._assets.generate_image(
            self.company_id,
            prompt=(
                # The scene is whatever was asked for. Two things are added rather than
                # requested: generated TEXT is always refused, because type is composited
                # on afterwards - and PEOPLE are refused unless the Director answered that
                # the founder asked for them. That answer is `asset_need.people`; told in
                # the prompt not to draw an abstract noun as a person, it drew one twice
                # anyway, so the instruction is applied here instead of hoped for.
                f"{prompt}\n"
                + ("" if allow_people else
                   "No people and no figures of any kind in the frame - not a "
                   "silhouette, not a hand, not a crowd.\n")
                + "No writing, no letters, no numbers, no logos and no symbols "
                  "anywhere in the frame - type is placed over this afterwards.\n"
                + (f"Colour is drawn from {self._palette_words(hexes)}. " if hexes else "")
                + (f"\n{extra}" if extra else "")
            ),
            platform=platform,
            # NO STYLE HINT, BECAUSE THE BRIEF IS THE STYLE. Two fixed instructions used
            # to close every prompt - "Broad shapes, deep shadow, one source of light."
            # from here, and "Clean, minimal design with lots of whitespace. Simple
            # geometry." from style="minimal" - and together they are a complete art
            # direction that nobody chose for the piece. It is also the art direction that
            # kept coming back: one simple form, one lamp, a lot of empty floor, and a
            # near-black frame for a company whose own site is warm cream.
            #
            # They lose to nothing, because they arrive AFTER the brief and sound more
            # specific: a brief asking for rim light and a gentle fill is answered by "one
            # source of light" four lines later. "minimal design" also carries the word
            # the brief bans outright, for pulling the generator toward flat vector art.
            #
            # The Director names material, light, lens, composition and ground, per piece.
            # `general` is the existing way to say "add no style hint".
            style="general",
            # MATCH AN APPROVED PIECE WHEN ASKED TO. This is the free half of what a paid
            # custom style sells: one look, approved once, carried across a set.
            reference_image_path=style_ref or None,
            dimensions=f"{width}x{height}",
            agent_role=self.ROLE, department_id=self._dept_id,
            tags=["resolved", "ai-backdrop"], text_in_image=None,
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

        # DESIGNED AS A WHOLE CANVAS FIRST - see canvas_designer. The composer below lays
        # words on one half of a fixed frame beside a generated metaphor; this briefs the
        # frame the way a designer would, from the product understanding and the brand's
        # own site. An explicit direction or screenshot from the caller keeps the composer,
        # and so does any failure here: the composer is the fallback, not a competitor.
        if not args.get("art_direction") and not args.get("screenshot_asset_id"):
            try:
                from app.services.content.canvas_designer import design as design_canvas
                self._emit_orch(event="activity",
                                message=f"{self.node.get('name') or 'Jordan'} (creative "
                                        "designer): designing the canvas")
                canvas = design_canvas(
                    self, headline=headline,
                    content=(args.get("content") or "").strip() or headline,
                    platform=(args.get("platform") or "linkedin").strip(),
                    request=(args.get("request") or "").strip())
            except Exception as e:
                log.warning(f"designed canvas failed, using the composer: {e}")
                canvas = {}
            if canvas.get("success"):
                platform = (args.get("platform") or "linkedin").strip().lower()
                if canvas.get("qa_pass"):
                    self._record_asset(asset_id=canvas["asset_id"], platform=platform,
                                       prompt=canvas.get("headline") or headline)
                return (
                    {"success": True, "asset_id": canvas["asset_id"],
                     "art_direction": "designed-canvas",
                     "file_path": canvas.get("file_path"),
                     "visual_idea": canvas.get("idea"),
                     "headline_used": canvas.get("headline"),
                     "qa_pass": canvas.get("qa_pass"),
                     "qa_issues": canvas.get("qa_issues") or "",
                     "instruction": (
                         "Designed and stored. Say in one line what it shows and the "
                         "headline it carries. "
                         + ("QA passed - every word reads exactly as written; it can ship."
                            if canvas.get("qa_pass") else
                            "QA flagged it: " + str(canvas.get("qa_issues"))[:160]
                            + ". Treat it as a preview and offer a redo.")
                         + " Do not claim it was posted, and do not paste its id.")},
                    {"type": "creative_designed",
                     "asset_id": canvas["asset_id"] if canvas.get("qa_pass") else None,
                     "qa_pass": canvas.get("qa_pass"), "direction": "designed-canvas",
                     "agent": self.ROLE})

        # THE DIRECTOR COSTS A CALL, SO IT RUNS ONLY ONCE THE PIECE WILL EXIST. Briefing
        # above the copy gate meant every rejected headline paid for a brief that was
        # thrown away, and the rewrite paid for it again. Nothing before this point needs
        # a direction, so nothing before this point asks for one.
        brief = self._creative_brief({
            "content": (args.get("content") or "").strip() or headline,
            "headline": headline,
            "subline": (args.get("subline") or "").strip(),
            "platform": (args.get("platform") or "").strip(),
            # Only what the founder said about the picture - see _creative_brief.
            "request": (args.get("request") or "").strip(),
        })
        direction = (args.get("art_direction") or brief.get("direction")
                     or "editorial").strip().lower()
        # ENFORCE ON THE VALUE THAT IS ACTUALLY USED. normalize_brief already moves a
        # pictureless direction aside when the founder asked for a picture - and it made
        # no difference, because the tool arg wins on the line above and Jordan had
        # passed "editorial". A rule that binds the brief and not the render binds
        # nothing. The founder's own instruction outranks the agent's argument.
        #
        # NARROWED TO THE CASE IT WAS WRITTEN FOR. It fired whenever the brief said a
        # picture was wanted, and `founder_asked` is inferred from whatever text is in
        # `_task` - which, when Jordan runs under the Marketing director, is the
        # director's own sub-task ("Create branded image for the X post"), not the
        # founder speaking. So an ordinary internal brief was read as a demand for a
        # photograph, every direction collapsed to `photo`, and three posts in a set came
        # back as the same screenshot. The Director already reads the request and the
        # rule; overriding its answer is second-guessing the component whose whole job
        # this is. What it cannot see is Jordan's own art_direction argument, and that is
        # the only thing left to override.
        if (args.get("art_direction")
                and (brief.get("asset_need") or {}).get("founder_asked") in (
                    "picture", "generated_picture")
                and direction not in DIRECTIONS_PICTURE_LED):
            direction = "photo"
        params = args.get("composition_params")
        if not isinstance(params, dict):
            params = brief.get("composition_params") or {}

        shot_path = None
        backdrop_id = ""
        ref = (args.get("screenshot_asset_id") or "").strip()
        if ref:
            _rec, path, err = self._source_asset(ref)
            if err:
                return self._err("design_creative", err)
            shot_path = str(path)

        platform = (args.get("platform") or "linkedin").strip()
        style_ref, ref_err = self._style_reference(args.get("style_from") or "")
        if ref_err:
            return self._err("design_creative", ref_err)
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
            # ONE PLACE BUILDS THIS PROMPT. `_backdrop` exists precisely so a second
            # caller cannot write its own from memory - "the two drift", says its
            # docstring - and this branch had drifted in every way the docstring warns
            # about: a fixed art direction that flattened every scene, and an explanation
            # about type sitting over the picture under a veil, which stopped being true
            # when `editorial` and `spotlight` were given a picture half of their own.
            #
            # THE SCENE IS THE CALLER'S. This used to wrap whatever was asked for in
            # "Abstract ... no subject: no people, no objects that can be named", so a
            # brief describing a launch crowd came back as a texture. That was an
            # aesthetic policy and the founder has taken it off; the one constraint that
            # stays is technical, and it lives in `_backdrop` with the rest.
            hexes = [c for c in (self._brand_palette() or []) if str(c).startswith("#")][:3]
            # ONLY WHEN THERE IS NOWHERE ELSE TO PUT IT. Forcing `photo` unconditionally
            # locked a piece into a full-bleed photograph even where the direction chosen
            # for it has a picture half - which is now most of them.
            if direction not in DIRECTIONS_WITH_PICTURE:
                direction = "photo"
            gen = self._backdrop(
                prompt=backdrop, width=w, height=h, hexes=hexes, platform=platform,
                style_ref=style_ref,
                allow_people=bool((brief.get("asset_need") or {}).get("people")),
            ) or {}
            if gen.get("success"):
                shot_path = gen.get("file_path")
                resolved_source = "ai"
            else:
                # A MISSING BACKDROP IS NOT A MISSING CARD. Live: 0G hung 180s here
                # (sync httpx on the async stream, so the chat timeout could not even
                # fire), then the whole design_creative errored. Brand ground still
                # renders the headline.
                log.warning(
                    "ai backdrop failed (%s) - rendering on brand ground",
                    str(gen.get("error") or "empty")[:120],
                )
                shot_path = None
                resolved_source = "brand ground (ai backdrop failed)"
        # The BRIEF is clamped for this too, but the direction actually rendered can
        # differ from the one briefed - a founder naming art_direction overrides it
        # after the fact. So the final direction, not the brief, decides.
        elif not shot_path and direction in DIRECTIONS_WITH_PICTURE:
            need = brief.get("asset_need") or {}
            resolved = self._resolve_need(
                need, width=w, height=h, platform=platform, style_ref=style_ref,
                # Told to make it, make it - do not go shopping first.
                only="ai" if need.get("founder_asked") == "generated_picture" else "")
            shot_path = resolved.get("path")
            backdrop_id = str(resolved.get("asset_id") or "")
            resolved_source = resolved.get("source") or "none"
        elif not shot_path:
            resolved_source = "not needed - this direction is type on a ground"
        else:
            resolved_source = "provided"

        # A SCREENSHOT IS NOT A PHOTOGRAPH. `photo` bleeds its image to all four edges
        # and lays the headline over it, which works because a photograph has quiet
        # regions and no words of its own. A web page has neither: our headline landed
        # across the site's own stat row, argued with the site's own H1, and the page was
        # cut mid-section at the bottom. `product` is the direction built for this - it
        # clips the capture into a frame and gives the copy its own half - so the swap is
        # made here rather than asked for, because which direction suits which image is
        # not a matter of taste.
        if direction == "photo" and shot_path and self._is_site_capture(shot_path):
            log.info("site capture in a photo frame - rendering as product instead")
            direction = "product"

        photo_treatment = None
        if direction == "photo" and shot_path:
            from app.services.content.art_directions import analyze_photo
            photo_treatment = analyze_photo(shot_path)

        def render_once(hint):
            p = self._apply_qa_fix(params, hint) if hint else dict(params or {})
            return self._assets.render_art_direction(
                self.company_id, direction=direction, width=w, height=h,
                palette=self._brand_palette(), logo_path=logo, screenshot_path=shot_path,
                # What their own pages are painted. Without it every direction here
                # opened on a hardcoded near-black, whatever the brand looked like.
                ground_hex=(self._brand_surface().get("ground") or ""),
                ink_hex=(self._brand_surface().get("ink") or ""),
                typeface=(self._brand_surface().get("font") or ""),
                # THE KICKER IS THE BRAND'S NAME, AND THAT IS A FACT ON FILE, NOT
                # SOMETHING TO WRITE. Left to the agent it came back "YOURCOMPANY" -
                # a placeholder set beside the real logo, on an asset meant to ship.
                # Any small label the piece wants is what `eyebrow` is for.
                kicker=(self._company_name() or args.get("kicker") or "").strip(),
                # The platform this was asked for, so a post can later be paired with
                # ITS image. Recorded as "general", an X creative and a LinkedIn one
                # were indistinguishable and the same graphic went out under both.
                platform=platform,
                backdrop_asset_id=backdrop_id,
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
        qa = loop.get("qa") or {}
        if qa.get("pass"):
            self._record_asset(asset_id=out["asset_id"], platform=platform, prompt=headline)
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
             "qa_issues": qa.get("vision_review") if not qa.get("pass") else "",
             "instruction": ("Rendered and stored, with the real logo and the exact "
                             "headline. Say which direction it uses and what it reads. "
                             + ("QA passed; it can ship." if qa.get("pass") else
                                "QA failed. This is a preview needing revision; do not "
                                "offer it as a publish-ready social asset. Say what failed.")
                             + " Do not claim it was posted.")},
            {"type": "creative_designed", "asset_id": out.get("asset_id") if qa.get("pass") else None,
             "qa_pass": qa.get("pass"),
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
                "No video provider is configured (GEMINI_API_KEY or ZEROG_API_KEY). Offer the storyboard "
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

    def _derive_imagery_style(self, url: str) -> str:
        """How this brand renders things, read off a picture of its own site.

        `imagery_style` was a field every generator read and nothing ever wrote - carried
        forward from capture to capture as an empty string. The palette and the words came
        off the stylesheet and the HTML, but the one thing only LOOKING can tell you - that
        a site shows its team as 3D characters, or as candid photographs, or as flat
        line drawings - was never looked at. So scenes fell back to the image model's
        default look, which is stock photography, and posts looked like nobody's.
        Never raises: no screenshot or no answer leaves the field as it was.
        """
        import base64
        import tempfile
        try:
            shot = Path(tempfile.gettempdir()) / f"imagery_{self.company_id}.png"
            cap = self._assets.capture_site(url, shot)
            if not cap.get("success") or not shot.exists():
                return ""
            from app.core.vision import describe_image
            b64 = base64.b64encode(shot.read_bytes()).decode()
            answer = describe_image(
                b64,
                "This is a company's own website. Describe its VISUAL LANGUAGE as direction "
                "for the images this company should post, so a picture made from your words "
                "looks like it came from this site: how people or characters are rendered "
                "(photographs, 3D characters, illustration - and in what finish), materials "
                "and surfaces, light, how colour is used, shapes and recurring motifs, mood. "
                "Only what you can actually see. Say it as it applies to one full-frame "
                "picture: leave out interface furniture - how thumbnails are cropped or "
                "framed, cards, buttons, screens - which is the site's layout, not its look. "
                "Ignore every word on the page. Answer in 2-4 plain sentences, no preamble.")
            try:
                shot.unlink()
            except Exception:
                pass
        except Exception as e:
            log.info(f"imagery style not derived: {e}")
            return ""
        answer = (answer or "").strip()
        if not answer or answer.startswith("[") or len(answer) < 60:
            return ""
        return answer[:700]

    def _derive_visual_vocabulary(self) -> list:
        """Their recurring ideas, each paired with the form that stands for it.

        Built from what the company already published - the nouns their product is made
        of, the sentences they wrote about it, the flow their own page lays out - so
        nobody has to describe their visual world to us. That is the whole difference
        between this and a prompt box: a prompt is typed for one picture, and this is
        derived once and holds for every picture after it.

        Written at capture and left alone afterwards. A vocabulary re-derived per image is
        not a vocabulary - it is a fresh opinion each time, and the brand looks different
        on Tuesday.
        """
        ident = self._load_brand_identity() or {}
        terms = [t for t in (ident.get("terms") or []) if isinstance(t, str)]
        voice = [v for v in (ident.get("voice") or []) if isinstance(v, str)]
        # ENOUGH TO READ, OR NOTHING. A render that times out comes back as a shell -
        # measured on a site that had given 37 terms an hour earlier and gave one
        # sentence and no terms on the next call. Derived from that, the vocabulary was a
        # single pair invented out of the company's name, and it would have been stored
        # and read by every brief afterwards. A vocabulary from nothing is worse than
        # none, because none leaves the Director working from the copy in front of it.
        if len(terms) < 6 and len(voice) < 4:
            log.info(f"visual vocabulary skipped - the capture returned "
                     f"{len(terms)} terms and {len(voice)} sentences, too little to read")
            return []
        figures = ((ident.get("facts") or {}).get("figures") or [])
        hexes = [str(c) for c in (self._brand_palette() or [])
                 if str(c).startswith("#")][:3]
        evidence = []
        if terms:
            evidence.append("THE NOUNS THEIR PRODUCT IS MADE OF:\n"
                            + ", ".join(terms[:36]))
        if voice:
            evidence.append("WHAT THEY SAY THEY DO:\n"
                            + "\n".join(f"- {v}" for v in voice[:10]))
        if figures:
            evidence.append("NUMBERED OR MEASURED ON THEIR OWN PAGE:\n"
                            + ", ".join(f"{f.get('value')} {f.get('label')}"
                                        for f in figures[:10] if isinstance(f, dict)))
        try:
            from app.services.content.creative_director import (FRAME_RULES,
                                                               METAPHOR_RULE)
            out = self.llm_json(
                "You are building one company's VISUAL VOCABULARY: the handful of ideas "
                "their work keeps returning to, and what each one should look like in a "
                "photograph.\n\n"
                "Read the evidence and find THEIR recurring ideas - the things this "
                "company is actually about, in the words they themselves use. Do not "
                "reach for the ideas a company in their industry usually has; reach for "
                "the ones on their own page.\n\n"
                "For each idea, say what form stands for it - what a camera would see. A "
                "form is material and arrangement: how many things, how they sit, what "
                "they are made of, what happens to them.\n\n"
                # THE SAME RULES THE BRIEF IS BUILT FROM, not a shorter list written
                # here. Given its own, this step asked in one call for a hand on a
                # button, a web of nodes joined by lines, an avatar, a page of glowing
                # ledger entries and a flowchart - every one of them forbidden, every
                # one of them a failure already paid for once.
                + FRAME_RULES + METAPHOR_RULE + "\n"
                + (f"THEIR COLOURS, and no others: {', '.join(hexes)}. A form named "
                   f"in a colour they do not use is not their vocabulary.\n\n"
                   if hexes else "")
                + "The test of a good pairing is that two different ideas get two "
                "different "
                "pictures. If a form would fit half the list, it is describing a mood "
                "rather than an idea, and a mood is the same for every company on earth.\n\n"
                "Six to nine pairs. Keep each form to one clause.\n"
                'Return JSON: {"vocabulary": [{"idea": "their word for it", '
                '"form": "what a camera would see"}]}',
                "\n\n".join(evidence)[:4000], max_tokens=900)
        except Exception as e:
            log.warning(f"visual vocabulary could not be derived: {e}")
            return []
        pairs = self._vocabulary_faults(self._clean_vocabulary(out), hexes)
        bad = [p for p in pairs if p["why"]]
        if bad:
            # RE-ASKED ONCE, NAMED. The same shape as a backdrop that came back the wrong
            # colour: say what was wrong with which line, ask again for those only, and
            # keep whatever comes back clean.
            faults = "; ".join(p["idea"] + ": names " + ", ".join(p["why"])
                               for p in bad)
            log.info("vocabulary re-asked for " + str(len(bad)) + " ideas - "
                     + faults[:160])
            try:
                again = self.llm_json(
                    "Some pairings named things that cannot be photographed without "
                    "breaking. Rewrite ONLY these, keeping the same idea.\n\n"
                    "A form that works is material, arrangement and light and nothing "
                    "else: what the things are made of, how many there are, how they sit "
                    "together, how they are lit. No object with a job - no device, no "
                    "coin, no screen, no console. A shape and a surface cannot carry "
                    "lettering, and that is the whole point.\n\n"
                    + FRAME_RULES + "\n\n"
                    + "What was wrong: " + faults + "\n\n"
                    + 'Return JSON: {"vocabulary": [{"idea": ..., "form": ...}]}',
                    "\n".join(p["idea"] for p in bad)[:600], max_tokens=700)
                fixed = {p["idea"]: p for p in self._vocabulary_faults(
                    self._clean_vocabulary(again), hexes) if not p["why"]}
                pairs = [fixed.get(p["idea"], p) for p in pairs]
            except Exception as e:
                log.debug("vocabulary re-ask skipped: " + str(e))
        # WHAT STILL NAMES A BODY OR A LETTERED SURFACE IS DROPPED, because it would be
        # stored and read by every brief this company ever gets.
        keep = [{"idea": p["idea"], "form": p["form"]} for p in pairs if not p["why"]]
        if len(keep) < len(pairs):
            log.info("vocabulary: dropped " + str(len(pairs) - len(keep))
                     + " pairs that still named a body or a lettered surface")
        # THREE IS THE FLOOR. Tightened once too far, this returned a single surviving
        # pair - and one pair is not a grammar, it is one opinion that would then be
        # reached for on every post whatever the post said. Storing it would also replace
        # a fuller vocabulary already on file with something worse. Below the floor
        # nothing is stored, and the Director works from the copy in front of it, which is
        # what it did before any of this existed.
        if len(keep) < 3:
            log.warning("vocabulary: only " + str(len(keep)) + " pairs survived the "
                        "checks - keeping none rather than storing a grammar of one")
            return []
        return keep[:9]

    def _vocabulary_faults(self, rows: list, hexes: list) -> list:
        """Ask, once, which of these forms could not be photographed as written.

        The word checks in `_clean_vocabulary` run first and cost nothing, and they are
        why this is asked of a short list rather than of everything. What they cannot do
        is recognise a phrasing nobody wrote down: "a screen showing a UI" is on the list
        and "a curved screen filled with dynamic graphs" is the same fault in words the
        list has never seen. Growing the list one phrasing at a time is a race it loses.

        Asked here rather than at generation time because a vocabulary is derived once per
        company and then read by every brief afterwards - one call against the whole list,
        weighed against months of pictures built on it.

        Fails OPEN: an unreadable answer leaves the word checks' verdict standing rather
        than discarding a vocabulary the founder would otherwise have.
        """
        if not rows:
            return rows
        listing = "\n".join(f"{i + 1}. {r['idea']} -> {r['form']}"
                            for i, r in enumerate(rows))
        try:
            out = self.llm_json(
                "Each line pairs an idea with the picture meant to stand for it. Say "
                "which lines could NOT be photographed as written.\n\n"
                "A line fails if its picture contains: anything that displays or carries "
                "characters, however phrased - a screen, a panel, a readout, a gauge, a "
                "graph, code, a label, a symbol; a person or any part of one; or a "
                "diagram - nodes joined by lines, a network web, arrows, a flow of steps. "
                "A line also fails if its form is a thing the world normally STAMPS or "
                "engraves - a coin, a token, a medal, a plaque, a seal. Nobody asks for "
                "the lettering and it arrives anyway: asked for a translucent token, this "
                "generator returned a violet disc with a large letter B on it, and the "
                "post went out with it. Name the material and the shape instead of the "
                "object that carries a mark. "
                "Those are not style preferences: no image generator can draw type "
                "without producing broken letters, and a diagram is a slide rather than a "
                "photograph.\n"
                + (f"A line also fails if it names a colour outside {', '.join(hexes)} - "
                   f"gold, blue and neon are not this company's colours.\n" if hexes else "")
                + "A line PASSES when its picture is material, arrangement and light: "
                  "forms, surfaces, structure, how they sit, how they are lit. Made "
                  "things PASS - a panel, a module, a rack, a port, a connector, a rail, "
                  "a machined slot - as long as nothing on them reads. Things joined or "
                  "ordered PASS: a cable, a row, one part seated in another. Only the "
                  "text, the person and the slide-diagram fail. Be strict about those "
                  "three and generous about everything else - a list where everything is "
                  "a smooth featureless shape describes no company at all.\n"
                  'Return JSON: {"failed": [{"n": 1, "fault": "three words"}]}',
                listing[:2000], max_tokens=500)
        except Exception as e:
            log.debug(f"vocabulary judgement unavailable: {e}")
            return rows
        for row in ((out or {}).get("failed") or []):
            if not isinstance(row, dict):
                continue
            try:
                idx = int(row.get("n")) - 1
            except Exception:
                continue
            if 0 <= idx < len(rows):
                fault = str(row.get("fault") or "unphotographable").strip()[:60]
                if fault not in rows[idx]["why"]:
                    rows[idx]["why"] = list(rows[idx]["why"]) + [fault]
        return rows

    @staticmethod
    def _clean_vocabulary(out: dict | None) -> list:
        """Shape the answer, and say which forms name something unphotographable.

        The two checks are the ones already run on a brief before an image is paid for: a
        body named as a material, and a surface whose job is to carry characters. A
        vocabulary is stored and reused, so catching it here is one level earlier and
        costs nothing.
        """
        from app.services.content.brand_fidelity import (figure_words_in,
                                                         lettered_surface_words_in)
        rows = []
        for row in ((out or {}).get("vocabulary") or []):
            if not isinstance(row, dict):
                continue
            idea = str(row.get("idea") or "").strip()[:60]
            form = str(row.get("form") or "").strip()[:200]
            if not (idea and form):
                continue
            rows.append({"idea": idea, "form": form,
                         "why": figure_words_in(form) + lettered_surface_words_in(form)})
        return rows[:9]

    def _merge_brand_identity(self, changes: dict) -> None:
        """Change part of the stored identity without rebuilding the rest of it.

        The capture writes the whole object; everything else that needs to add one field
        goes through here, so adding a vocabulary cannot drop a palette.
        """
        import json as _json
        ident = dict(self._load_brand_identity() or {})
        ident.update({k: v for k, v in (changes or {}).items() if v})
        if not ident:
            return
        try:
            self._memory.save(
                self.company_id, self._BRAND_TYPE,
                "Brand visual identity\n" + _json.dumps(ident, ensure_ascii=False))
        except Exception as e:
            log.warning(f"could not update brand identity: {e}")

    def _stands_for(self) -> str:
        """The company's purpose, in the few lines a picture can act on.

        The full strategy block is written for writers and is mostly about sentences -
        which category to claim, which words to avoid, what a reader should end up
        believing. A picture can use the last of those and the worldview; the rest would
        just be noise in a brief about material and light.
        """
        try:
            p = self._recall_brand_profile() or {}
        except Exception as e:
            log.debug(f"brand profile unavailable: {e}")
            return ""
        bits = []
        if p.get("company_category"):
            bits.append(f"They are: {p['company_category']}")
        if p.get("core_worldview"):
            bits.append(f"What they believe: {p['core_worldview']}")
        mh = p.get("messaging_hierarchy") or {}
        if isinstance(mh, dict) and mh.get("primary_message"):
            bits.append("What a reader should leave believing: "
                        + str(mh["primary_message"]))
        return "\n".join(bits)[:900]

    def _dated_figures(self) -> dict:
        """The figures on file, with their age worked out.

        A number read from a company's own page is a fact on the day it was read and a
        guess a month later - the founder watched a card say seven agents when the site
        said six. The reading has always carried its date; this is what makes anything
        depend on it.
        """
        facts = dict((self._load_brand_identity() or {}).get("facts") or {})
        read_on = str(facts.get("read_on") or "")
        if read_on:
            try:
                from datetime import date
                y, m, d = (int(x) for x in read_on.split("-"))
                facts["days_old"] = (date.today() - date(y, m, d)).days
            except Exception:
                pass
        return facts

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
        text_free: bool = False,
    ) -> dict:
        """Measured pass/fail. The loop uses this; the tool wraps it for chat.

        `text_free`: the picture is meant to carry no words. Judged on type it would fail
        for having none, so the question changes: any lettering at all is the failure.
        """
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
                from app.core.gemini_client import gemini_is_resting
                if gemini_is_resting():
                    vision = False
                    vision_txt = "(vision skipped - Gemini aside; pixel checks still ran)"
            except Exception:
                pass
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
                # ONE DEFINITION OF A TROPE, NOT TWO. The Director is told to carry every
                # idea through a physical, machined object - modules in a rack, connectors,
                # housings - and the brand's vocabulary is built from the same rule. QA had
                # its own list, read "3D metallic shapes" as an AI trope, and rejected every
                # card the Director was built to produce: a founder asked for one post with
                # an image three times and got none. The brand's chosen forms are named
                # here so QA judges how well they are made, not whether they may exist.
                vocab = [v for v in ((ident or {}).get("visual_vocabulary") or [])
                         if isinstance(v, dict) and v.get("form")]
                if vocab:
                    brand_q += (
                        " This brand deliberately pictures its ideas as physical, made "
                        "objects - for example: "
                        + "; ".join(str(v["form"])[:120] for v in vocab[:4])
                        + ". Forms like these are its visual language, not a trope: judge "
                        "whether they are well made - believable material, real structure, "
                        "clean composition, a fit with the headline. Still fail featureless "
                        "floating blobs, glows and beams standing in for software, "
                        "circuitry, humanoid or faceless figures standing in for AI or for "
                        "an abstract idea (a real person in a believable scene is fine), "
                        "fake interfaces and any stray lettering.")
                vision_txt = describe_image(
                    b64,
                    "Design QA. Return JSON only: "
                    '{"pass": true|false, "legible": true|false, "balanced": true|false, '
                    '"social_ready": true|false, "issues": ["short strings"]}. '
                    "Judge the actual image as a finished social post: readable type, "
                    "unclipped headline, clear visual hierarchy, and a specific intentional "
                    "subject. Mark social_ready=false for generic AI tropes such as floating "
                    "glowing shapes, meaningless circuitry, fake interface elements, garbled "
                    "lettering, or a scene that looks like a default image model demo. "
                    "Do not reject a deliberate type-only editorial composition merely "
                    "because it has no photograph. pass=false if the design is visually "
                    "unready to publish; give concrete observable issues."
                    + brand_q
                    + (" This image is meant to carry NO text: judge the picture alone. "
                       "Do not fail it for having no headline or type - fail it if ANY "
                       "letters, words, numbers or logos appear in it."
                       if text_free else ""))
                blob = self._json_blob(vision_txt) if hasattr(self, "_json_blob") else None
                if isinstance(blob, dict):
                    # KEEP THE STRUCTURE THE MODEL ALREADY RETURNED. These two booleans
                    # were parsed and thrown away, and the fix was then recovered by
                    # grepping the prose for 'legib' and 'clutter' - the same bet as the
                    # word-overlap copy gates, which scored perfectly on their own
                    # examples and were walked past by the next real output.
                    vision_flags = {"legible": blob.get("legible"),
                                    "balanced": blob.get("balanced")}
                if isinstance(blob, dict) and (blob.get("pass") is False
                                               or blob.get("social_ready") is False):
                    vision_fail = True
                    failed.append("vision")
                    issues = blob.get("issues") or []
                    if issues:
                        vision_txt = "; ".join(str(i) for i in issues[:4])
                    vision_flags["social_ready"] = blob.get("social_ready")
            except Exception as e:
                vision_txt = f"(vision check unavailable: {e})"

        # A RE-RENDER ONLY HELPS WHAT A RE-RENDER CAN CHANGE. Geometry failures come
        # from the size the piece was rendered at; rendering it again at that same size
        # produces the identical file, so the loop used to pay for a second render and a
        # second vision call to reach the same verdict. Those are reported, not retried.
        # Repositioning type cannot repair a generic or incoherent generated scene.
        retryable = vision_fail and vision_flags.get("social_ready") is not False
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
        """On a fixable fail: one re-render, then return the final QA verdict.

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
        verdict = "ship" if qa.get("pass") else "revise before publishing"
        return (
            {"success": True, "asset_id": asset_id,
             "measured": qa.get("findings"), "vision_review": qa.get("vision_review"),
             "pass": qa.get("pass"), "failed_checks": qa.get("failed_checks"),
             "verdict": verdict,
             "instruction": (
                 "Report the measured checks (all from the real file) and the vision review. "
                 + ("Ship it." if qa.get("pass") else
                    "It failed QA. Describe the issue and revise before publishing."))},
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
            ((ident or {}).get("imagery_style") or "").strip() or "general"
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

