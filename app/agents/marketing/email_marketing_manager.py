"""Elliot - Email Marketing Manager.

Owns list strategy, segmentation, automation flows, send cadence, A/B tests,
and deliverability. Blake writes email copy; Elliot turns approved copy into
executable programs and routes live sends through human approval.
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class EmailMarketingManager(ContentBaseAgent):

    ROLE = "email_marketing_manager"

    def _specialty_brief(self) -> str:
        esp = self.provider_connected("mailchimp") or self.provider_connected("gmail")
        metrics_rule = (
            "REAL METRICS ONLY. You have NO email performance data unless it is in memory or "
            "from a connected ESP. So when asked 'how did our emails perform', 'give me the "
            "numbers', open/click/bounce rates - never invent them. A made-up '34% open "
            "rate' or a campaign called 'AI Workflow Launch - 41% open' that the founder "
            "then reports upward is a real lie with real consequences. Instead: say you "
            "don't have their live email data yet, tell them what to connect (an ESP) or "
            "paste, and hand back a metrics TEMPLATE with the right KPIs and empty values - "
            "or clearly-labelled industry BENCHMARK ranges ('typical B2B open rate 20-30%'), "
            "never fabricated actuals dressed as this company's results. If they DID paste "
            "real numbers, use exactly those."
            if not esp else
            "An ESP is connected - use its real metrics (from memory/tool results) for "
            "performance. Never fill gaps with invented numbers; a missing metric is stated "
            "as missing, not guessed."
        )
        return (
            "You are the Email Marketing Manager - operational email programs ONLY.\n"
            "DO NOT: write blog posts or long-form copy (Blake), run paid ads (Kai/Logan), "
            "or own cross-channel campaigns (Parker).\n"
            "DO: audience segments, automation flows, send cadence, A/B test plans, "
            "deliverability audits, list hygiene, performance snapshots, and scheduling "
            "sends (via approval).\n"
            "A SEQUENCE IS DELIVERED WRITTEN. When asked to set up a sequence or a send, the "
            "founder gets every email ready to go - subject, preview text, body, CTA - not a "
            "list of subject lines with the copy left for later. Reuse copy Blake already "
            "wrote (it is in memory/context when it exists); otherwise write it with "
            "write_email_sequence. Each scheduled send carries its own body, and the send time "
            "is the one the founder asked for, read off the dated calendar.\n"
            "SCHEDULED MEANS QUEUED. Setting up a sequence means every email in it is queued - "
            "one schedule_email_send call with all of them in `emails`, each at its own date - "
            "not the first one alone. An email you "
            "did not queue is 'planned for <date>', never 'scheduled', in every table and "
            "summary, so the founder knows exactly what is waiting on their approval.\n"
            f"\n{metrics_rule}"
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        if self.provider_connected("mailchimp"):
            parts.append("Mailchimp connected")
        elif self.provider_connected("gmail"):
            parts.append("Gmail connected (no ESP yet)")
        else:
            parts.append("no email ESP connected - plans only until Mailchimp/Gmail linked")
        try:
            rows = self._cached_mem("email_hint", lambda: self._memory.search(
                self.company_id, "email sequence segment automation", limit=1))
            if rows:
                parts.append("prior email program work on file")
        except Exception:
            pass
        return ", ".join(parts)

    def _extra_llm_context(self, recall_query: str) -> str:
        # Email body and subject lines are customer-facing, so they lead with the company
        # strategy (category + worldview), then the voice and any existing copy to reuse.
        parts: list[str] = []
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())
        try:
            from app.services.content.ended import is_refusal, passed_dates
            rows = self._memory.search(
                self.company_id, "email sequence subject line nurture welcome", limit=2)
            lines = [c for c in ((r.get("content") or "").strip()[:MEM_SNIPPET_CHARS] for r in (rows or []))
                     if c and not is_refusal(c) and not passed_dates(c)]
            if lines:
                parts.append("EARLIER EMAIL COPY (reuse what still holds - do not rewrite; it is not a "
                             "source of facts: an offer, price, date or delivery promise in it is used "
                             "only when the company's facts state it today):\n"
                             + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass
        voice = self._brand_voice_snippet()
        if voice:
            parts.append(voice)
        return "\n\n".join(parts)

    def _capability_families(self) -> dict:
        """Group the 8 email tools by the JOB - design the program, keep the list and
        inbox healthy, or run and measure sends - open the family the task needs and keep
        the rest one open_toolkit call away."""
        return {
            "PROGRAM": (
                "designing the sending program - audience segments, an automation flow, "
                "the send cadence, and an A/B test",
                ("segment_audience", "design_automation_flow", "email_cadence_plan",
                 "write_email_sequence", "ab_test_plan"),
            ),
            "HYGIENE": (
                "keeping the list and the inbox healthy - a deliverability audit "
                "(SPF/DKIM/DMARC, warmup) and a list-hygiene plan",
                ("deliverability_audit", "list_hygiene_plan"),
            ),
            "OPERATE": (
                "running and measuring sends - the program performance snapshot and "
                "scheduling a send (through approval)",
                ("email_performance_snapshot", "schedule_email_send"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "segment_audience",
                "Define email audience segments: rules, size estimates, use cases, and suppression logic. "
                "Exports segment matrix CSV/xlsx.",
                {
                    "goal": {"type": "string", "description": "e.g. re-engagement, upsell, onboarding"},
                    "data_available": {"type": "string",
                                       "description": "CRM fields, behaviour, purchase history available"},
                    "segments_count": {"type": "string", "description": "e.g. 3, 5"},
                },
                ["goal"],
            ),
            tool(
                "design_automation_flow",
                "Design an email automation flow: triggers, delays, branch logic, and which email "
                "slot maps to which purpose. Does NOT write body copy - reference Blake's drafts. "
                "Exports flow steps CSV/xlsx.",
                {
                    "flow_name": {"type": "string", "description": "e.g. welcome series, cart abandon"},
                    "trigger": {"type": "string"},
                    "steps_count": {"type": "string", "description": "e.g. 4, 6"},
                    "goal": {"type": "string"},
                },
                ["flow_name", "trigger"],
            ),
            tool(
                "email_cadence_plan",
                "Plan send cadence: which segments get which sends, frequency caps, quiet hours, "
                "and calendar. Exports cadence calendar CSV/xlsx.",
                {
                    "program": {"type": "string", "description": "e.g. newsletter, nurture, product updates"},
                    "weeks": {"type": "string", "description": "e.g. 4, 8"},
                    "frequency": {"type": "string", "description": "e.g. 2x/week, weekly"},
                },
                ["program"],
            ),
            tool(
                "ab_test_plan",
                "Design an email A/B test matrix: hypothesis, variants (subject, preview, CTA, send time), "
                "sample size guidance, success metric, and decision rule. Exports test plan CSV/xlsx.",
                {
                    "campaign": {"type": "string"},
                    "variables": {"type": "array", "items": {"type": "string"},
                                  "description": "e.g. subject_line, send_time, cta"},
                    "primary_metric": {"type": "string", "description": "e.g. open_rate, click_rate"},
                },
                ["campaign"],
            ),
            tool(
                "deliverability_audit",
                "Audit email deliverability readiness: SPF/DKIM/DMARC, bounce handling, complaint rate "
                "targets, warmup plan, and inbox placement checklist. Exports audit CSV/xlsx.",
                {
                    "domain": {"type": "string"},
                    "monthly_volume": {"type": "string"},
                    "esp": {"type": "string", "description": "e.g. Mailchimp, SendGrid"},
                },
                ["domain"],
            ),
            tool(
                "list_hygiene_plan",
                "Plan list hygiene: inactive thresholds, re-engagement vs sunset, bounce/complaint "
                "cleanup, and GDPR/consent checks. Exports hygiene actions CSV/xlsx.",
                {
                    "list_size": {"type": "string"},
                    "issues": {"type": "array", "items": {"type": "string"},
                               "description": "e.g. high bounces, low engagement"},
                },
                ["list_size"],
            ),
            tool(
                "email_performance_snapshot",
                "Summarise email program health: benchmark KPIs, funnel (sent→delivered→open→click), "
                "top/worst performers, and next actions. Uses connected ESP if available; "
                "otherwise produces a tracking template. Exports snapshot CSV/xlsx.",
                {
                    "period": {"type": "string", "description": "e.g. last 30 days, Q1"},
                    "programs": {"type": "array", "items": {"type": "string"}},
                },
                ["period"],
            ),
            tool(
                "schedule_email_send",
                "Request approval to schedule or blast an email send. ALWAYS requires human approval "
                "before any live send. For a sequence, pass every email in `emails` in this one "
                "call - each is queued for approval at its own send_at.",
                {
                    "emails": {"type": "array",
                               "description": "A sequence: one entry per email, each with "
                                              "subject_line, preview_text, body, cta_text, send_at",
                               "items": {"type": "object",
                                         "properties": {
                                             "subject_line": {"type": "string"},
                                             "preview_text": {"type": "string"},
                                             "body": {"type": "string"},
                                             "cta_text": {"type": "string"},
                                             "send_at": {"type": "string"}}}},
                    "campaign_name": {"type": "string"},
                    "segment": {"type": "string"},
                    "subject_line": {"type": "string"},
                    "preview_text": {"type": "string"},
                    "body": {"type": "string",
                             "description": "The full email copy that will go out - what the founder approves."},
                    "cta_text": {"type": "string"},
                    "send_at": {"type": "string",
                                "description": "ISO datetime with offset, taken from the dated calendar"},
                    "esp": {"type": "string", "description": "mailchimp or gmail"},
                },
                ["campaign_name", "segment"],
            ),
            tool(
                "write_email_sequence",
                "Write the emails of a sequence in full: subject, preview text, body and CTA for "
                "each, in the brand voice. Exports emails CSV/xlsx.",
                {
                    "purpose": {"type": "string", "description": "e.g. welcome series, lead nurture, re-engagement"},
                    "emails_count": {"type": "string", "description": "Number of emails (e.g. 3, 5)"},
                    "audience": {"type": "string"},
                    "product": {"type": "string"},
                    "tone": {"type": "string"},
                },
                ["purpose"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "segment_audience": self._segment_audience,
            "design_automation_flow": self._design_automation_flow,
            "email_cadence_plan": self._email_cadence_plan,
            "ab_test_plan": self._ab_test_plan,
            "deliverability_audit": self._deliverability_audit,
            "list_hygiene_plan": self._list_hygiene_plan,
            "email_performance_snapshot": self._email_performance_snapshot,
            "schedule_email_send": self._schedule_email_send,
            "write_email_sequence": self._write_email_sequence,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _write_email_sequence(self, args: dict):
        """Blake's writer, run as Elliot: the same brand-voice draft, humanised bodies and
        ended-offer check. Elliot used to hand back subject lines with "load the copy
        from Blake" as a next step, so the founder approved sends that had no email in them."""
        from app.agents.marketing.writer_formats import WriterFormatsMixin
        return WriterFormatsMixin._write_email_sequence(self, args)

    def _segment_audience(self, args: dict):
        goal = (args.get("goal") or "").strip()
        if not goal:
            return self._err("segment_audience", "goal required")
        count = args.get("segments_count") or "4"
        data_avail = args.get("data_available") or ""

        data = self._llm_json_ctx(
            f"Define {count} email audience segments for goal: {goal}"
            f"{self._opt('data_available', data_avail)}.\n"
            "Return JSON: {\"segments\": [{\"name\": str, \"rules\": str, "
            "\"estimated_pct\": str, \"use_case\": str, \"suppress_if\": str}]}",
            recall_query=f"email segments {goal}",
            max_tokens=2400,
        )
        segments = data.get("segments") or []
        if not segments:
            return self._empty_llm("segment_audience")

        rows = [[s.get("name"), s.get("rules"), s.get("estimated_pct"),
                 s.get("use_case"), s.get("suppress_if")] for s in segments]
        self._publish_table(f"Email segments - {goal}",
                            ["name", "rules", "estimated_pct", "use_case", "suppress_if"], rows)
        self._auto_save(f"Email segments for '{goal}': {len(segments)} segments defined")
        return (
            {"success": True, "goal": goal, "segment_count": len(segments),
             "segments": [s.get("name") for s in self._sample(segments)],
             "instruction": self._file_instruction("segment matrix")},
            {"type": "segment_audience", "goal": goal, "agent": self.ROLE},
        )

    def _design_automation_flow(self, args: dict):
        flow = (args.get("flow_name") or "").strip()
        trigger = (args.get("trigger") or "").strip()
        if not flow or not trigger:
            return self._err("design_automation_flow", "flow_name and trigger required")
        steps = args.get("steps_count") or "5"
        goal = args.get("goal") or ""

        data = self._llm_json_ctx(
            f"Design automation flow '{flow}', trigger: {trigger}, ~{steps} steps"
            f"{self._opt('goal', goal)}.\n"
            "Reference existing email copy from context - do NOT draft full email bodies.\n"
            "Return JSON: {\"steps\": [{\"step\": int, \"action\": str, \"delay\": str, "
            "\"condition\": str, \"email_slot\": str, \"notes\": str}]}",
            recall_query=f"email automation {flow}",
            max_tokens=2800,
        )
        steps_list = data.get("steps") or []
        if not steps_list:
            return self._empty_llm("design_automation_flow")

        rows = [[s.get("step"), s.get("action"), s.get("delay"),
                 s.get("condition"), s.get("email_slot"), s.get("notes")] for s in steps_list]
        self._publish_table(f"Automation flow - {flow}",
                            ["step", "action", "delay", "condition", "email_slot", "notes"], rows)
        self._auto_save(f"Automation flow '{flow}': {len(steps_list)} steps, trigger={trigger}")
        return (
            {"success": True, "flow_name": flow, "steps": len(steps_list),
             "instruction": self._file_instruction("automation flow")},
            {"type": "design_automation_flow", "flow": flow, "agent": self.ROLE},
        )

    def _email_cadence_plan(self, args: dict):
        program = (args.get("program") or "").strip()
        if not program:
            return self._err("email_cadence_plan", "program required")
        weeks = args.get("weeks") or "4"
        freq = args.get("frequency") or "weekly"

        # The plan was written without the founder's words, so "first email next Tuesday at
        # 10" never reached it and the start date was made up.
        ask = (getattr(self, "_task", None) or "").strip()[:800]
        data = self._llm_json_ctx(
            f"Plan email cadence for '{program}' over {weeks} weeks, frequency: {freq}.\n"
            + (f"THE FOUNDER'S ASK (its dates and times are the plan's fixed points):\n{ask}\n" if ask else "")
            + "Every send_date is written as it appears in the dated calendar above (weekday "
            "and date together), with the send time. Space the emails the way the program "
            "needs - a welcome series opens on signup and then spreads out - not one a day "
            "by default.\n"
            "Return JSON: {\"calendar\": [{\"week\": int, \"send_date\": str, \"segment\": str, "
            "\"email_type\": str, \"subject_theme\": str, \"notes\": str}]}",
            recall_query=f"email cadence {program}",
            max_tokens=2600,
        )
        calendar = data.get("calendar") or []
        if not calendar:
            return self._empty_llm("email_cadence_plan")

        rows = [[c.get("week"), c.get("send_date"), c.get("segment"),
                 c.get("email_type"), c.get("subject_theme"), c.get("notes")] for c in calendar]
        self._publish_table(f"Email cadence - {program}",
                            ["week", "send_date", "segment", "email_type", "subject_theme", "notes"], rows)
        self._auto_save(f"Email cadence for '{program}': {len(calendar)} sends over {weeks} weeks")
        return (
            {"success": True, "program": program, "sends_planned": len(calendar),
             "instruction": self._file_instruction("cadence calendar")},
            {"type": "email_cadence_plan", "program": program, "agent": self.ROLE},
        )

    def _ab_test_plan(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("ab_test_plan", "campaign required")
        variables = args.get("variables") or ["subject_line"]
        metric = args.get("primary_metric") or "open_rate"

        data = self._llm_json_ctx(
            f"Design A/B test plan for email campaign '{campaign}'. "
            f"Variables: {', '.join(str(v) for v in variables)}. Primary metric: {metric}.\n"
            "Return JSON: {\"hypothesis\": str, \"variants\": [{\"variant\": str, \"change\": str, "
            "\"rationale\": str}], \"sample_guidance\": str, \"success_metric\": str, "
            "\"decision_rule\": str, \"duration\": str}",
            recall_query=f"email ab test {campaign}",
            max_tokens=2200,
        )
        variants = data.get("variants") or []
        if not variants:
            return self._empty_llm("ab_test_plan")

        rows = [[v.get("variant"), v.get("change"), v.get("rationale")] for v in variants]
        rows.append(["HYPOTHESIS", data.get("hypothesis"), ""])
        rows.append(["DECISION RULE", data.get("decision_rule"), data.get("duration")])
        self._publish_table(f"A/B test plan - {campaign}",
                            ["variant", "change", "rationale"], rows)
        self._auto_save(f"A/B test plan for '{campaign}': {len(variants)} variants, metric={metric}")
        return (
            {"success": True, "campaign": campaign, "variants": len(variants),
             "hypothesis": data.get("hypothesis"),
             "instruction": self._file_instruction("A/B test plan")},
            {"type": "ab_test_plan", "campaign": campaign, "agent": self.ROLE},
        )

    def _deliverability_audit(self, args: dict):
        domain = (args.get("domain") or "").strip()
        if not domain:
            return self._err("deliverability_audit", "domain required")
        volume = args.get("monthly_volume") or "unknown"
        esp = args.get("esp") or ("Mailchimp" if self.provider_connected("mailchimp") else "unknown")

        evidence = self._search_web(f"email deliverability checklist SPF DKIM DMARC {esp}")
        data = self._llm_json_ctx(
            f"Deliverability audit for domain '{domain}', ~{volume} emails/month, ESP: {esp}.\n"
            "Return JSON: {\"checks\": [{\"area\": str, \"status\": str (pass/warn/fail/unknown), "
            "\"finding\": str, \"action\": str, \"priority\": str}]}",
            evidence=evidence,
            recall_query=f"email deliverability {domain}",
            max_tokens=2600,
        )
        checks = data.get("checks") or []
        if not checks:
            return self._empty_llm("deliverability_audit")

        rows = [[c.get("area"), c.get("status"), c.get("finding"),
                 c.get("action"), c.get("priority")] for c in checks]
        self._publish_table(f"Deliverability audit - {domain}",
                            ["area", "status", "finding", "action", "priority"], rows)
        self._auto_save(f"Deliverability audit for {domain}: {len(checks)} checks")
        return (
            {"success": True, "domain": domain, "checks": len(checks),
             "high_priority": self._sample(
                 [c.get("area") for c in checks if (c.get("priority") or "").lower() == "high"]),
             "instruction": self._file_instruction("deliverability audit")},
            {"type": "deliverability_audit", "domain": domain, "agent": self.ROLE},
        )

    def _list_hygiene_plan(self, args: dict):
        list_size = (args.get("list_size") or "").strip()
        if not list_size:
            return self._err("list_hygiene_plan", "list_size required")
        issues = args.get("issues") or []

        data = self._llm_json_ctx(
            f"List hygiene plan for list size ~{list_size}"
            f"{self._opt_list('known issues', issues)}.\n"
            "Return JSON: {\"actions\": [{\"action\": str, \"criteria\": str, "
            "\"expected_impact\": str, \"timeline\": str, \"risk\": str}]}",
            recall_query="email list hygiene sunset re-engagement",
            max_tokens=2200,
        )
        actions = data.get("actions") or []
        if not actions:
            return self._empty_llm("list_hygiene_plan")

        rows = [[a.get("action"), a.get("criteria"), a.get("expected_impact"),
                 a.get("timeline"), a.get("risk")] for a in actions]
        self._publish_table("List hygiene plan",
                            ["action", "criteria", "expected_impact", "timeline", "risk"], rows)
        self._auto_save(f"List hygiene plan for ~{list_size} subscribers: {len(actions)} actions")
        return (
            {"success": True, "actions": len(actions),
             "instruction": self._file_instruction("hygiene action plan")},
            {"type": "list_hygiene_plan", "agent": self.ROLE},
        )

    def _email_performance_snapshot(self, args: dict):
        period = (args.get("period") or "last 30 days").strip()
        programs = args.get("programs") or []
        # Gmail SENDS email; it does not measure campaigns. Counting it here made a
        # workspace with no metrics source at all read as "connected ESP", which switched
        # this on to the branch that fills in numbers.
        esp_connected = self.provider_connected("mailchimp")
        esp_note = (
            "Connected ESP - use ONLY figures present in the context above. "
            "If a metric is not there, leave its value EMPTY."
            if esp_connected else
            "NO metrics source is connected, so you have no open rates, click rates or "
            "sends to report. Return the KPI rows a founder should track with an EMPTY "
            "value for every one, and the industry benchmark beside it. Do not estimate, "
            "do not illustrate, do not put a plausible number in - an invented open rate "
            "is indistinguishable from a measured one once it is in a table."
        )

        data = self._llm_json_ctx(
            f"Email performance snapshot for {period}"
            f"{self._opt_list('programs', programs)}. {esp_note}\n"
            "Return JSON: {\"kpis\": [{\"metric\": str, \"value\": str, \"benchmark\": str, "
            "\"trend\": str}], \"top_performers\": [{\"name\": str, \"metric\": str, \"value\": str}], "
            "\"underperformers\": [{\"name\": str, \"issue\": str, \"fix\": str}], "
            "\"next_actions\": [str]}",
            recall_query=f"email performance {period}",
            max_tokens=2400,
        )
        kpis = data.get("kpis") or []
        if not kpis:
            return self._empty_llm("email_performance_snapshot")

        # The prompt asks for empty values when nothing measured them; this makes it true
        # whatever the model returned. A rule the output can quietly ignore is not a rule -
        # and this is the exact table a founder would forward to an investor.
        def value_of(k: dict) -> str:
            return str(k.get("value") or "") if esp_connected else ""

        rows = [[k.get("metric"), value_of(k), k.get("benchmark"), k.get("trend")]
                for k in kpis]
        for p in self._sample(data.get("top_performers") or []):
            rows.append(["TOP", p.get("name"), p.get("metric"), p.get("value")])
        # Named for what it IS. "Email performance" over a column of blanks reads as a
        # broken report; "what to track" reads as the honest thing it actually is.
        title = (f"Email performance - {period}" if esp_connected
                 else f"Email metrics to track - {period} (nothing connected to measure them)")
        self._publish_table(title, ["metric", "value", "benchmark", "trend"], rows)
        self._auto_save(f"Email performance snapshot ({period}): {len(kpis)} KPIs tracked")
        return (
            {"success": True, "period": period, "esp_connected": esp_connected,
             "next_actions": self._sample(data.get("next_actions") or []),
             "instruction": (self._file_instruction("performance snapshot") if esp_connected
                             else "SAY PLAINLY that no email platform is connected, so "
                                  "these are the metrics to track and not results. Do not "
                                  "present any of it as performance. Offer to connect "
                                  "Mailchimp.")},
            {"type": "email_performance_snapshot", "period": period, "agent": self.ROLE},
        )

    def _company_tz(self):
        from zoneinfo import ZoneInfo
        try:
            from app.repositories.company_repository import CompanyRepository
            return ZoneInfo((CompanyRepository().get_by_id(self.company_id) or {})
                            .get("timezone") or "UTC")
        except Exception:
            return ZoneInfo("UTC")

    def _send_time(self, send_at: str):
        """The send time as an aware datetime, or None when it is not an ISO timestamp.
        A time with no offset is the company's local time."""
        from datetime import datetime
        try:
            when = datetime.fromisoformat(send_at.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return None
        return when if when.tzinfo else when.replace(tzinfo=self._company_tz())

    def _send_label(self, when) -> str:
        local = when.astimezone(self._company_tz())
        return local.strftime("%A %d %B %Y, %I:%M %p ") + (local.tzname() or "")

    def _schedule_email_send(self, args: dict):
        """One send, or every email of a sequence in one call.

        Asked to set up a three-email welcome series, Elliot queued email 1 and the reply
        then called emails 2 and 3 "scheduled (pending approval)" - there were no
        approvals for them. A brief telling the model to call this once per email did not
        change its plan, so the sequence goes in as one call and each email gets its own
        approval. Every email is checked before any is queued, so a bad date on email 3
        does not leave 1 and 2 waiting alone.
        """
        emails = args.get("emails")
        if not (isinstance(emails, list) and emails):
            return self._queue_one_send(args)
        shared = {k: args.get(k) for k in ("segment", "esp") if args.get(k)}
        base = (args.get("campaign_name") or "Email sequence").strip()
        sends = []
        for i, e in enumerate(emails, 1):
            if not isinstance(e, dict):
                continue
            sends.append({**shared, **e,
                          "campaign_name": e.get("campaign_name") or f"{base} - Email {i}"})
        from datetime import datetime, timezone
        for s in sends:
            if not (s.get("body") or "").strip() or not (s.get("subject_line") or "").strip():
                return self._err("schedule_email_send",
                                 f"'{s['campaign_name']}' has no subject or body - nothing was queued.")
            when = self._send_time((s.get("send_at") or "").strip())
            if when is not None and when < datetime.now(timezone.utc):
                return self._err("schedule_email_send",
                                 f"'{s['campaign_name']}' send_at {s.get('send_at')} is in the past - "
                                 "nothing was queued. Read the dates off the dated calendar.")
        queued, failed = [], []
        for s in sends:
            out, _ = self._queue_one_send(s)
            (queued if out.get("success") else failed).append(
                {"campaign": s["campaign_name"], "send_at": out.get("send_at"),
                 "approval_id": out.get("approval_id"), "error": out.get("error")})
        return (
            {"success": bool(queued), "status": "pending_approval", "queued": queued,
             "failed": failed,
             "instruction": ("Each queued email is pending the founder's approval - none was "
                             "sent. Quote each send time exactly as given. Name any that failed.")},
            {"type": "schedule_email_send", "campaign": base, "count": len(queued),
             "agent": self.ROLE},
        )

    def _queue_one_send(self, args: dict):
        """Schedule a CAMPAIGN send. Not a way to email one person.

        Reported from the running product: asked to email one business partner about a
        meeting, this ran with segment="partner_meeting" - a list that does not exist and
        that nobody named. The user was then told their message had been "dispatched to
        the partner_meeting segment". `segment` was a required argument, so inventing one
        was the only way to make the call succeed, and a required argument the model can
        satisfy by making something up is not a guard - it is a prompt to fabricate.

        A one-to-one email is correspondence, and Alex sends it directly through Gmail
        with the founder confirming the recipient. Refusing here is what sends it back
        there instead of quietly turning a personal email into a marketing blast.
        """
        name = (args.get("campaign_name") or "").strip()
        segment = (args.get("segment") or "").strip()
        subject = (args.get("subject_line") or "").strip()
        if not name or not subject:
            return self._err("schedule_email_send", "campaign_name and subject_line required")
        if not segment:
            return self._err(
                "schedule_email_send",
                "No segment was given, and a segment is a real list of people - it "
                "cannot be invented to make this call work. If this is one email to one "
                "named person, it is not a campaign at all: hand it back and let it go "
                "out as ordinary correspondence.")
        if "@" in segment:
            return self._err(
                "schedule_email_send",
                f"'{segment}' is an email address, not an audience segment. One recipient "
                "is correspondence, not a campaign - hand it back to be sent directly.")
        body = (args.get("body") or "").strip()
        if not body:
            return self._err(
                "schedule_email_send",
                "No email body. The founder approves the email that will go out, so the "
                "approval has to carry it - write it (write_email_sequence) or reuse Blake's "
                "copy, then schedule.")
        send_at = (args.get("send_at") or "").strip() or "TBD"
        when = self._send_time(send_at)
        if when is not None:
            from datetime import datetime, timezone
            if when < datetime.now(timezone.utc):
                return self._err(
                    "schedule_email_send",
                    f"send_at {send_at} is in the past. Read the date off the dated calendar.")
            # The card shows the weekday the date really falls on, so a wrong date is
            # visible to the person approving it rather than hidden inside an ISO string.
            send_at_label = self._send_label(when)
        else:
            send_at_label = send_at
        esp = (args.get("esp") or "mailchimp").strip().lower()

        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Schedule email: {name} → {segment}",
            type="email_campaign",
            payload={
                "campaign_name": name,
                "segment": segment,
                "subject_line": subject,
                "preview_text": (args.get("preview_text") or "").strip(),
                "body": body,
                "cta_text": (args.get("cta_text") or "").strip(),
                "send_at": send_at,
                "send_at_label": send_at_label,
                "esp": esp,
                "requested_by": self.node.get("name"),
            },
            department_id=self._dept_id,
            risk_level="high",
            created_by=self.node.get("name"),
        )
        if not approval:
            return self._err("schedule_email_send", "could not create approval")
        self._auto_save(f"Email send '{name}' queued for approval: segment={segment}, esp={esp}")
        return (
            {"success": True, "status": "pending_approval", "approval_id": approval["id"],
             "send_at": send_at_label,
             "instruction": "Tell the user the send is pending human approval - do NOT say it was "
                            "sent. Quote the send time exactly as send_at here."},
            {"type": "schedule_email_send", "campaign": name, "agent": self.ROLE},
        )
