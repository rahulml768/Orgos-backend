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
            "You are the Company Strategist - you define what the COMPANY is and stands for. "
            "This is broader than marketing: you set the category, positioning, market view, "
            "audience, narrative and identity; marketing (and sales, and product copy) are "
            "consumers of that strategy, not the scope of it.\n"
            "DO NOT: write full articles (Blake), or own voice/tone/vocabulary (Skylar - she "
            "owns how it SOUNDS; you own what it SAYS and STANDS FOR). Do not emit voice or "
            "word-lists - that overlaps her and muddies both.\n"
            "DO: category classification (with confidence and why-not the adjacent ones), "
            "positioning, worldview and narrative (why-now), messaging hierarchy, the real "
            "buyer objections and their answers, the PROOF STRATEGY (what proof is honestly "
            "available vs off-limits), the competitor matrix, and the homepage message. You "
            "decide the strategy every writer then executes.\n"
            "GROUND IT: read the real site before you position it, and contrast a REAL "
            "competitor. Positioning is a decision from what the product actually is - never "
            "invent a category, a customer, or traction the site does not support."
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
        keep = {k: p.get(k) for k in ("company_category", "category_is_not",
                                      "company_positioning", "core_worldview") if p.get(k)}
        if keep:
            return ("EXISTING BRAND PROFILE (refine, don't contradict):\n"
                    + json.dumps(keep)[:MEM_SNIPPET_CHARS * 3])
        return ""

    def _extra_tools(self) -> list:
        return [
            tool(
                "set_brand_strategy",
                "Define the company's brand STRATEGY and save it as the ONE profile every "
                "other writer reads. Crawls our own site (and any competitors given) first, "
                "so the category and positioning come from what the product really is, not a "
                "guess. Produces: the category to own, core positioning, worldview/narrative, "
                "mission/vision/beliefs, ICP, the messaging hierarchy, objections + answers, the "
                "proof strategy (what proof is honest to use), real competitor differentiation, "
                "and the homepage message. (Voice, tone and vocabulary are NOT set here - those "
                "belong to the Brand Voice Specialist.) Run this BEFORE briefing content - it is "
                "what makes copy on-brand instead of generic. Replaces any earlier profile.",
                {
                    "competitors": {"type": "array", "items": {"type": "string"},
                                    "description": "Optional competitor domains to position against"},
                    "notes": {"type": "string",
                              "description": "Founder steer on positioning. If the founder states "
                              "the category, vision or space they mean to OWN (e.g. a bigger "
                              "framing than the current site shows), capture it here VERBATIM - it "
                              "is authoritative and the strategy will claim it, not downgrade it."},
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

    # Strategy ONLY - no voice/tone/vocabulary (those are the Brand Voice Specialist's).
    _PROFILE_FIELDS = (
        "company_category", "category_confidence", "category_reasoning", "category_is_not",
        "company_positioning", "core_worldview", "mission", "vision", "purpose",
        "core_beliefs", "brand_narrative", "messaging_hierarchy", "target_audience",
        "objections", "proof_strategy", "competitor_matrix", "homepage_message",
        "elevator_pitch", "taglines",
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
            "Define this company's STRATEGY. This is a positioning DECISION, not a summary of "
            "the current site - if you only mirror the words on the page you reproduce its "
            "generic framing. A sharp position is as much what the company REFUSES to be as "
            "what it is. You set STRATEGY only - never voice, tone or vocabulary lists, those "
            "belong to the Brand Voice Specialist; do not emit them.\n"
            "CATEGORY: classify the space THIS product should OWN and LEAD - and claim it at the "
            "ALTITUDE OF THE COMPANY'S AMBITION, the biggest category it can credibly own, not a "
            "narrow label for the current feature set. A product that today ships one component "
            "but whose vision is the whole system should claim the SYSTEM-level category; the "
            "smaller framing quietly concedes the very vision that makes it fundable. If the "
            "founder's steer names the category or vision they intend to own, that is "
            "AUTHORITATIVE - claim it exactly, never downgrade it to what the current site "
            "literally says. Give confidence + reasoning, and say why it is NOT each adjacent "
            "category a buyer would lazily file it under (derive those from what the product "
            "does - a fintech, a coffee brand and an AI tool have entirely different wrong boxes).\n"
            "WORLDVIEW & NARRATIVE: the contrarian thesis ('the old way is X, we believe Y'), "
            "and why it matters NOW (the market shift making this urgent). This worldview, NOT a "
            "feature, is what the messaging leads with.\n"
            "MESSAGING HIERARCHY: the ONE primary message - the category + worldview, the thing a "
            "hero must say - then secondary messages for section headers and supporting messages "
            "for body. The primary message sells the NEW CATEGORY, not a feature or a saving.\n"
            "OBJECTIONS: the real objections a buyer raises, each with the answer - so landing "
            "pages, emails and sales all handle them the same way.\n"
            "PROOF STRATEGY (critical): what social proof this company may HONESTLY use today "
            "and what it may NOT. If there are no customers, testimonials and customer counts "
            "are NOT allowed - list what IS (a founder story, the product itself, a methodology) "
            "and a placeholder rule for the rest. List proof TYPES only - never attach a "
            "specific number or count you cannot verify from the evidence (do not write '400+ "
            "companies'); if a real figure is not in the evidence, the count is not allowed. "
            "This is how writers know never to fabricate proof.\n"
            "COMPETITORS: for each real competitor, their position vs ours and the one-line "
            "difference, so a writer can build an honest comparison.\n"
            "Ground everything in what the product genuinely is - invent no traction, customers "
            "or numbers.\n"
            "Return JSON with EXACTLY these keys: {"
            "\"company_category\": str, "
            "\"category_confidence\": number (0-1), \"category_reasoning\": str, "
            "\"category_is_not\": [{\"category\": str, \"why_not\": str}], "
            "\"company_positioning\": str, \"core_worldview\": str, "
            "\"mission\": str, \"vision\": str, \"purpose\": str, \"core_beliefs\": [str], "
            "\"brand_narrative\": {\"origin_story\": str, \"market_shift\": str, "
            "\"why_now\": str, \"future_vision\": str}, "
            "\"messaging_hierarchy\": {\"primary_message\": str, \"secondary_messages\": [str], "
            "\"supporting_messages\": [str]}, "
            "\"target_audience\": [str], "
            "\"objections\": [{\"objection\": str, \"response\": str}], "
            "\"proof_strategy\": {\"allowed_social_proof\": [str], \"not_allowed\": [str], "
            "\"placeholder_strategy\": str}, "
            "\"competitor_matrix\": [{\"competitor\": str, \"their_position\": str, "
            "\"our_position\": str, \"difference\": str}], "
            "\"homepage_message\": {\"hero\": str, \"subheading\": str, \"cta\": str}, "
            "\"elevator_pitch\": str, \"taglines\": [str]}",
            evidence=evidence,
            recall_query="company positioning strategy",
            max_tokens=3600,
        )
        if not data or not data.get("company_positioning"):
            return self._empty_llm("set_brand_strategy")

        profile = {k: data.get(k) for k in self._PROFILE_FIELDS if data.get(k) not in (None, "", [], {})}
        # Versioning + freshness, so we know when a strategy is stale (a pivot, a site change).
        from datetime import datetime, timezone
        prior_v = (existing.get("meta") or {}).get("strategy_version", 0) if existing else 0
        profile["competitors"] = list(dict.fromkeys(
            [c.get("competitor") for c in (profile.get("competitor_matrix") or []) if c.get("competitor")]
            + competitors))
        profile["meta"] = {
            "strategy_version": (prior_v or 0) + 1,
            "last_generated": datetime.now(timezone.utc).isoformat(),
            "last_crawl_site": site or None,
            "competitors_analysed": competitors,
        }
        self._save_brand_profile(profile)

        rows = self._profile_rows(profile)
        self._publish_table("Company strategy", ["area", "decision"], rows)
        self._auto_save(
            f"Company strategy v{profile['meta']['strategy_version']} set: category "
            f"'{profile.get('company_category','?')}' (confidence "
            f"{profile.get('category_confidence','?')}), "
            f"{len(profile.get('objections') or [])} objections, "
            f"{len(profile.get('competitor_matrix') or [])} competitors mapped."
        )
        return (
            {"success": True, "profile": profile,
             "instruction": "Present the strategy: lead with the CATEGORY (and why it is NOT the "
                            "adjacent ones), then the worldview, the primary message, the "
                            "audience, the objections+answers, the competitor matrix, and the "
                            "homepage message. Flag the PROOF STRATEGY plainly - what proof is "
                            "allowed and what is off-limits (e.g. no testimonials without real "
                            "customers). Say this is now the strategy every writer follows, so "
                            "content is on-strategy, not generic - and grounded, claiming no "
                            "traction the product does not have."},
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
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik/1.0)"},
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
                parts = []
                for x in v:
                    if isinstance(x, dict):
                        parts.append(" / ".join(str(vv) for vv in x.values() if vv))
                    else:
                        parts.append(str(x))
                return "; ".join(parts)
            if isinstance(v, dict):
                return " | ".join(f"{k}: {vv}" for k, vv in v.items())
            return str(v)
        cat = p.get("company_category") or ""
        if p.get("category_confidence") is not None:
            cat += f"  (confidence {p['category_confidence']})"
        rows = [["Category we own", cat]] if cat else []
        labels = [
            ("category_is_not", "NOT (define against)"),
            ("company_positioning", "Core positioning"), ("core_worldview", "Worldview"),
            ("brand_narrative", "Narrative"),
            ("messaging_hierarchy", "Messaging hierarchy"),
            ("target_audience", "Target audience"),
            ("objections", "Objections + answers"),
            ("proof_strategy", "Proof strategy"),
            ("competitor_matrix", "Competitor matrix"),
            ("homepage_message", "Homepage message"), ("elevator_pitch", "Elevator pitch"),
        ]
        for key, label in labels:
            if p.get(key):
                rows.append([label, _fmt(p[key])[:450]])
        return rows
