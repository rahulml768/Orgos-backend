"""Morgan-B - Brand Strategist.

The layer ABOVE voice. Skylar owns how the company SOUNDS (words, tone); the Brand
Strategist owns what it SAYS and STANDS FOR: category, positioning, messaging pillars,
audience, differentiation, the homepage message. It runs once, grounded in the real site
and real competitors, and writes ONE company-level brand profile to memory. Every writer
after it - SEO, content, email, social, ads, PR - recalls that profile, so the copy is
strategic instead of generic. This is the shared-brief handoff, at company scale.
"""

from __future__ import annotations

import json

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class BrandStrategist(ContentBaseAgent):

    ROLE = "brand_strategist"

    def _specialty_brief(self) -> str:
        return (
            "You are the Brand Strategist - you own what the company SAYS and STANDS FOR, "
            "the layer ABOVE voice.\n"
            "DO NOT: write full articles (Blake), enforce vocabulary/tone compliance "
            "(Skylar - she owns how it SOUNDS), keyword research (Reese), ads (Kai/Logan).\n"
            "DO: category definition, positioning, mission/vision/beliefs, ICP and personas, "
            "messaging pillars, competitive differentiation, the messaging framework, and the "
            "homepage message. You decide the STRATEGY every other writer then executes.\n"
            "GROUND IT: read the real site before you position it, and name a difference "
            "against a real competitor, not a generic one. Positioning is a decision made "
            "from what the product actually is - never invent a category or a claim of "
            "traction the site does not support."
        )

    def _role_status_extra(self) -> str:
        try:
            if self._recall_brand_profile():
                return "brand profile ON FILE - refine it, don't start over"
            return "no brand profile yet - set_brand_strategy first (everything downstream reads it)"
        except Exception:
            return ""

    def _extra_llm_context(self, recall_query: str) -> str:
        p = self._recall_brand_profile()
        if not p:
            return ""
        keep = {k: p.get(k) for k in ("company_category", "company_positioning",
                                      "messaging_pillars", "differentiators") if p.get(k)}
        if keep:
            return ("EXISTING BRAND PROFILE (refine, don't contradict):\n"
                    + json.dumps(keep)[:MEM_SNIPPET_CHARS * 3])
        return ""

    def _extra_tools(self) -> list:
        return [
            tool(
                "set_brand_strategy",
                "Define the company's brand strategy and save it as the ONE profile every "
                "other writer reads. Crawls our own site (and any competitors given) first, "
                "so the category and positioning come from what the product really is, not a "
                "guess. Produces: category, core positioning, mission/vision/beliefs, ICP, "
                "messaging pillars, brand voice & personality, per-channel tone, preferred / "
                "avoid vocabulary, real competitor differentiation, the messaging framework, "
                "and the homepage message. Run this BEFORE briefing content - it is what makes "
                "the copy on-brand instead of generic. Replaces any earlier profile.",
                {
                    "competitors": {"type": "array", "items": {"type": "string"},
                                    "description": "Optional competitor domains to position against"},
                    "notes": {"type": "string",
                              "description": "Optional founder steer on positioning/audience"},
                },
                [],
            ),
            tool(
                "brand_profile",
                "Show the current company brand profile (the strategy on file that all writers "
                "follow), or say none is set yet. Use to review or answer 'what's our positioning'.",
                {},
                [],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "set_brand_strategy":
            return self._set_brand_strategy(args)
        if name == "brand_profile":
            return self._brand_profile(args)
        return None

    # ── Tools ──────────────────────────────────────────────────────────────────

    _PROFILE_FIELDS = (
        "company_category", "category_is_not", "company_positioning", "core_worldview",
        "mission", "vision", "purpose", "core_beliefs", "company_story", "brand_voice",
        "brand_personality", "tone_rules", "messaging_pillars", "preferred_words",
        "avoid_words", "target_audience", "competitors", "differentiators",
        "messaging_framework", "homepage_message", "elevator_pitch", "taglines",
    )

    def _brand_profile(self, args: dict):
        p = self._recall_brand_profile()
        if not p:
            return (
                {"exists": False,
                 "instruction": "No brand profile is set. Tell the founder to have the brand "
                                "strategist run set_brand_strategy - it defines positioning, "
                                "pillars and messaging that all content then follows."},
                {"type": "brand_profile", "exists": False, "agent": self.ROLE},
            )
        return (
            {"exists": True, "profile": p,
             "instruction": "Present the brand profile clearly - category and positioning "
                            "first, then pillars, audience and the homepage message. This is "
                            "the strategy every writer is working from."},
            {"type": "brand_profile", "exists": True, "agent": self.ROLE},
        )

    def _set_brand_strategy(self, args: dict):
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:4]
        notes = (args.get("notes") or "").strip()

        # Ground it: read our OWN site before positioning it.
        site = self._brand_site_url()
        own = self._crawl_for_brand(site) if site else {}
        comp_intel = []
        for c in competitors:
            info = self._crawl_for_brand(c)
            if info.get("title") or info.get("summary"):
                comp_intel.append({"competitor": c, **info})

        existing = self._recall_brand_profile() or {}

        evidence = "OUR SITE (crawled just now):\n" + json.dumps(own, indent=1)[:2500]
        if comp_intel:
            evidence += "\n\nCOMPETITORS (crawled):\n" + json.dumps(comp_intel, indent=1)[:2500]
        if existing:
            evidence += "\n\nEXISTING PROFILE (refine, keep what still holds):\n" + json.dumps(existing)[:1500]
        if notes:
            evidence += f"\n\nFOUNDER STEER: {notes}"

        data = self._llm_json_ctx(
            "Define this company's brand strategy. This is a POSITIONING DECISION, not a "
            "summary of the current site - if you only mirror the words already on the page, "
            "you reproduce its generic framing and add nothing. A sharp position is as much "
            "about what the company REFUSES to be as what it is.\n"
            "1. CATEGORY: name the space this product should OWN - a category it can lead, not "
            "the crowded one it would lazily be filed under. Then name `category_is_not`: the "
            "adjacent categories buyers will confuse it with (e.g. automation tool, workflow "
            "builder, chatbot, agent framework, productivity app) that it must define AGAINST. "
            "The whole brand fails if it reads like one of those.\n"
            "2. WORLDVIEW: the contrarian belief the company is built on - the 'the old way is "
            "X, we believe Y' thesis. This should run through every pillar and the homepage.\n"
            "3. AVOID_WORDS: MUST include the vocabulary of the wrong categories from "
            "category_is_not - the words that, if a writer uses them, file the product in the "
            "wrong box. If the category is not 'automation', then 'automation', 'workflow', "
            "'bot' and the like belong in avoid_words, never preferred. PREFERRED_WORDS are the "
            "language of the category it owns.\n"
            "4. differentiators contrast a REAL competitor's approach with ours; pillars are the "
            "3-6 themes every piece must reinforce; homepage_message leads with the category and "
            "the worldview, not a feature. Ground it in what the product genuinely is - invent "
            "no traction, customers or numbers.\n"
            "Return JSON with EXACTLY these keys: {"
            "\"company_category\": str, \"category_is_not\": [str], \"company_positioning\": str, "
            "\"core_worldview\": str, \"mission\": str, \"vision\": str, \"purpose\": str, "
            "\"core_beliefs\": [str], \"company_story\": str, \"brand_voice\": [str], "
            "\"brand_personality\": [str], "
            "\"tone_rules\": {\"website\": str, \"twitter\": str, \"linkedin\": str, \"email\": str}, "
            "\"messaging_pillars\": [str], \"preferred_words\": [str], \"avoid_words\": [str], "
            "\"target_audience\": [str], \"competitors\": [str], \"differentiators\": [str], "
            "\"messaging_framework\": {\"problem\": str, \"solution\": str, \"outcome\": str}, "
            "\"homepage_message\": {\"hero\": str, \"subheading\": str, \"cta\": str}, "
            "\"elevator_pitch\": str, \"taglines\": [str]}",
            evidence=evidence,
            recall_query="brand positioning strategy",
            max_tokens=3400,
        )
        if not data or not data.get("company_positioning"):
            return self._empty_llm("set_brand_strategy")

        profile = {k: data.get(k) for k in self._PROFILE_FIELDS if data.get(k) not in (None, "", [], {})}
        profile["competitors"] = list(dict.fromkeys((profile.get("competitors") or []) + competitors))
        self._save_brand_profile(profile)

        rows = self._profile_rows(profile)
        self._publish_table("Brand strategy", ["area", "decision"], rows)
        self._auto_save(
            f"Brand strategy set: category '{profile.get('company_category','?')}', "
            f"{len(profile.get('messaging_pillars') or [])} pillars, "
            f"{len(profile.get('differentiators') or [])} differentiators vs "
            f"{len(competitors)} competitors."
        )
        return (
            {"success": True, "profile": profile,
             "instruction": "Present the strategy: lead with the CATEGORY and core POSITIONING "
                            "(the big decision), then the messaging pillars, the audience, the "
                            "differentiators vs competitors, and the homepage message. Say this "
                            "is now the profile every writer (SEO, content, email, social, ads) "
                            "follows, so content will be on-strategy, not generic. Everything "
                            "here is grounded in the real site - claim no traction it does not show."},
            {"type": "set_brand_strategy", "category": profile.get("company_category"),
             "pillars": len(profile.get("messaging_pillars") or []), "agent": self.ROLE},
        )

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _brand_site_url(self) -> str:
        c = self._company_record() if hasattr(self, "_company_record") else {}
        if not c:
            try:
                from app.repositories.company_repository import CompanyRepository
                c = CompanyRepository().find_one(id=self.company_id) or {}
            except Exception:
                c = {}
        return (c.get("website") or c.get("url") or c.get("domain") or "").strip()

    @staticmethod
    def _crawl_for_brand(url: str) -> dict:
        """Title, meta description and the first chunk of readable homepage copy - enough
        to position a company from what it actually says about itself."""
        if not url:
            return {}
        try:
            from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT
            from app.core.http_client import get_client
            svc = SeoAuditService()
            target = url if url.lower().startswith("http") else "https://" + url
            page = svc._page(target)
            summary = ""
            try:
                r = get_client().get(target, timeout=15,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; OrgOS/1.0)"},
                                     follow_redirects=True)
                if r.status_code == 200:
                    summary = _text(_NONTEXT.sub(" ", r.text))[:1800]
            except Exception:
                pass
            return {"url": page.get("url") or target, "title": page.get("title"),
                    "meta_description": page.get("meta_description"),
                    "h2_sample": page.get("h2_sample"), "summary": summary}
        except Exception as e:
            log.debug(f"brand crawl failed [{url}]: {e}")
            return {}

    @staticmethod
    def _profile_rows(p: dict) -> list[list]:
        def _fmt(v):
            if isinstance(v, list):
                return "; ".join(str(x) for x in v)
            if isinstance(v, dict):
                return " | ".join(f"{k}: {vv}" for k, vv in v.items())
            return str(v)
        labels = [
            ("company_category", "Category we own"), ("category_is_not", "NOT (define against)"),
            ("company_positioning", "Core positioning"), ("core_worldview", "Worldview"),
            ("mission", "Mission"), ("vision", "Vision"),
            ("messaging_pillars", "Messaging pillars"), ("target_audience", "Target audience"),
            ("brand_voice", "Voice"), ("preferred_words", "Always use"),
            ("avoid_words", "Never use"), ("differentiators", "Differentiators"),
            ("homepage_message", "Homepage message"), ("elevator_pitch", "Elevator pitch"),
        ]
        rows = []
        for key, label in labels:
            if p.get(key):
                rows.append([label, _fmt(p[key])[:400]])
        return rows
