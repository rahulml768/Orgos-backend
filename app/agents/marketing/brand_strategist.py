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
import re

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)

#: A business model or a bare noun, where a category the company can own was asked for.
_BARE_CATEGORIES = frozenset({"product", "products", "services", "service", "saas", "platform",
                              "software", "agency", "unclear", "app"})


#: What a brand strategy decides rather than reports, for the claim check.
_STRATEGY_CHOICES = ("This is a brand strategy: the category to own, worldview, beliefs, mission, vision, "
                     "messages, taglines, target audience and objection answers are choices - keep them, "
                     "unless one states something about this company or a rival as fact (a guarantee, a "
                     "rank such as premier or leading, what it offers or to whom) that the evidence does "
                     "not say.")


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
            "competitor. Positioning is a decision from what the business actually is - never "
            "invent a category, a customer, or traction the site does not support. A services "
            "firm / agency is never a 'platform' or SaaS product unless buyers can log into a "
            "product the company ships."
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

    @staticmethod
    def _competitor_keys(name: str) -> set[str]:
        """Both forms a competitor is written in, so a name matches its own domain.

        The founder types 'Mindra', the crawl records 'mindra.co', and a later run gets
        'Overvue.ai' back with different capitalisation - all one competitor. Comparing the
        raw strings would drop a name we genuinely researched, which is the one mistake this
        filter must not make.
        """
        raw = (name or "").strip().lower()
        raw = re.sub(r"^https?://", "", raw).removeprefix("www.").strip("/ ")
        if not raw:
            return set()
        return {raw, raw.split(".")[0].strip()} - {""}

    def _own_competitor_keys(self) -> set[str]:
        """Our name and site, so the matrix cannot position the company against itself.

        Live: Sterling crawled agentra.live (the company website) as a 'competitor' and the
        founder got a table of Agentra vs Agentra.live. That reads as research. It is not.
        """
        keys = set()
        try:
            keys |= self._competitor_keys(self._brand_site_url())
        except Exception:
            pass
        try:
            name = self._company_name()
        except Exception:
            name = ""
        keys |= self._competitor_keys(name)
        stem = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split()
        if stem and len(stem[0]) >= 4:
            keys.add(stem[0])
        return keys - {""}

    def _strip_own_company(self, names: list) -> list:
        own = self._own_competitor_keys()
        if not own:
            return [n for n in (names or []) if str(n).strip()]
        kept = []
        for n in names or []:
            if self._competitor_keys(str(n)) & own:
                log.info(f"brand strategy: dropped own-company 'competitor' {n!r}")
                continue
            if str(n).strip():
                kept.append(n)
        return kept

    def _verified_competitors(
        self, matrix, requested: list, existing: dict,
    ) -> list:
        """Keep only matrix rows for competitors we can show provenance for.

        Provenance is one of: passed into this run (founder / search config, and therefore
        crawled above), or analysed by a previous run. Anything else is the model filling a
        gap, and it is dropped rather than corrected - there is no evidence to correct it
        against.
        """
        rows = [r for r in (matrix or []) if isinstance(r, dict) and r.get("competitor")]
        if not rows:
            return []
        allowed: set[str] = set()
        for name in list(requested or []) + list(
            (existing.get("meta") or {}).get("competitors_analysed") or []
        ):
            allowed |= self._competitor_keys(str(name))
        if not allowed:
            log.info(f"brand strategy: dropped {len(rows)} unresearched competitor(s) - "
                     f"none were researched: {[r.get('competitor') for r in rows]}")
            return []

        own = self._own_competitor_keys()
        kept, dropped = [], []
        for r in rows:
            name = str(r.get("competitor") or "")
            keys = self._competitor_keys(name)
            if own and keys & own:
                dropped.append(name)
                continue
            if keys & allowed:
                kept.append(r)
            else:
                dropped.append(name)
        if dropped:
            log.info(f"brand strategy: dropped unresearched competitor(s) {dropped} - "
                     f"kept {[r.get('competitor') for r in kept]}")
        return kept

    def _set_brand_strategy(self, args: dict):
        from app.services.departments.marketing_setup import check_fields, source_rules
        competitors = self._strip_own_company(
            [c for c in (args.get("competitors") or []) if str(c).strip()][:4]
        )
        notes = (args.get("notes") or "").strip()

        # Ground it: read our OWN site before positioning it.
        site = self._brand_site_url()
        own = self._crawl_for_brand(site) if site else {}
        if own:
            # The name is not evidence of a business model: "Canvas Client" counted "client" as a
            # sign of a services firm, and its category and positioning were rewritten as an agency's.
            own = {**own, "company_name": self._company_name()}
        comp_intel = []
        for c in competitors:
            info = self._crawl_for_brand(c)
            if info.get("title") or info.get("summary"):
                comp_intel.append({"competitor": c, **info})

        existing = self._recall_brand_profile() or {}

        # A competitor nobody researched is a competitor nobody knows exists. Asking for
        # "each real competitor" with no competitor evidence in front of the model does not
        # produce silence, it produces names - and this profile is what every writer, every
        # landing page and every demand-gen brief then positions against. Measured on live
        # workspaces that signed up without naming rivals: brand profiles carrying
        # "XYZ Digital Agency" and "Agency A (pure SEO shop)" as literal competitors, and -
        # worse, because it reads as researched - real firms the model recalled from
        # training and we never once looked at.
        if comp_intel:
            competitor_instruction = (
                "COMPETITORS: for each competitor IN THE EVIDENCE, their position vs ours and "
                "the one-line difference. Use ONLY the competitors that appear in the crawled "
                "COMPETITORS evidence above - do not add any others from your own knowledge, "
                "however obvious a rival they seem.\n"
            )
        else:
            competitor_instruction = (
                "COMPETITORS: none have been researched, so there is no evidence about any "
                "rival. Return \"competitor_matrix\": []. Do NOT name, guess or infer "
                "competitors from what you know about this market - an unverified name here "
                "is treated as fact by every writer and landing page downstream. An empty "
                "matrix is the correct, honest answer. Never list our own company name or "
                "website as a competitor.\n"
            )

        evidence = "OUR SITE (crawled just now):\n" + json.dumps(own, indent=1)[:2500]
        if comp_intel:
            evidence += "\n\nCOMPETITORS (crawled):\n" + json.dumps(comp_intel, indent=1)[:2500]
        if existing:
            # Our own earlier draft. Labelled "keep what still holds", it was read as fact: one
            # strategy's "premier destination" and "guaranteed Sunday delivery" came back in every
            # rewrite, while the site said neither.
            evidence += ("\n\nOUR EARLIER DRAFTS (an earlier version of this strategy, written by this team's "
                         "own model - direction only, it proves nothing; keep only what OUR SITE supports):\n"
                         + json.dumps(existing)[:1500])
        if notes:
            evidence += f"\n\nFOUNDER STEER: {notes}"

        data = self._llm_json_ctx(
            "Define this company's STRATEGY. This is a positioning DECISION, not a summary of "
            "the current site - if you only mirror the words on the page you reproduce its "
            "generic framing. A sharp position is as much what the company REFUSES to be as "
            "what it is. You set STRATEGY only - never voice, tone or vocabulary lists, those "
            "belong to the Brand Voice Specialist; do not emit them.\n"
            "BUSINESS MODEL FIRST (non-negotiable): from OUR SITE evidence, decide whether this "
            "is (a) a PRODUCT / SaaS / platform buyers log into or subscribe to, or (b) a "
            "SERVICES / agency / consultancy that sells expertise (SEO, ads, design, "
            "development, consulting) via projects, retainers, or consultations. Free "
            "consultation CTAs, client counts, case studies, service menus, and 'we help "
            "businesses' language = SERVICES. Login, pricing tiers, dashboards, trials, APIs = "
            "PRODUCT. Do NOT upgrade a services firm into a 'platform' to sound ambitious - "
            "that invents a product that does not exist and breaks trust on every landing page.\n"
            "CATEGORY: name the space THIS company should OWN, at the highest altitude that is "
            "still HONEST for that business model. For a product, claim the system-level "
            "category the vision can credibly own. For a services firm, claim the integrated "
            "partner / agency category (e.g. 'Digital growth partner for SMBs' or 'Marketing "
            "& technology agency') - NEVER 'Growth Acceleration Platform', 'SaaS', or "
            "'software platform' unless the evidence shows a real product. If the founder's "
            "steer names the category or vision they intend to own, that is AUTHORITATIVE - "
            "claim it exactly. Give confidence + reasoning, and say why it is NOT each adjacent "
            "wrong box (for an agency, wrong boxes include pure SEO shop, pure software "
            "platform, pure app-dev shop - derive from the evidence).\n"
            "WORLDVIEW & NARRATIVE: the contrarian thesis ('the old way is X, we believe Y'), "
            "and why it matters NOW. For agencies the old way is usually fragmented vendors / "
            "siloed work; do not invent a platform narrative. Worldview, NOT a feature, leads.\n"
            "MESSAGING HIERARCHY: the ONE primary message - category + worldview - then "
            "secondary messages for section headers and supporting messages for body. Sell "
            "the category honestly; do not sell a product the company does not ship.\n"
            "OBJECTIONS: real buyer objections with answers - same answers landing pages, "
            "emails and sales will use.\n"
            "PROOF STRATEGY (critical): what social proof this company may HONESTLY use TODAY "
            "from the evidence. If the site shows testimonials, client logos, case studies, or "
            "published customer counts, those ARE allowed (use only figures that appear in the "
            "evidence - never inflate them). If there are no customers or testimonials on the "
            "site, they are NOT allowed - list what IS (founder story, methodology, process) "
            "instead. List proof TYPES; never invent a number that is not in the evidence.\n"
            + competitor_instruction +
            "Ground everything in what the business genuinely is - invent no traction, "
            "customers, platforms, or numbers.\n"
            "ORIGIN STORY is the HUMAN founder's / company's story from the evidence. Never "
            "cast the AI assistant (Alex) as the founder, and never invent a biography that "
            "is not on the site or in the founder steer.\n"
            + source_rules() + "\n"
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
        if str(data.get("company_category") or "").strip().lower() in _BARE_CATEGORIES:
            # "product" is the business model the prompt asks it to settle first, not a category;
            # Canvas Client's strategy went out with the category "product".
            fix = self._llm_json_ctx(
                "Name the category this company should own, in two to six words a buyer would use "
                "(for example 'agency work-management platform' or 'AI marketing team') - never "
                "just 'product', 'services' or 'SaaS'. Return JSON {\"company_category\": str}",
                evidence=evidence, recall_query="company category", max_tokens=200)
            category = str((fix or {}).get("company_category") or "").strip()
            if category and category.lower() not in _BARE_CATEGORIES:
                data["company_category"] = category

        profile = {k: data.get(k) for k in self._PROFILE_FIELDS if data.get(k) not in (None, "", [], {})}
        profile = self._ground_profile_to_evidence(profile, own, notes=notes)
        # Every statement of fact in it, checked against what was read - never against the earlier
        # draft, which is how an invented guarantee outlived every rewrite.
        profile = check_fields(profile, {"our_site": own, "competitors": comp_intel, "founder_steer": notes},
                               note=_STRATEGY_CHOICES)
        # The instruction above is the ask; this is the guarantee. Every other "do not invent"
        # rule in this prompt is checked by a human reading the copy - an invented competitor
        # is not, because it looks exactly like a researched one. So the matrix is filtered
        # against provenance rather than trusted: a name survives only if we crawled it this
        # run, the caller passed it (it came from the founder or from search config), or a
        # previous run actually analysed it.
        verified = self._verified_competitors(
            profile.get("competitor_matrix"), competitors, existing,
        )
        if verified:
            profile["competitor_matrix"] = verified
        else:
            profile.pop("competitor_matrix", None)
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
            "business_model": self._business_model_from_evidence(own),
        }
        # What the founder corrected on the brand review screen survives a re-run - the
        # site that produced the wrong category the first time would produce it again.
        from app.services.company.brand_review_service import carry_founder_edits
        profile = carry_founder_edits(profile, existing)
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
        # An empty matrix needs SAYING, and saying what would fill it. Left unexplained it
        # reads as work half done: measured, the strategy came back without the comparison
        # and the founder was told to run the strategist again - which produces the same
        # empty matrix, because the missing input was never a second run, it was a name.
        if profile.get("competitor_matrix"):
            competitor_note = "the competitor matrix, "
        else:
            competitor_note = (
                "NO competitor matrix - and say why in one line: nobody has named a rival "
                "yet, and we do not invent them. Ask the founder for 2-3 competitor names "
                "and offer to research each one properly. Do NOT suggest re-running this "
                "work: the strategy is finished, the missing piece is a name only they "
                "have. "
            )
        return (
            {"success": True, "profile": profile,
             "instruction": "Present the strategy: lead with the CATEGORY (and why it is NOT the "
                            "adjacent ones), then the worldview, the primary message, the "
                            f"audience, the objections+answers, {competitor_note}and the "
                            "homepage message. Flag the PROOF STRATEGY plainly - what proof is "
                            "allowed and what is off-limits. Say this is now the strategy every "
                            "writer follows - on-strategy, and grounded in what the business "
                            "actually is (no invented platform or traction)."},
            {"type": "set_brand_strategy", "category": profile.get("company_category"),
             "pillars": len(profile.get("messaging_pillars") or []), "agent": self.ROLE,
             "competitors": [
                 r.get("competitor") for r in (profile.get("competitor_matrix") or [])
                 if r.get("competitor")
             ]},
        )

    # ── Helpers ────────────────────────────────────────────────────────────────

    # How the company sells, never what it works on: "SEO" is as much a product's feature as an
    # agency's service, and counting it once filed agentra.live (a product) as an agency.
    _PRODUCT_WORDS = re.compile(
        r"\b(saas|software\s+platform|our\s+platform|product\s+platform|"
        r"growth\s+acceleration\s+platform|log[\s-]?in|sign[\s-]?(?:up|in)|free\s+trial|"
        r"early\s+access|pricing\s+plans?|api\b|dashboard)\b",
        re.I,
    )
    _SERVICES_WORDS = re.compile(
        r"\b(agency|services?|consultation|consulting|clients?|case\s+stud|"
        r"we\s+help\s+business|retainers?|"
        r"happy\s+customers?|free\s+consultation|our\s+team\s+provides)\b",
        re.I,
    )
    _PLATFORM_CLAIM = re.compile(
        r"\b(platform|saas|software\s+platform|growth\s+acceleration\s+platform)\b",
        re.I,
    )

    @classmethod
    def _evidence_blob(cls, own: dict) -> str:
        if not isinstance(own, dict):
            return ""
        bits = [
            own.get("title") or "",
            own.get("meta_description") or "",
            " ".join(own.get("h2_sample") or []) if isinstance(own.get("h2_sample"), list)
            else (own.get("h2_sample") or ""),
            own.get("summary") or "",
        ]
        return " ".join(str(b) for b in bits if b)

    @classmethod
    def _business_model_from_evidence(cls, own: dict) -> str:
        """services | product | unclear - from site copy, not from ambition."""
        blob = cls._evidence_blob(own)
        if not blob:
            return "unclear"
        name = str((own or {}).get("company_name") or "").strip()
        if len(name) >= 3:
            blob = re.sub(re.escape(name), " ", blob, flags=re.I)
        svc = len(cls._SERVICES_WORDS.findall(blob))
        prod = len(cls._PRODUCT_WORDS.findall(blob))
        # A free trial, pricing plans and a log-in are what a product has and an agency does not;
        # a product FOR agencies mentions agencies and clients all the way down its page.
        if prod >= 2:
            return "product"
        if svc >= 2 and svc > prod:
            return "services"
        # One stray word is not a business model; filing a firm as services rewrites its category.
        if prod > 0 and svc == 0:
            return "product"
        return "unclear"

    @classmethod
    def _founder_claims_platform(cls, notes: str) -> bool:
        return bool(notes and cls._PLATFORM_CLAIM.search(notes))

    @classmethod
    def _ground_profile_to_evidence(
        cls, profile: dict, own: dict, *, notes: str = "",
    ) -> dict:
        """Deterministic guard: never leave a services firm labeled as a platform.

        Measured: Nucleo's site is a digital marketing & technology agency; ambition-
        altitude prompting produced 'Growth Acceleration Platform for SMBs' and banned
        the testimonials the homepage already publishes. Prompt alone is not enough.
        """
        out = dict(profile or {})
        model = cls._business_model_from_evidence(own)
        blob = cls._evidence_blob(own)
        founder_platform = cls._founder_claims_platform(notes)

        if model == "services" and not founder_platform:
            cat = str(out.get("company_category") or "")
            if cls._PLATFORM_CLAIM.search(cat) or not cat:
                out["company_category"] = (
                    "Digital growth partner for SMBs "
                    "(marketing, technology & AI services)"
                )
                out["category_confidence"] = min(
                    float(out.get("category_confidence") or 0.85), 0.9)
                reason = (out.get("category_reasoning") or "").strip()
                out["category_reasoning"] = (
                    (reason + " " if reason else "")
                    + "Grounded to SERVICES: site sells marketing/tech work via "
                    "consultation and client delivery, not a login product. "
                    "Category must not claim 'platform'."
                ).strip()
            nots = list(out.get("category_is_not") or [])
            if not any(
                isinstance(x, dict) and cls._PLATFORM_CLAIM.search(str(x.get("category") or ""))
                for x in nots
            ):
                nots.append({
                    "category": "SaaS / growth acceleration platform",
                    "why_not": (
                        "Buyers do not log into a Nucleo product; the company delivers "
                        "services (SEO, ads, development, AI solutions) as a partner."
                    ),
                })
            out["category_is_not"] = nots

            pos = str(out.get("company_positioning") or "")
            if cls._PLATFORM_CLAIM.search(pos):
                out["company_positioning"] = (
                    "The integrated digital growth partner for SMBs - marketing, "
                    "custom technology, and AI under one strategy, not a stack of "
                    "disconnected vendors."
                )
            mh = out.get("messaging_hierarchy") if isinstance(
                out.get("messaging_hierarchy"), dict) else {}
            mh = dict(mh)
            primary = str(mh.get("primary_message") or "")
            if cls._PLATFORM_CLAIM.search(primary) or not primary:
                mh["primary_message"] = (
                    "The digital growth partner that unifies marketing, technology, "
                    "and AI for SMBs."
                )
            out["messaging_hierarchy"] = mh

            tags = out.get("taglines") or []
            if isinstance(tags, list):
                out["taglines"] = [
                    cls._PLATFORM_CLAIM.sub("Partner", str(t)) if cls._PLATFORM_CLAIM.search(str(t))
                    else t
                    for t in tags
                ] or ["Growth, Unified.", "One Partner. All Growth Levers."]

            pitch = str(out.get("elevator_pitch") or "")
            if cls._PLATFORM_CLAIM.search(pitch):
                out["elevator_pitch"] = (
                    "We help SMBs grow by combining digital marketing, custom "
                    "development, and AI solutions under one accountable team."
                )

        # Proof must match what the site already publishes.
        proof = out.get("proof_strategy") if isinstance(out.get("proof_strategy"), dict) else {}
        proof = dict(proof)
        allowed = [str(x) for x in (proof.get("allowed_social_proof") or []) if str(x).strip()]
        banned = [str(x) for x in (proof.get("not_allowed") or []) if str(x).strip()]
        has_social = bool(re.search(
            r"\b(testimonial|review|happy\s+customers?|case\s+stud|client\s+success|"
            r"\d[\d,+]*\s*\+?\s*(clients?|customers?))\b",
            blob, re.I,
        ))
        if has_social:
            for label in (
                "Published client testimonials and reviews",
                "Case studies shown on the company site",
                "Client/customer counts published on the site (as written, not inflated)",
            ):
                if not any(label.lower() in a.lower() for a in allowed):
                    allowed.append(label)
            banned = [
                b for b in banned
                if not re.search(r"testimonial|client\s*count|case\s*stud|review", b, re.I)
            ]
            if not any("guarantee" in b.lower() or "unverified" in b.lower() for b in banned):
                banned.append("Unverified percentages, guarantees, or invented performance claims")
            proof["placeholder_strategy"] = (
                proof.get("placeholder_strategy")
                or "Use only proof already published on the site; never invent new numbers."
            )
        proof["allowed_social_proof"] = allowed
        proof["not_allowed"] = banned
        out["proof_strategy"] = proof
        return out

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
            from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT
            from app.core.http_client import get_client
            svc = SeoAuditService()
            target = url if url.lower().startswith("http") else "https://" + url
            page = svc._page(target)
            summary = ""
            try:
                r = get_client().get(target, timeout=15,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra/1.0)"},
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
