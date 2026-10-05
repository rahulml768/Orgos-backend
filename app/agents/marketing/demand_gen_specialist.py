"""Sage - Demand Generation Specialist.

Owns the step everyone else's work depends on and nobody owned: turning a visitor
into a captured lead. SEO and content bring people, ads bring people, social brings
people - and without a landing page, an offer worth an email address, and a form,
they all read something and leave unnamed.

Works on the `leads` table: everything here is built to fill it, and what it captures
is what Sales later works.
"""

from __future__ import annotations
import json
from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class DemandGenSpecialist(ContentBaseAgent):

    ROLE = "demand_gen_specialist"

    def _specialty_brief(self) -> str:
        from app.repositories.lead_repository import LeadRepository
        counts = {}
        try:
            counts = LeadRepository().counts_by_status(self.company_id)
        except Exception:
            pass
        captured = sum(counts.values())

        return (
            "YOU OWN CONVERSION - the moment a stranger becomes a name the company can "
            "contact. Traffic is somebody else's job; what happens to that traffic is "
            f"yours. Leads captured so far: {captured or 'none yet'}"
            + (f" ({counts})" if counts else "")
            + ".\n"
            "Principles that govern every capture asset:\n"
            "- Source of truth: when the task names a website, that site's brand, "
            "vocabulary, visuals, and stated offer beat our stored company strategy. "
            "Never apply a different company's positioning to it.\n"
            "- One promise, one ask: a landing page sells one offer and asks for one "
            "thing. A lead magnet must be worth an email by itself.\n"
            "- Evidence-bound commercial claims: trial length, 'free', pricing, "
            "guarantees, testimonials, and metrics only when the site evidence or the "
            "user's explicit offer states them. Inventing a 14-day trial is a lie.\n"
            "- Forms earn every field: ask for the fewest fields sales needs to act.\n"
            "Capture endpoint for any form you design: POST /api/v1/leads/public/{company_id} "
            "with email, name, company_name, message, source_detail and utm."
        )

    def _extra_llm_context(self, recall_query: str) -> str:
        # Sage writes landing pages and lead magnets - both are pure conversion copy that
        # must sell the company's positioning, not a generic offer. Inject the strategy so
        # every capture asset leads with the category and worldview the strategist set.
        return self._brand_profile_block().strip()

    def _capability_families(self) -> dict:
        """Group demand-gen tools by the job so Sage opens only the relevant toolkit."""
        return {
            "CAPTURE": (
                "building the assets that turn a visitor into a lead - the lead magnet, "
                "the landing page (write it, publish it), the capture form, and auditing "
                "a page for what is losing people",
                ("design_lead_magnet", "write_landing_page", "design_capture_form",
                 "publish_landing_page", "conversion_audit"),
            ),
            "LEADS": (
                "working the leads actually captured - review their quality against the "
                "ICP, score them for sales-readiness, and read where the pipeline stands",
                ("lead_quality_review", "score_leads", "lead_pipeline_status"),
            ),
            "OPTIMIZE": (
                "improving an existing conversion asset - strengthen the offer, sharpen "
                "CTA copy, audit form friction, or plan controlled A/B experiments "
                "without inventing lift",
                ("optimize_offer", "optimize_cta", "analyze_form", "generate_ab_tests"),
            ),
            "MEASURE": (
                "finding where demand turns into pipeline - analyze real funnel stage "
                "counts and attribute captured or converted leads to their actual sources",
                ("analyze_funnel", "lead_source_attribution"),
            ),
            "PLAN": (
                "targeting and direction for the whole motion - define the ICP, design "
                "the full-funnel demand-gen plan, and scan for the next opportunity",
                ("define_icp", "demand_gen_plan", "market_opportunity_engine"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "design_lead_magnet",
                "Design a lead magnet worth giving an email for - the offer, its format, "
                "what's inside, who it's for, and how it gets promoted. Exports an outline.",
                {"audience": {"type": "string"},
                 "problem": {"type": "string", "description": "The pain it solves"},
                 "format_hint": {"type": "string", "description": "ebook, template, checklist, calculator, webinar"}},
                ["audience", "problem"],
            ),
            tool(
                "write_landing_page",
                "Write a conversion-focused landing page: headline, subhead, sections, "
                "proof, objection handling and CTA copy. Exports the full page copy. When "
                "the user names a website (e.g. agentra.live), pass it as target_website "
                "so the page uses THAT site's brand and messaging — not the Orgos account "
                "company profile if it is a different brand.",
                {"offer": {"type": "string"}, "audience": {"type": "string"},
                 "goal": {"type": "string", "description": "demo, trial, download, waitlist"},
                 "target_website": {"type": "string",
                                    "description": "The site this page is FOR — URL from the user's request"},
                 "proof_points": {"type": "array", "items": {"type": "string"}}},
                ["offer", "audience"],
            ),
            tool(
                "design_capture_form",
                "Specify the form for an offer: which fields, why each one earns its place, "
                "validation, and the thank-you/next step. Exports a field table.",
                {"offer": {"type": "string"},
                 "sales_needs": {"type": "string", "description": "What sales must know to act"}},
                ["offer"],
            ),
            tool(
                "conversion_audit",
                "Audit a page or funnel step for what is losing people: clarity, friction, "
                "trust gaps, CTA weakness. Recommendations only - no invented metrics.",
                {"page_or_step": {"type": "string"}, "observed": {"type": "string",
                 "description": "Any real numbers the owner has, if any"}},
                ["page_or_step"],
            ),
            tool(
                "optimize_offer",
                "Improve an existing offer for a specific audience and conversion goal. "
                "Returns grounded alternatives, the recommended offer, what changed, and "
                "the hypothesis to test. Never invents an expected conversion lift.",
                {
                    "current_offer": {"type": "string"},
                    "audience": {"type": "string"},
                    "goal": {"type": "string", "description": "demo, trial, audit, download, waitlist"},
                    "constraints": {"type": "array", "items": {"type": "string"}},
                    "proof_points": {"type": "array", "items": {"type": "string"}},
                },
                ["current_offer", "audience"],
            ),
            tool(
                "optimize_cta",
                "Rewrite a weak CTA into specific, value-led options that match the offer, "
                "audience, funnel goal, and placement. Gives one recommendation and why.",
                {
                    "current_cta": {"type": "string"},
                    "offer": {"type": "string"},
                    "audience": {"type": "string"},
                    "goal": {"type": "string"},
                    "placement": {"type": "string", "description": "hero, form, pricing, final CTA"},
                },
                ["current_cta", "offer"],
            ),
            tool(
                "analyze_form",
                "Audit a lead form for conversion friction: field necessity, ordering, "
                "labels, validation, CTA continuity, trust/privacy, accessibility, mobile "
                "effort, and post-submit expectations. Calculates abandonment only from "
                "real page-view/form-start/submission counts supplied by the user.",
                {
                    "form_name": {"type": "string"},
                    "goal": {"type": "string"},
                    "audience": {"type": "string"},
                    "offer": {"type": "string"},
                    "fields": {
                        "type": "array",
                        "items": {"type": "object", "properties": {
                            "name": {"type": "string"},
                            "label": {"type": "string"},
                            "type": {"type": "string"},
                            "required": {"type": "boolean"},
                        }},
                    },
                    "form_cta": {"type": "string"},
                    "trust_copy": {"type": "string"},
                    "page_views": {"type": "integer"},
                    "form_starts": {"type": "integer"},
                    "submissions": {"type": "integer"},
                },
                ["goal", "fields"],
            ),
            tool(
                "analyze_funnel",
                "Analyze real counts through a demand funnel and identify exact drop-offs. "
                "Pass ordered stages as [{name,count}], e.g. ad clicks, landing-page views, "
                "form starts, leads, demos, customers. If counts are absent, reports the "
                "tracking gap instead of inventing a 62% drop-off.",
                {
                    "funnel_name": {"type": "string"},
                    "stages": {
                        "type": "array",
                        "items": {"type": "object", "properties": {
                            "name": {"type": "string"},
                            "count": {"type": "integer"},
                        }},
                    },
                    "date_range": {"type": "string"},
                },
            ),
            tool(
                "generate_ab_tests",
                "Plan prioritized A/B experiments for a landing page or offer. Each test "
                "changes one variable, states a hypothesis and primary metric, and avoids "
                "invented lift or sample-size claims when baseline data is missing.",
                {
                    "page_or_offer": {"type": "string"},
                    "goal": {"type": "string"},
                    "current_headline": {"type": "string"},
                    "current_cta": {"type": "string"},
                    "audience": {"type": "string"},
                    "constraints": {"type": "array", "items": {"type": "string"}},
                },
                ["page_or_offer", "goal"],
            ),
            tool(
                "lead_source_attribution",
                "Show which channels are producing real captured, qualified, and converted "
                "leads using saved source/source_detail/UTM data. Reports unattributed leads "
                "and data quality; never estimates traffic or leads that were not captured.",
                {
                    "limit": {"type": "integer"},
                    "since": {"type": "string", "description": "Optional ISO date, inclusive"},
                    "until": {"type": "string", "description": "Optional ISO date, inclusive"},
                },
            ),
            tool(
                "publish_landing_page",
                "Put a landing page on the live site so it can start capturing leads. Saves "
                "a draft and requests approval - nothing is public until a human agrees. Use "
                "after write_landing_page: pass that page's actual sections, not a summary.",
                {
                    "title": {"type": "string", "description": "Internal name and page title"},
                    "offer": {"type": "string"},
                    "headline": {"type": "string"},
                    "subhead": {"type": "string"},
                    "sections": {"type": "array", "description": "[{heading, body}]",
                                 "items": {"type": "object", "properties": {
                                     "heading": {"type": "string"}, "body": {"type": "string"}}}},
                    "objections": {"type": "array", "description": "[{objection, answer}]",
                                   "items": {"type": "object", "properties": {
                                       "objection": {"type": "string"}, "answer": {"type": "string"}}}},
                    "trust_elements": {"type": "array", "items": {"type": "string"}},
                    "cta": {"type": "string", "description": "Button text"},
                    "goal": {"type": "string", "description": "demo | trial | download | waitlist"},
                    "meta_description": {"type": "string"},
                    "slug": {"type": "string", "description": "URL slug - from the title if omitted"},
                },
                ["title", "headline"],
            ),
            tool(
                "lead_quality_review",
                "Read the leads actually captured and judge whether they are the right people "
                "- fit against the ICP, what the good ones have in common, and what is pulling "
                "in the wrong ones. Reads real leads, never invents them.",
                {"limit": {"type": "integer"}},
            ),
            tool(
                "score_leads",
                "Score captured leads for sales-readiness and write the score onto each lead "
                "with the reason. Scores unscored leads by default so sales sees the strongest "
                "first instead of the newest.",
                {"limit": {"type": "integer"},
                 "rescore": {"type": "boolean", "description": "Also re-score already-scored leads"}},
            ),
            tool(
                "lead_pipeline_status",
                "Where inbound leads actually stand right now - counts by status, recent "
                "arrivals, and which source produced them. Reads real captured leads.",
                {"limit": {"type": "integer"}},
            ),
            tool(
                "define_icp",
                "Define the demand-gen Ideal Customer Profile for a goal: industry, company size, "
                "geography, the decision-makers to reach, their pain points and where they pay "
                "attention. Backed by live market research, not assumption. This targets the whole "
                "demand-gen motion, so everything downstream (content, channels, ads) points at "
                "the same buyer.",
                {"product": {"type": "string"}, "goal": {"type": "string"},
                 "market": {"type": "string", "description": "e.g. US SaaS, UK e-commerce"}},
                ["product"],
            ),
            tool(
                "demand_gen_plan",
                "Design the full-funnel demand-gen MOTION for a goal and hand each step to the "
                "right specialist: ICP -> market research -> buying signals to watch -> content "
                "needed (SEO/content specialist) -> channels & campaigns (campaign manager) -> "
                "email nurture (email specialist) -> qualified-lead handoff to Sales. The output "
                "names the owner of every step so it runs as a coordinated team, not a solo plan. "
                "A proposal for the founder to approve before kickoff.",
                {"goal": {"type": "string"}, "icp": {"type": "string", "description": "The target ICP, if already defined"},
                 "channels": {"type": "array", "items": {"type": "string"}}},
                ["goal"],
            ),
            tool(
                "market_opportunity_engine",
                "Scan for demand-gen OPPORTUNITIES from real signals: rising search demand for a "
                "topic, competitor moves and gaps (from watched entities and research), and "
                "untapped segments - then recommend the campaigns to seize them. Any impact "
                "figure is a clearly-labelled PROJECTION with its assumptions, never a promised "
                "number. Use to surface where the next growth is before competitors take it.",
                {"topic": {"type": "string", "description": "Product/topic area to scan"},
                 "competitors": {"type": "array", "items": {"type": "string"}}},
                ["topic"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "design_lead_magnet": self._design_lead_magnet,
            "write_landing_page": self._write_landing_page,
            "design_capture_form": self._design_capture_form,
            "conversion_audit": self._conversion_audit,
            "optimize_offer": self._optimize_offer,
            "optimize_cta": self._optimize_cta,
            "analyze_form": self._analyze_form,
            "analyze_funnel": self._analyze_funnel,
            "generate_ab_tests": self._generate_ab_tests,
            "lead_source_attribution": self._lead_source_attribution,
            "publish_landing_page": self._publish_landing_page,
            "lead_quality_review": self._lead_quality_review,
            "score_leads": self._score_leads,
            "lead_pipeline_status": self._lead_pipeline_status,
            "define_icp": self._define_icp,
            "demand_gen_plan": self._demand_gen_plan,
            "market_opportunity_engine": self._market_opportunity_engine,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── ICP / motion / opportunity engine ──────────────────────────────────────

    def _define_icp(self, args: dict):
        product = (args.get("product") or "").strip()
        if not product:
            return self._err("define_icp", "product required")
        goal = args.get("goal") or ""
        market = args.get("market") or ""
        findings = self.web_research([
            f"{product} target customers {market}",
            f"who buys {product} decision makers {market}",
            f"{product} buyer pain points {market}",
        ])
        spec = self._llm_json_ctx(
            f"Define the demand-gen ICP for '{product}'"
            + (f" (goal: {goal})" if goal else "") + (f", market: {market}" if market else "") + ".\n"
            "Ground it in the research below; where the research is thin, mark that field as an "
            "assumption to confirm rather than stating it as fact.\n"
            "Return JSON: {\"industry\": str, \"company_size\": str, \"geography\": str, "
            "\"decision_makers\": [str], \"pain_points\": [str], \"where_they_gather\": [str], "
            "\"assumptions\": [str (fields you had to guess)]}",
            evidence=findings, recall_query=f"ICP {product}", max_tokens=1400)
        if not spec:
            return self._empty_llm("define_icp")
        rows = [["Industry", spec.get("industry")], ["Company size", spec.get("company_size")],
                ["Geography", spec.get("geography")],
                ["Decision makers", ", ".join(spec.get("decision_makers") or [])],
                ["Pain points", "; ".join(spec.get("pain_points") or [])],
                ["Where they gather", ", ".join(spec.get("where_they_gather") or [])]]
        self._publish_table(f"ICP - {product[:40]}", ["field", "value"], rows)
        return (
            {"success": True, "product": product, "icp": spec,
             "assumptions": spec.get("assumptions"),
             "instruction": "Present the ICP. It's research-backed where the research was solid; "
                            "the fields in 'assumptions' are guesses to confirm with the founder - "
                            "flag them as such, don't present them as established fact."},
            {"type": "define_icp", "product": product, "agent": self.ROLE},
        )

    def _demand_gen_plan(self, args: dict):
        goal = (args.get("goal") or "").strip()
        if not goal:
            return self._err("demand_gen_plan", "goal required")
        icp = args.get("icp") or ""
        channels = ", ".join(args.get("channels") or []) or "the best-fit channels"

        # The real team available to own each step - so the motion assigns work to
        # specialists that exist, not to roles it wishes it had.
        team = ""
        try:
            agents = self._agents.get_by_department(self._dept_id) or []
            team = ", ".join(sorted({(a.get("role") or "") for a in agents
                                     if a.get("role") and "director" not in (a.get("role") or "").lower()}))
        except Exception:
            pass
        team_line = team or "seo_specialist, content_writer, campaign_manager, email_marketing_manager"
        spec = self._llm_json_ctx(
            f"Design a full-funnel demand-gen motion for: {goal}"
            + (f"\nICP: {icp}" if icp else "") + f"\nChannels: {channels}\n"
            f"Installed specialists who can own steps: {team_line}\n\n"
            "Sequence the motion (ICP -> research -> buying signals -> content -> channels/campaigns "
            "-> email nurture -> qualified-lead handoff to Sales). For EACH step give the owner "
            "(a real installed role) and what they produce. Assign nothing to a role not available.\n"
            "Return JSON: {\"steps\": [{\"step\": str, \"owner_role\": str, \"output\": str}], "
            "\"handoff\": str, \"kpis\": [str]}",
            recall_query=f"demand gen {goal}", max_tokens=1800)
        if not spec:
            return self._empty_llm("demand_gen_plan")
        steps = spec.get("steps") or []
        rows = [[s.get("step"), s.get("owner_role"), s.get("output")] for s in steps]
        self._publish_table(f"Demand-gen motion - {goal[:40]}", ["step", "owner", "produces"], rows)
        return (
            {"success": True, "goal": goal, "steps": steps, "handoff": spec.get("handoff"),
             "kpis": spec.get("kpis"), "status": "Proposed - confirm before kickoff",
             "instruction": "Present the motion as a coordinated plan: each step, its owner "
                            "(a real specialist on the team), and what they produce - ending in the "
                            "qualified-lead handoff to Sales. This is a PROPOSAL; offer to kick off "
                            "step 1 by consulting that specialist once the founder confirms. Frame "
                            "it as the team working as one, not you doing it all."},
            {"type": "demand_gen_plan", "goal": goal, "steps": len(steps), "agent": self.ROLE},
        )

    def _market_opportunity_engine(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return self._err("market_opportunity_engine", "topic required")
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]

        # Real signals to reason over.
        signals = {}
        try:
            from app.repositories.watch_repository import SignalRepository
            moved = SignalRepository().recent(self.company_id, limit=10)
            if moved:
                signals["watched_movements"] = [{"entity": s.get("entity_name"), "headline": s.get("headline")}
                                                for s in moved]
        except Exception:
            pass
        demand = self.web_research([
            f"{topic} search demand trend 2026",
            f"{topic} rising keywords interest",
            *( [f"{c} weakness gap reviews" for c in competitors] ),
        ])
        spec = self._llm_json_ctx(
            f"Scan for demand-gen opportunities around '{topic}'. Reason ONLY over the real signals "
            "below - rising demand, competitor gaps, and any watched-entity movements. Recommend "
            "the campaigns to seize each opportunity.\n"
            "CRITICAL: any impact number (extra leads, % lift) is a PROJECTION - put it in "
            "'projected_impact' with the assumption it rests on, and NEVER state it as a fact or a "
            "promise. If you cannot ground an opportunity in a signal below, leave it out.\n"
            "Return JSON: {\"opportunities\": [{\"opportunity\": str, \"signal\": str (what it's "
            "based on), \"recommended_campaign\": str, \"projected_impact\": str (labelled estimate "
            "+ assumption)}], \"summary\": str}",
            evidence=(f"WATCHED SIGNALS: {json.dumps(signals)}\n\nRESEARCH:\n{demand[:4000]}"),
            recall_query=f"opportunities {topic}", max_tokens=2000)
        if not spec:
            return self._empty_llm("market_opportunity_engine")
        opps = spec.get("opportunities") or []
        rows = [[o.get("opportunity"), o.get("signal"), o.get("recommended_campaign"),
                 o.get("projected_impact")] for o in opps]
        self._publish_table(f"Market opportunities - {topic[:40]}",
                            ["opportunity", "based on signal", "recommended campaign", "projected impact (est.)"], rows)
        return (
            {"success": True, "topic": topic, "opportunities": opps, "summary": spec.get("summary"),
             "instruction": "Present the opportunities, each tied to the real signal it came from and "
                            "the campaign to seize it. Impact figures are PROJECTIONS - say so every "
                            "time ('estimated', 'if X holds'), never a promised number. That honesty "
                            "is what separates this from a hype tool. Offer to turn the top "
                            "opportunity into a demand-gen motion."},
            {"type": "market_opportunity_engine", "topic": topic, "count": len(opps), "agent": self.ROLE},
        )

    # ── Tools ────────────────────────────────────────────────────────────────

    def _design_lead_magnet(self, args: dict):
        audience = (args.get("audience") or "").strip()
        problem = (args.get("problem") or "").strip()
        if not audience or not problem:
            return self._err("design_lead_magnet", "audience and problem required")
        spec = self._llm_json_ctx(
            'Design ONE lead magnet. It must be worth an email address by itself - if the '
            'same value is already free elsewhere, pick a different angle. Return JSON '
            '{"title":"","format":"","promise":"","outline":[""],"who_its_for":"",'
            '"why_worth_an_email":"","promotion":[""],"effort":"low|medium|high"}',
            f"Audience: {audience}\nProblem: {problem}\nFormat hint: {args.get('format_hint','')}",
            recall_query=f"lead magnet {audience} {problem}",
        )
        if not spec.get("title"):
            return self._empty_llm("design_lead_magnet")
        rows = [[i + 1, s] for i, s in enumerate(spec.get("outline") or []) if s]
        self._publish_table(f"Lead magnet - {spec.get('title','')[:40]}", ["#", "section"], rows)
        self._auto_save(f"Lead magnet designed: {spec.get('title')} ({spec.get('format')}) "
                        f"for {audience[:40]}")
        return ({"success": True, "lead_magnet": spec,
                 "instruction": "Present the offer and why it earns an email. Next step is a "
                                "landing page and a capture form for it."},
                {"type": "lead_magnet_designed", "agent": self.ROLE})

    def _write_landing_page(self, args: dict):
        offer = (args.get("offer") or "").strip()
        audience = (args.get("audience") or "").strip()
        if not offer or not audience:
            return self._err("write_landing_page", "offer and audience required")

        from app.services.content.landing_page_target import (
            build_target_context,
            format_target_evidence,
            hosts_match,
            resolve_target_website,
        )

        target_url = resolve_target_website(
            explicit=args.get("target_website") or "",
            task=getattr(self, "_task", "") or "",
            company_website=self._company_website(),
        )
        target_ctx = build_target_context(target_url) if target_url else {}
        own_site = self._company_website()
        for_external_site = bool(
            target_url and own_site and not hosts_match(target_url, own_site)
        ) or bool(target_url and not own_site)

        # An offer and an audience nobody stated get invented, and they get invented from
        # the brand name: "nucleoanalytics.com" produced "free 30-day trial" for "BI pros
        # and data analysts", and a digital marketing agency was handed a dashboard-product
        # page - hero, trial signup and all. The site evidence was correct and complete the
        # whole time; the invented offer simply outranked it, because the prompt admits
        # commercial terms "present in the site evidence OR the user's explicit offer" and
        # the tool cannot see that this one was not the user's.
        assumed = [n for n, v in (("offer", offer), ("audience", audience))
                   if not self._founder_supplied(v)]
        offer_note = ""
        if assumed and target_ctx.get("site_content"):
            offer_note = (
                "\n\nTHE OFFER AND AUDIENCE BELOW WERE NOT GIVEN BY THE FOUNDER - "
                f"{' and '.join(assumed)} " + ("was" if len(assumed) == 1 else "were")
                + " chosen for this run. Take them from the site evidence instead: build the "
                  "page around what this business actually sells, to whom it actually sells "
                  "it, in its own words. Do NOT state a trial, a price, a guarantee or a "
                  "timeframe that the site does not - an offer we invented is one the "
                  "founder has to honour or retract after it is live."
            )

        evidence_parts = [
            f"Offer: {offer}\nAudience: {audience}\nGoal: {args.get('goal', 'demo')}\n"
            f"Proof points provided: {', '.join(args.get('proof_points') or []) or '(none given)'}"
            + offer_note,
        ]
        if target_ctx.get("url"):
            evidence_parts.append(format_target_evidence(target_ctx))

        spec = self._llm_json_ctx(
            "Audit the inspected website, then design a complete conversion page from that "
            "evidence. Use a real narrative (hero, problem, differentiated value, how it works, "
            "use cases/outcomes, objections, final CTA, form) with 5-8 substantive sections. "
            "Each section needs a heading, body, and concrete bullets that carry meaning — "
            "never empty placeholder content. "
            # The escape hatch has to close when the "explicit offer" is our own invention,
            # or the instruction keeps licensing exactly what went wrong. Stated once at the
            # top, where a note further down was losing to it.
            + ("Ground vocabulary and commercial terms in the SITE EVIDENCE ONLY - the offer "
               "and audience arguments were assumed, not given, so they carry no authority "
               "over what this business sells or promises.\n" if assumed else
               "Ground vocabulary and commercial terms in the site evidence / explicit "
               "offer only.\n")
            + "Return JSON exactly shaped as: "
            '{"site_audit":{"positioning":"","audience":"","primary_offer":"","current_cta":"",'
            '"visual_direction":"","strengths":[""],"conversion_gaps":[""],"pages_reviewed":[""]},'
            '"eyebrow":"","headline":"","subhead":"","cta":"","secondary_cta":"",'
            '"sections":[{"kind":"problem|value|how_it_works|use_cases|outcomes|comparison",'
            '"eyebrow":"","heading":"","body":"","bullets":[""],"panel_title":"",'
            '"panel_points":[""]}],'
            '"trust_elements":[""],'
            '"objections":[{"objection":"","answer":""}],'
            '"final_cta":{"heading":"","body":"","cta":""},'
            '"form_heading":"","form_subhead":"","form_fields":["name","email","company"],'
            '"meta_description":""}.',
            "\n\n".join(evidence_parts),
            max_tokens=4000,
            recall_query=f"landing page {offer} {audience} brand voice",
            include_company_context=not for_external_site,
        )
        if not spec.get("headline") or len(spec.get("sections") or []) < 3:
            return self._empty_llm("write_landing_page")
        rows = [[s.get("heading", ""), (s.get("body") or "")[:300]]
                for s in (spec.get("sections") or []) if isinstance(s, dict)]
        page_title = target_ctx.get("brand_name") or offer
        self._publish_table(f"Landing page - {page_title[:40]}", ["section", "copy"], rows)

        preview = self._publish_landing_page_preview(
            f"Landing page - {page_title[:40]}",
            self._landing_page_render_spec(spec, offer, target_ctx=target_ctx or None),
        )

        self._auto_save(f"Landing page written for '{offer[:40]}': {spec.get('headline','')[:60]}")
        audit = spec.get("site_audit") or {}
        # Commercial specifics the page states that nothing we read supports.
        #
        # Asked to rewrite this site's own pricing page, the page WAS fetched and its own
        # words were in the evidence - "the Starter plan is free forever, no credit card" -
        # and the draft came back pricing Starter at $19/mo with 5 GB of storage, 24/7
        # support and "thousands of teams", ending "ready for publishing". Instruction alone
        # cannot hold here: the failure is the model overriding the instruction, and it had
        # already been written twice above. So the claims are checked against what we read,
        # and whatever is ours gets labelled as a proposal instead of shipped as fact.
        import json as _json
        _unconfirmed = self.unconfirmed_claims(
            _json.dumps(spec, ensure_ascii=False),
            target_ctx.get("site_content") or "",
            " ".join(str(p) for p in (args.get("proof_points") or [])),
            offer, audience,
        )
        instruction = (
            "Present the completed professional page and briefly state that it was based on "
            f"an audit of {target_url or 'the company website'}. Note that the form posts to "
            "the lead capture endpoint so submissions become real leads."
        )
        if _unconfirmed:
            instruction = (
                "BEFORE anything else, tell the founder plainly that this draft states "
                "commercial specifics the site does not: " + ", ".join(_unconfirmed[:8])
                + ". These were written by us, not read from the page, so they are PROPOSALS "
                "the founder must confirm or correct - list them and ask which are right. Do "
                "NOT describe the page as ready to publish or offer to push it live while "
                "they stand. Then present the rest of the page normally. " + instruction
            )
        if target_ctx.get("audit_coverage") == "limited_html_shell":
            instruction += (
                " Be transparent that the target is JavaScript-rendered, so the automated "
                "audit used its HTML metadata and visual stylesheet plus the user's offer; "
                "do not claim the full rendered site copy was inspected."
            )
        if preview:
            instruction += (" A full designed preview of this page was also published as a "
                            "file - point the founder to it as a real, open-able preview page, "
                            "not just copy in chat.")
        return ({"success": True, "page": spec, "site_audit": audit,
                 # Surfaced on the result too, so a caller that never reads `instruction`
                 # still cannot treat the page as finished.
                 "unconfirmed_claims": _unconfirmed,
                 "ready_to_publish": not _unconfirmed,
                 "target_website": target_url,
                 "audit_coverage": target_ctx.get("audit_coverage"),
                 "instruction": instruction},
                {"type": "landing_page_written", "agent": self.ROLE,
                 "target_website": target_url,
                 "pages_reviewed": len(target_ctx.get("source_pages") or []),
                 "audit_coverage": target_ctx.get("audit_coverage")})

    def _brand_visuals(self, url: str | None = None) -> dict:
        """Real colour/font/theme signals off a live site — the target URL when the user
        named one, otherwise our stored company website. Cached per URL per run."""
        website = (url or "").strip() or self._company_website()
        cache: dict = getattr(self, "_brand_visuals_memo", None) or {}
        if website in cache:
            return cache[website]
        result: dict = {"accent": None, "font_family": None, "dark": None}
        if website:
            try:
                from app.services.content.brand_visuals import extract_brand_visuals
                result = extract_brand_visuals(website)
            except Exception as e:
                log.warning(f"brand_visuals extraction failed: {e}")
        cache[website] = result
        self._brand_visuals_memo = cache
        return result

    def _landing_page_render_spec(self, spec: dict, offer: str,
                                  *, target_ctx: dict | None = None) -> dict:
        """Map the copy LLM's JSON into the shared landing-page renderer's spec shape."""
        raw_fields = [f for f in (spec.get("form_fields") or []) if isinstance(f, str) and f.strip()]
        fields = []
        for name in (raw_fields or ["name", "email", "message"]):
            raw = name.strip().lower()
            label = name.strip()
            # The capture endpoint (POST /leads/public/{id}) only reads specific keys
            # (email, name, phone, company_name, message) - whatever label the copy LLM
            # invented ("Phone (Optional)", "Your Company") must map to THAT key, or the
            # field silently never reaches the lead record even though it renders fine.
            ftype, required, key = "text", False, None
            if "email" in raw:
                key, ftype, required = "email", "email", True
            elif "company" in raw:
                key = "company_name"
            elif "phone" in raw or raw in ("tel", "mobile"):
                key, ftype = "phone", "tel"
            elif raw in ("message", "comment", "comments", "notes") or "message" in raw:
                key, ftype = "message", "textarea"
            elif raw == "name" or "your name" in raw or "full name" in raw:
                key, required = "name", True
            if not key or any(f["name"] == key for f in fields):
                continue  # unrecognised (endpoint would drop it) or already added
            fields.append({"name": key, "label": label, "type": ftype, "required": required})
        if not fields:
            fields = [{"name": "name", "label": "Name", "type": "text", "required": True},
                     {"name": "email", "label": "Email", "type": "email", "required": True}]
        target = target_ctx or {}
        target_url = (target.get("url") or "").strip()
        brand_name = (target.get("brand_name") or "").strip() or self._company_name()
        visuals = target.get("visuals") if target.get("visuals") else self._brand_visuals(target_url)
        return {
            "company_name": brand_name,
            "eyebrow": (spec.get("eyebrow") or spec.get("goal") or "").strip() or None,
            "headline": spec.get("headline") or offer,
            "subheadline": spec.get("subhead") or "",
            "primary_cta": spec.get("cta") or "Get Started",
            "secondary_cta": spec.get("secondary_cta") or "",
            "sections": spec.get("sections") or [],
            "trust_elements": spec.get("trust_elements") or [],
            "objections": spec.get("objections") or [],
            "final_cta": spec.get("final_cta") or {},
            "form_heading": spec.get("form_heading") or "",
            "form_subhead": spec.get("form_subhead") or "",
            "meta_description": spec.get("meta_description") or "",
            "source_url": target_url,
            "logo_url": (target.get("site_facts") or {}).get("logo_url"),
            "accent": visuals.get("accent"),
            "font_family": visuals.get("font_family"),
            "dark": visuals.get("dark"),
            "form": {"company_id": self.company_id, "submit_label": spec.get("cta") or "Get Started",
                     "fields": fields},
        }

    def _design_capture_form(self, args: dict):
        offer = (args.get("offer") or "").strip()
        if not offer:
            return self._err("design_capture_form", "offer required")
        spec = self._llm_json_ctx(
            'Specify the smallest form that still lets sales act. For EVERY field give the '
            'reason it earns its place; drop anything you cannot justify. Return JSON '
            '{"fields":[{"name":"","label":"","required":true,"why":""}],"submit_label":"",'
            '"thank_you":"","next_step":"","fields_deliberately_omitted":[""]}',
            f"Offer: {offer}\nWhat sales needs to act: {args.get('sales_needs','') or '(not specified)'}",
            recall_query=f"capture form {offer}",
        )
        if not spec.get("fields"):
            return self._empty_llm("design_capture_form")
        rows = [[f.get("name", ""), f.get("label", ""), "yes" if f.get("required") else "no",
                 f.get("why", "")] for f in (spec.get("fields") or []) if isinstance(f, dict)]
        self._publish_table(f"Capture form - {offer[:40]}",
                            ["field", "label", "required", "why it earns its place"], rows)
        return ({"success": True, "form": spec,
                 "endpoint": "POST /api/v1/leads/public/{company_id}",
                 "instruction": "Present the fields and what was deliberately left out. "
                                "Name the endpoint the form posts to."},
                {"type": "capture_form_designed", "agent": self.ROLE})

    def _optimize_offer(self, args: dict):
        current = (args.get("current_offer") or "").strip()
        audience = (args.get("audience") or "").strip()
        if not current or not audience:
            return self._err("optimize_offer", "current_offer and audience required")
        constraints = [str(x).strip() for x in (args.get("constraints") or []) if str(x).strip()]
        proof = [str(x).strip() for x in (args.get("proof_points") or []) if str(x).strip()]
        spec = self._llm_json_ctx(
            "Optimize this demand-generation offer. Improve perceived value, specificity, "
            "time-to-value, risk reversal, and fit for the audience while staying inside the "
            "given constraints and proof. Do not turn a service into a free audit unless the "
            "company can actually deliver that audit. Do not invent scarcity, guarantees, "
            "bonuses, trial terms, metrics, or expected conversion lift. Return JSON "
            '{"diagnosis":"","options":[{"offer":"","value_exchange":"","why_it_may_work":"",'
            '"delivery_requirements":[""],"risk":""}],"recommended_offer":"",'
            '"recommendation_reason":"","test_hypothesis":"","success_metric":""}.',
            f"Current offer: {current}\nAudience: {audience}\nGoal: {args.get('goal') or 'lead'}\n"
            f"Constraints: {constraints or '(none provided)'}\n"
            f"Real proof available: {proof or '(none provided)'}",
            recall_query=f"offer positioning {current} {audience}",
            max_tokens=2200,
        )
        options = [o for o in (spec.get("options") or []) if isinstance(o, dict)]
        if not spec.get("recommended_offer") or not options:
            return self._empty_llm("optimize_offer")
        rows = [[o.get("offer"), o.get("value_exchange"), o.get("why_it_may_work"),
                 o.get("risk")] for o in options]
        self._publish_table(f"Offer optimization - {current[:40]}",
                            ["offer", "value exchange", "why it may work", "risk"], rows)
        return (
            {"success": True, "current_offer": current, "optimization": spec,
             "impact": "Hypothesis only — validate with an A/B test; no lift is predicted.",
             "instruction": "Show the diagnosis, alternatives, and recommendation. Describe "
                            "conversion impact as a hypothesis to test, never an expected lift."},
            {"type": "offer_optimized", "agent": self.ROLE,
             "options": len(options), "recommended_offer": spec.get("recommended_offer")},
        )

    def _optimize_cta(self, args: dict):
        current = (args.get("current_cta") or "").strip()
        offer = (args.get("offer") or "").strip()
        if not current or not offer:
            return self._err("optimize_cta", "current_cta and offer required")
        spec = self._llm_json_ctx(
            "Optimize this CTA for clarity, value, action, and continuity with the offer. "
            "Keep button copy concise and honest. Do not add 'free', urgency, guarantees, "
            "or a deliverable unless the offer explicitly supports it. Return JSON "
            '{"diagnosis":"","options":[{"cta":"","angle":"","best_placement":"",'
            '"why_it_may_work":""}],"recommended_cta":"","recommendation_reason":"",'
            '"microcopy":"","test_hypothesis":"","primary_metric":""}.',
            f"Current CTA: {current}\nOffer: {offer}\nAudience: {args.get('audience') or '(not specified)'}\n"
            f"Goal: {args.get('goal') or 'conversion'}\nPlacement: {args.get('placement') or 'unspecified'}",
            recall_query=f"CTA {offer} {args.get('audience') or ''}",
            max_tokens=1800,
        )
        options = [o for o in (spec.get("options") or []) if isinstance(o, dict)]
        if not spec.get("recommended_cta") or not options:
            return self._empty_llm("optimize_cta")
        self._publish_table(
            f"CTA optimization - {current[:40]}",
            ["CTA", "angle", "placement", "why it may work"],
            [[o.get("cta"), o.get("angle"), o.get("best_placement"),
              o.get("why_it_may_work")] for o in options],
        )
        return (
            {"success": True, "current_cta": current, "optimization": spec,
             "instruction": "Lead with the recommended CTA and explain its continuity with "
                            "the offer. Frame performance as a test hypothesis, not a forecast."},
            {"type": "cta_optimized", "agent": self.ROLE,
             "options": len(options), "recommended_cta": spec.get("recommended_cta")},
        )

    @staticmethod
    def _form_metrics(*, page_views=None, form_starts=None, submissions=None) -> dict:
        def count(value):
            try:
                parsed = int(value)
                return parsed if parsed >= 0 else None
            except (TypeError, ValueError):
                return None

        views, starts, submits = count(page_views), count(form_starts), count(submissions)
        data_issues = []
        if views is not None and starts is not None and starts > views:
            data_issues.append("form_starts exceeds page_views")
        if starts is not None and submits is not None and submits > starts:
            data_issues.append("submissions exceeds form_starts")
        if views is not None and submits is not None and submits > views:
            data_issues.append("submissions exceeds page_views")

        metrics = {
            "page_views": views,
            "form_starts": starts,
            "submissions": submits,
            "start_rate": None,
            "completion_rate": None,
            "abandonment_rate": None,
            "view_to_submission_rate": None,
            "data_issues": data_issues,
        }
        if not data_issues:
            if views:
                if starts is not None:
                    metrics["start_rate"] = round(starts / views * 100, 1)
                if submits is not None:
                    metrics["view_to_submission_rate"] = round(submits / views * 100, 1)
            if starts:
                if submits is not None:
                    metrics["completion_rate"] = round(submits / starts * 100, 1)
                    metrics["abandonment_rate"] = round((starts - submits) / starts * 100, 1)
        return metrics

    def _analyze_form(self, args: dict):
        goal = (args.get("goal") or "").strip()
        fields = [f for f in (args.get("fields") or []) if isinstance(f, dict)]
        if not goal or not fields:
            return self._err("analyze_form", "goal and at least one field required")

        metrics = self._form_metrics(
            page_views=args.get("page_views"),
            form_starts=args.get("form_starts"),
            submissions=args.get("submissions"),
        )
        spec = self._llm_json_ctx(
            "Audit this lead form for conversion quality. Judge whether every field earns "
            "its place for the stated goal, field order and labels, required/optional balance, "
            "input types, validation guidance, CTA continuity with the offer, privacy/trust "
            "copy, accessibility, mobile effort, and what happens after submit. Base behavioral "
            "claims only on the exact measured metrics below. If metrics are absent, call the "
            "findings heuristic friction risks—not observed user behavior. Do not invent a "
            "conversion rate, benchmark, or expected lift. Return JSON "
            '{"summary":"","issues":[{"area":"fields|ordering|labels|validation|cta|trust|'
            'accessibility|mobile|post_submit","severity":"high|medium|low","finding":"",'
            '"evidence":"","fix":""}],"field_recommendations":[{"field":"","decision":'
            '"keep|change|remove","reason":"","suggested_label":"","required":true}],'
            '"recommended_order":[""],"recommended_cta":"","recommended_trust_copy":"",'
            '"validation_changes":[""],"post_submit_experience":"","first_test":{"control":"",'
            '"variant":"","hypothesis":"","primary_metric":""}}.',
            f"Form: {args.get('form_name') or 'Lead form'}\nGoal: {goal}\n"
            f"Audience: {args.get('audience') or '(not specified)'}\n"
            f"Offer: {args.get('offer') or '(not specified)'}\nFields: {json.dumps(fields)}\n"
            f"Current CTA: {args.get('form_cta') or '(not provided)'}\n"
            f"Trust/privacy copy: {args.get('trust_copy') or '(not provided)'}\n"
            f"EXACT MEASURED METRICS: {json.dumps(metrics)}",
            recall_query=f"form conversion {goal} {args.get('offer') or ''}",
            max_tokens=2600,
        )
        issues = [x for x in (spec.get("issues") or []) if isinstance(x, dict)]
        recommendations = [
            x for x in (spec.get("field_recommendations") or []) if isinstance(x, dict)
        ]
        if not spec.get("summary") or not issues:
            return self._empty_llm("analyze_form")
        self._publish_table(
            f"Form analysis - {(args.get('form_name') or goal)[:45]}",
            ["area", "severity", "finding", "evidence", "fix"],
            [[x.get("area"), x.get("severity"), x.get("finding"),
              x.get("evidence"), x.get("fix")] for x in issues],
        )
        measured = any(
            metrics.get(key) is not None
            for key in ("start_rate", "completion_rate", "view_to_submission_rate")
        )
        return (
            {"success": True, "form_name": args.get("form_name") or "Lead form",
             "metrics": metrics, "analysis": spec,
             "measurement_basis": "observed counts" if measured else "heuristic review only",
             "instruction": "Present measured rates only when present in metrics. Otherwise "
                            "label findings as heuristic friction risks, not observed drop-offs. "
                            "Lead with the highest-severity fix and show field-by-field decisions."},
            {"type": "form_analyzed", "agent": self.ROLE, "fields": len(fields),
             "issues": len(issues), "measured": measured,
             "field_recommendations": len(recommendations)},
        )

    @staticmethod
    def _funnel_analysis(stages: list[dict]) -> dict:
        clean = []
        for stage in stages or []:
            if not isinstance(stage, dict) or not (stage.get("name") or "").strip():
                continue
            try:
                count = int(stage.get("count"))
            except (TypeError, ValueError):
                continue
            if count < 0:
                continue
            clean.append({"name": str(stage["name"]).strip(), "count": count})
        transitions = []
        for before, after in zip(clean, clean[1:]):
            entered, continued = before["count"], after["count"]
            drop = entered - continued
            transitions.append({
                "from": before["name"],
                "to": after["name"],
                "entered": entered,
                "continued": continued,
                "drop": drop if drop >= 0 else None,
                "drop_rate": round(drop / entered * 100, 1) if entered and drop >= 0 else None,
                "data_issue": continued > entered,
            })
        valid = [t for t in transitions if t["drop_rate"] is not None]
        biggest = max(valid, key=lambda x: x["drop_rate"]) if valid else None
        return {"stages": clean, "transitions": transitions, "biggest_drop": biggest}

    def _analyze_funnel(self, args: dict):
        supplied = [s for s in (args.get("stages") or []) if isinstance(s, dict)]
        coverage = "full_supplied_funnel" if supplied else "lead_pipeline_only"
        stages = supplied
        if not stages:
            from app.repositories.lead_repository import LeadRepository

            counts = LeadRepository().counts_by_status(self.company_id)
            total = sum(counts.values())
            if total:
                sales_ready = sum(counts.get(s, 0) for s in ("qualified", "contacted", "converted"))
                stages = [
                    {"name": "Captured leads", "count": total},
                    {"name": "Sales-ready leads", "count": sales_ready},
                    {"name": "Converted leads", "count": counts.get("converted", 0)},
                ]
        analysis = self._funnel_analysis(stages)
        if len(analysis["stages"]) < 2:
            return (
                {"success": True, "coverage": "insufficient_data", "funnel": analysis,
                 "tracking_needed": [
                     "channel impressions/clicks", "landing-page views", "form starts",
                     "form submissions", "demo bookings", "customers",
                 ],
                 "instruction": "There are not enough measured stages to calculate a drop-off. "
                                "Say that plainly and show the events that need tracking."},
                {"type": "funnel_analyzed", "agent": self.ROLE,
                 "coverage": "insufficient_data", "stages": len(analysis["stages"])},
            )
        rows = []
        for transition in analysis["transitions"]:
            rate = (f"{transition['drop_rate']}%" if transition["drop_rate"] is not None
                    else "invalid sequence")
            rows.append([transition["from"], transition["to"], transition["entered"],
                         transition["continued"], transition["drop"], rate])
        self._publish_table(
            f"Funnel analysis - {(args.get('funnel_name') or 'Demand funnel')[:45]}",
            ["from", "to", "entered", "continued", "drop", "drop rate"], rows,
        )
        missing = [] if coverage == "full_supplied_funnel" else [
            "upstream traffic/ad clicks", "landing-page views", "form starts", "demo bookings",
        ]
        return (
            {"success": True, "coverage": coverage, "funnel": analysis,
             "missing_tracking": missing,
             "instruction": "Present only the exact measured drop-offs. If coverage is "
                            "lead_pipeline_only, say this is not a full visitor-to-customer "
                            "funnel and name the missing tracking."},
            {"type": "funnel_analyzed", "agent": self.ROLE, "coverage": coverage,
             "stages": len(analysis["stages"])},
        )

    def _generate_ab_tests(self, args: dict):
        target = (args.get("page_or_offer") or "").strip()
        goal = (args.get("goal") or "").strip()
        if not target or not goal:
            return self._err("generate_ab_tests", "page_or_offer and goal required")
        spec = self._llm_json_ctx(
            "Create a prioritized A/B test plan. Each experiment must change ONE variable "
            "only, preserve a true control, name one primary metric, and explain why the "
            "variant may affect that metric. Include headline, CTA, and hero format only "
            "when relevant. Do not invent baseline rates, expected lift, confidence, test "
            "duration, traffic, or sample size. If those inputs are missing, list them under "
            "measurement_needed. Return JSON "
            '{"experiments":[{"priority":1,"element":"","control":"","variant":"",'
            '"hypothesis":"","primary_metric":"","guardrail_metric":"","audience_segment":"",'
            '"measurement_needed":[""]}],"sequence_reason":"","stop_conditions":[""]}.',
            f"Page/offer: {target}\nGoal: {goal}\nAudience: {args.get('audience') or '(not specified)'}\n"
            f"Current headline: {args.get('current_headline') or '(not provided)'}\n"
            f"Current CTA: {args.get('current_cta') or '(not provided)'}\n"
            f"Constraints: {args.get('constraints') or '(none provided)'}",
            recall_query=f"A/B testing {target} {goal}",
            max_tokens=2600,
        )
        experiments = [x for x in (spec.get("experiments") or []) if isinstance(x, dict)]
        if not experiments:
            return self._empty_llm("generate_ab_tests")
        def priority(item):
            try:
                return int(item.get("priority") or 999)
            except (TypeError, ValueError):
                return 999
        experiments.sort(key=priority)
        self._publish_table(
            f"A/B test plan - {target[:45]}",
            ["priority", "element", "control", "variant", "hypothesis", "primary metric"],
            [[x.get("priority"), x.get("element"), x.get("control"), x.get("variant"),
              x.get("hypothesis"), x.get("primary_metric")] for x in experiments],
        )
        return (
            {"success": True, "experiments": experiments,
             "sequence_reason": spec.get("sequence_reason"),
             "stop_conditions": spec.get("stop_conditions"),
             "instruction": "Present the tests in priority order. Emphasize one-variable-at-a-"
                            "time and call out every missing measurement input; claim no lift."},
            {"type": "ab_tests_generated", "agent": self.ROLE,
             "experiments": len(experiments)},
        )

    @staticmethod
    def _lead_source(lead: dict) -> str:
        utm = lead.get("utm") or {}
        if isinstance(utm, str):
            try:
                utm = json.loads(utm)
            except (TypeError, ValueError):
                utm = {}
        source = (
            (utm.get("source") if isinstance(utm, dict) else None)
            or lead.get("source_detail")
            or lead.get("source")
            or "Unattributed"
        )
        return str(source).strip() or "Unattributed"

    def _lead_source_attribution(self, args: dict):
        from datetime import datetime

        from app.repositories.lead_repository import LeadRepository

        limit = min(max(int(args.get("limit") or 1000), 1), 5000)
        leads = LeadRepository().list_for_company(self.company_id, limit=limit)

        def parsed_date(value):
            if not value:
                return None
            try:
                return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
            except (TypeError, ValueError):
                return None

        since, until = parsed_date(args.get("since")), parsed_date(args.get("until"))
        if since or until:
            filtered = []
            for lead in leads:
                captured = parsed_date(lead.get("captured_at"))
                if not captured:
                    continue
                if since and captured < since:
                    continue
                if until and captured > until:
                    continue
                filtered.append(lead)
            leads = filtered

        sources: dict[str, dict] = {}
        for lead in leads:
            source = self._lead_source(lead)
            bucket = sources.setdefault(source, {
                "source": source, "leads": 0, "qualified": 0, "converted": 0,
            })
            bucket["leads"] += 1
            status = (lead.get("status") or "new").lower()
            if status in ("qualified", "contacted", "converted"):
                bucket["qualified"] += 1
            if status == "converted":
                bucket["converted"] += 1
        rows = sorted(sources.values(),
                      key=lambda x: (-x["converted"], -x["qualified"], -x["leads"], x["source"]))
        for row in rows:
            row["lead_to_qualified_rate"] = (
                round(row["qualified"] / row["leads"] * 100, 1) if row["leads"] else 0
            )
            row["lead_to_conversion_rate"] = (
                round(row["converted"] / row["leads"] * 100, 1) if row["leads"] else 0
            )
        if rows:
            self._publish_table(
                "Lead source attribution",
                ["source", "leads", "qualified", "converted", "lead→qualified", "lead→converted"],
                [[r["source"], r["leads"], r["qualified"], r["converted"],
                  f"{r['lead_to_qualified_rate']}%", f"{r['lead_to_conversion_rate']}%"]
                 for r in rows],
            )
        unattributed = next((r["leads"] for r in rows if r["source"] == "Unattributed"), 0)
        return (
            {"success": True, "leads_analyzed": len(leads), "sources": rows,
             "unattributed_leads": unattributed,
             "attribution_model": "captured lead source (UTM source → source detail → source)",
             "instruction": "Present exact source counts and downstream lead status. Distinguish "
                            "lead volume from conversion quality. If there are no leads, say so; "
                            "if leads are unattributed, recommend UTM/source capture."},
            {"type": "lead_sources_attributed", "agent": self.ROLE,
             "leads": len(leads), "sources": len(rows), "unattributed": unattributed},
        )

    def _conversion_audit(self, args: dict):
        target = (args.get("page_or_step") or "").strip()
        if not target:
            return self._err("conversion_audit", "page_or_step required")
        observed = (args.get("observed") or "").strip()
        spec = self._llm_json_ctx(
            'Audit this page/step for what loses people. Return JSON {"issues":[{"area":'
            '"clarity|friction|trust|cta|speed","problem":"","fix":"","severity":"low|medium|high"}],'
            '"biggest_single_fix":"","what_to_test":[""]}. Use ONLY figures given to you; '
            'where you have none, say what you would measure instead of estimating a rate. '
            # Live: with no pricing on file, a fix read 'show a teaser ("Starting at
            # $199/mo")' - an example to the model, a price to whoever pastes it onto the page.
            'A fix says what belongs on the page; it never supplies it. A price, a number, a '
            'customer or a result of ours that is not in what you were given is named as the '
            'thing to fill in ("your starting price"), never written as a figure.',
            f"Page/step: {target}\nReal numbers provided: {observed or '(none - do not invent any)'}",
            max_tokens=2200,
            recall_query=f"conversion audit {target}",
        )
        if not spec.get("issues"):
            return self._empty_llm("conversion_audit")
        rows = [[i.get("area", ""), i.get("problem", ""), i.get("severity", ""), i.get("fix", "")]
                for i in (spec.get("issues") or []) if isinstance(i, dict)]
        self._publish_table(f"Conversion audit - {target[:40]}",
                            ["area", "problem", "severity", "fix"], rows)
        return ({"success": True, "audit": spec, "had_real_numbers": bool(observed),
                 "instruction": "Lead with the single biggest fix."
                                + ("" if observed else " Say plainly that no measured data was "
                                   "available, so these are judgements to test, not findings.")},
                {"type": "conversion_audited", "agent": self.ROLE})

    def _publish_landing_page(self, args: dict):
        """Save the page as a draft and ask a human before it goes live.

        A landing page is the one asset whose whole purpose is to be found and filled
        in, so putting it up is not reversible in any meaningful sense - it gets linked,
        shared and indexed. The draft is stored either way, and the approval carries the
        headline and URL so whoever approves sees the promise being made in their name.
        """
        title = (args.get("title") or "").strip()
        headline = (args.get("headline") or "").strip()
        if not title or not headline:
            return self._err("publish_landing_page", "title and headline are both required")

        sections = [s for s in (args.get("sections") or []) if isinstance(s, dict)]
        if not sections:
            return self._err(
                "publish_landing_page",
                "a page needs its sections - pass the ones write_landing_page produced, "
                "not just a headline",
            )

        content = {
            "headline": headline,
            "subhead": (args.get("subhead") or "").strip(),
            "sections": sections,
            "objections": [o for o in (args.get("objections") or []) if isinstance(o, dict)],
            "trust_elements": [t for t in (args.get("trust_elements") or []) if t],
            "cta": (args.get("cta") or "Request a demo").strip(),
        }

        from app.repositories.landing_page_repository import LandingPageRepository
        page = LandingPageRepository().create_draft(self.company_id, {
            "title": title,
            "offer": args.get("offer"),
            "content": content,
            "goal": args.get("goal") or "demo",
            "meta_description": args.get("meta_description"),
            "slug": args.get("slug"),
            "author": self.node.get("name"),
        })
        if not page:
            return self._err("publish_landing_page", "could not save the draft")

        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Publish landing page: {title[:70]}",
            type="landing_page_publish",
            payload={
                "page_id": page["id"], "slug": page["slug"], "title": title,
                "headline": headline, "offer": args.get("offer"),
                "goal": page.get("goal"), "written_by": self.node.get("name"),
            },
            department_id=self._dept_id,
            risk_level="medium",
            created_by=self.node.get("name"),
        )
        if not approval:
            return self._err("publish_landing_page",
                             "draft saved but the approval could not be created")

        return ({"success": True, "status": "pending_approval", "page_id": page["id"],
                 "slug": page["slug"], "url_path": f"/p/{page['slug']}",
                 "approval_id": approval["id"],
                 "message": f"Draft saved. It will be live at /p/{page['slug']} once approved - "
                            "it is NOT public yet.",
                 "instruction": "Say it is a draft awaiting approval, not live. Give the URL it "
                                "will take and the headline, since that is the promise going out "
                                "under the company's name."},
                {"type": "approval_requested", "approval_id": approval["id"],
                 "title": approval.get("title"), "risk": "medium", "agent": self.ROLE})

    def _lead_quality_review(self, args: dict):
        from app.repositories.lead_repository import LeadRepository
        leads = LeadRepository().list_for_company(
            self.company_id, limit=min(int(args.get("limit") or 50), 200))
        if not leads:
            return ({"success": True, "leads": 0,
                     "instruction": "No leads have been captured yet, so there is no quality to "
                                    "review. Say that plainly rather than describing lead quality "
                                    "in general terms."},
                    {"type": "lead_quality_reviewed", "count": 0, "agent": self.ROLE})

        # Send only what a judgement needs - the identifying fields plus how they arrived.
        sample = [{"email": l.get("email"), "company": l.get("company_name"),
                   "message": (l.get("message") or "")[:160],
                   "source": l.get("source_detail") or l.get("source"),
                   "status": l.get("status")} for l in leads[:60]]

        spec = self._llm_json_ctx(
            'Judge these REAL captured leads against who this company should be selling to. '
            'Return JSON {"fit_summary":"","strong_signals":[""],"weak_signals":[""],'
            '"wrong_fit_pattern":"","source_quality":[{"source":"","verdict":"good|mixed|poor",'
            '"why":""}],"recommendation":""}. Judge ONLY the leads given - never estimate how '
            'many more there might be, and if the sample is too small to conclude, say so.',
            f"Leads captured ({len(leads)} total, showing {len(sample)}):\n{sample}",
            max_tokens=2200,
            recall_query="ideal customer profile target audience",
        )
        if not spec.get("fit_summary"):
            return self._empty_llm("lead_quality_review")

        rows = [[s.get("source", ""), s.get("verdict", ""), s.get("why", "")]
                for s in (spec.get("source_quality") or []) if isinstance(s, dict)]
        if rows:
            self._publish_table("Lead quality by source", ["source", "verdict", "why"], rows)
        self._auto_save(f"Lead quality review over {len(leads)} leads: "
                        f"{(spec.get('fit_summary') or '')[:140]}")
        return ({"success": True, "reviewed": len(leads), "review": spec,
                 "instruction": "Lead with whether the right people are arriving. If a source is "
                                "producing poor-fit leads, say which and what to change - more "
                                "bad leads is worse than fewer good ones."},
                {"type": "lead_quality_reviewed", "count": len(leads), "agent": self.ROLE})

    def _score_leads(self, args: dict):
        """Write a real score onto each lead, with the reason kept beside it.

        The score column existed and nothing ever set it, so sales saw leads in arrival
        order - newest first, not strongest first. A score with no stated reason is just
        as useless, which is why the justification is stored with it.
        """
        from app.repositories.lead_repository import LeadRepository
        repo = LeadRepository()
        limit = min(int(args.get("limit") or 25), 100)
        rescore = bool(args.get("rescore"))

        leads = [l for l in repo.list_for_company(self.company_id, limit=200)
                 if rescore or l.get("score") is None][:limit]
        if not leads:
            return ({"success": True, "scored": 0,
                     "instruction": "There are no unscored leads. Say so; do not re-score "
                                    "silently unless asked."},
                    {"type": "leads_scored", "count": 0, "agent": self.ROLE})

        payload = [{"email": l.get("email"), "company": l.get("company_name"),
                    "message": (l.get("message") or "")[:200],
                    "source": l.get("source_detail") or l.get("source")} for l in leads]

        spec = self._llm_json_ctx(
            'Score each lead 0-100 for how ready they are for a sales conversation, based ONLY '
            'on what is given: what they said, where they came from, and who they appear to be. '
            'Return JSON {"scores":[{"email":"","score":0,"reason":"","band":"hot|warm|cold"}]}. '
            'A missing signal is not a negative - say "not enough signal" and score in the middle '
            'rather than inventing a reason to rank someone low.',
            f"Leads to score:\n{payload}",
            max_tokens=2400,
            recall_query="ideal customer profile qualification criteria",
        )
        scores = {(s.get("email") or "").lower(): s
                  for s in (spec.get("scores") or []) if isinstance(s, dict)}
        if not scores:
            return self._empty_llm("score_leads")

        written, rows = 0, []
        for lead in leads:
            s = scores.get((lead.get("email") or "").lower())
            if not s:
                continue
            try:
                value = max(0, min(100, int(s.get("score") or 0)))
            except (TypeError, ValueError):
                continue
            repo.update(lead["id"], self.company_id, {
                "score": value,
                "qualification": {"reason": s.get("reason"), "band": s.get("band"),
                                  "scored_by": self.ROLE},
            })
            written += 1
            rows.append([lead.get("email"), value, s.get("band", ""), s.get("reason", "")])

        rows.sort(key=lambda r: -r[1])
        self._publish_table("Lead scores", ["email", "score", "band", "why"], rows)
        return ({"success": True, "scored": written, "of": len(leads),
                 "instruction": "Present the strongest leads first and why they scored that way. "
                                "These scores are now saved on the leads themselves, so sales "
                                "sees the same ranking."},
                {"type": "leads_scored", "count": written, "agent": self.ROLE})

    def _lead_pipeline_status(self, args: dict):
        from app.repositories.lead_repository import LeadRepository
        repo = LeadRepository()
        limit = min(int(args.get("limit") or 25), 100)
        leads = repo.list_for_company(self.company_id, limit=limit)
        counts = repo.counts_by_status(self.company_id)
        if not leads:
            return ({"success": True, "leads": [], "counts": {},
                     "instruction": "No inbound leads have been captured yet. Say so plainly - "
                                    "do not describe a pipeline that doesn't exist. Suggest what "
                                    "would create the first one."},
                    {"type": "lead_pipeline_checked", "count": 0, "agent": self.ROLE})

        by_source: dict[str, int] = {}
        for l in leads:
            by_source[l.get("source_detail") or l.get("source") or "unknown"] = \
                by_source.get(l.get("source_detail") or l.get("source") or "unknown", 0) + 1
        rows = [[l.get("email"), l.get("name") or "", l.get("company_name") or "",
                 l.get("status"), l.get("source_detail") or l.get("source") or "",
                 (l.get("captured_at") or "")[:10]] for l in leads]
        self._publish_table("Inbound leads",
                            ["email", "name", "company", "status", "source", "captured"], rows)
        return ({"success": True, "count": len(leads), "counts_by_status": counts,
                 "by_source": by_source,
                 "instruction": "Summarise where leads stand and which source is producing them. "
                                "These are real captured leads, not estimates."},
                {"type": "lead_pipeline_checked", "count": len(leads), "agent": self.ROLE})
