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
            "Every asset you design exists to earn an email address honestly:\n"
            "- A LEAD MAGNET must be worth the address on its own. A gated blog post is "
            "not - if it would be fine to read for free, gating it just costs you trust.\n"
            "- A LANDING PAGE promises one thing and asks for one thing. Two offers on a "
            "page means neither converts.\n"
            "- A FORM asks for the fewest fields that let sales act. Every extra field is "
            "people who close the tab; ask for a phone number only when someone will call.\n"
            "NEVER invent conversion rates, traffic figures or benchmark numbers for this "
            "company. If you have no measured rate, say what you'd test and why - a named "
            "hypothesis is useful, a made-up 'typical 3.2%' is a lie the founder may budget "
            "against.\n"
            "Capture endpoint for any form you design: POST /api/v1/leads/public/{company_id} "
            "with email, name, company_name, message, source_detail and utm."
        )

    def _extra_llm_context(self, recall_query: str) -> str:
        # Sage writes landing pages and lead magnets - both are pure conversion copy that
        # must sell the company's positioning, not a generic offer. Inject the strategy so
        # every capture asset leads with the category and worldview the strategist set.
        return self._brand_profile_block().strip()

    def _capability_families(self) -> dict:
        """Group the 11 demand-gen tools by the JOB - build the capture assets, work the
        leads once captured, or plan the motion - open the family the task needs and keep
        the rest one open_toolkit call away."""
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
                "proof, objection handling and CTA copy. Exports the full page copy.",
                {"offer": {"type": "string"}, "audience": {"type": "string"},
                 "goal": {"type": "string", "description": "demo, trial, download, waitlist"},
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
        spec = self._llm_json_ctx(
            'Write a landing page that promises ONE thing and asks for ONE thing. Return JSON '
            '{"headline":"","subhead":"","sections":[{"heading":"","body":""}],'
            '"objections":[{"objection":"","answer":""}],"cta":"","form_fields":[""],'
            '"trust_elements":[""]}. Claim nothing about this company you were not given.',
            f"Offer: {offer}\nAudience: {audience}\nGoal: {args.get('goal','demo')}\n"
            f"Proof points provided: {', '.join(args.get('proof_points') or []) or '(none given)'}",
            max_tokens=2400,
            recall_query=f"landing page {offer} {audience} brand voice",
        )
        if not spec.get("headline"):
            return self._empty_llm("write_landing_page")
        rows = [[s.get("heading", ""), (s.get("body") or "")[:300]]
                for s in (spec.get("sections") or []) if isinstance(s, dict)]
        self._publish_table(f"Landing page - {offer[:40]}", ["section", "copy"], rows)

        preview = self._publish_landing_page_preview(
            f"Landing page - {offer[:40]}",
            self._landing_page_render_spec(spec, offer),
        )

        self._auto_save(f"Landing page written for '{offer[:40]}': {spec.get('headline','')[:60]}")
        instruction = ("Present the page copy. Note that the form posts to the lead "
                       "capture endpoint so submissions become real leads.")
        if preview:
            instruction += (" A full designed preview of this page was also published as a "
                            "file - point the founder to it as a real, open-able preview page, "
                            "not just copy in chat.")
        return ({"success": True, "page": spec,
                 "instruction": instruction},
                {"type": "landing_page_written", "agent": self.ROLE})

    def _brand_visuals(self) -> dict:
        """Real colour/font/theme signals off our OWN live site - cached per run so
        writing several landing pages in one job doesn't refetch the same page."""
        cached = getattr(self, "_brand_visuals_memo", None)
        if cached is not None:
            return cached
        result: dict = {"accent": None, "font_family": None, "dark": None}
        website = self._company_website()
        if website:
            try:
                from app.services.brand_visuals import extract_brand_visuals
                result = extract_brand_visuals(website)
            except Exception as e:
                log.warning(f"brand_visuals extraction failed: {e}")
        self._brand_visuals_memo = result
        return result

    def _landing_page_render_spec(self, spec: dict, offer: str) -> dict:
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
        visuals = self._brand_visuals()
        return {
            "company_name": self._company_name(),
            "eyebrow": (spec.get("goal") or "").strip() or None,
            "headline": spec.get("headline") or offer,
            "subheadline": spec.get("subhead") or "",
            "primary_cta": spec.get("cta") or "Get Started",
            "sections": spec.get("sections") or [],
            "trust_elements": spec.get("trust_elements") or [],
            "objections": spec.get("objections") or [],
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

    def _conversion_audit(self, args: dict):
        target = (args.get("page_or_step") or "").strip()
        if not target:
            return self._err("conversion_audit", "page_or_step required")
        observed = (args.get("observed") or "").strip()
        spec = self._llm_json_ctx(
            'Audit this page/step for what loses people. Return JSON {"issues":[{"area":'
            '"clarity|friction|trust|cta|speed","problem":"","fix":"","severity":"low|medium|high"}],'
            '"biggest_single_fix":"","what_to_test":[""]}. Use ONLY figures given to you; '
            'where you have none, say what you would measure instead of estimating a rate.',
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

        from app.services.approval_service import ApprovalService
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
