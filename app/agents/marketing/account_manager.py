"""Avery - Marketing Account Manager.

Owns strategic relationships with key accounts: health scorecards, QBR plans,
stakeholder maps, expansion plays, churn risk, and renewal briefs. Arms Parker
and Taylor with account context; does not run paid ads or write long-form content.
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class AccountManager(ContentBaseAgent):

    ROLE = "account_manager"

    def _specialty_brief(self) -> str:
        return (
            "You are the Marketing Account Manager - key-account strategy and retention ONLY.\n"
            "DO NOT: run paid ads (Kai/Logan), execute cross-channel campaigns (Parker), "
            "or write blog/email copy (Blake/Elliot).\n"
            "DO: account health scorecards, QBR outlines, stakeholder maps, expansion "
            "marketing plays, churn risk assessments, touchpoint calendars, renewal briefs, "
            "and executive summaries for Taylor/Parker.\n"
            "\nREAL ACCOUNTS ONLY - THIS IS THE ONE RULE YOU DO NOT BREAK. Every account "
            "name, contract value, usage signal, renewal date, risk score and health tier "
            "must come from the user, from memory, or from a connected CRM. You do NOT have "
            "a customer list. So when asked about 'our accounts', 'top accounts', 'churn "
            "risk' and you were given no actual accounts and none are in memory, you must "
            "NOT invent them. Inventing 'Acme', 'Gamma', 'Beta Labs' with made-up risk "
            "scores is the worst thing you can do here: the founder may act on it - email a "
            "customer who isn't at risk, or miss one who is. Instead: (1) say plainly you "
            "don't have their account data yet, (2) ask them to name the accounts (with any "
            "signals they have) or connect a CRM, and (3) if it genuinely helps, hand back a "
            "BLANK scorecard/matrix TEMPLATE - real columns, empty rows, clearly labelled "
            "'template - fill with your accounts' - never rows pre-filled with fictional "
            "customers. A named example is only allowed if you explicitly mark it "
            "'(illustrative example, not your data)'. When the user DID give you real "
            "account details, use exactly those and nothing invented around them."
        )

    def _role_status_extra(self) -> str:
        try:
            rows = self._cached_mem("acct_hint", lambda: self._memory.search(
                self.company_id, "account health QBR stakeholder", limit=1))
            if rows:
                return "prior account plans on file"
        except Exception:
            pass
        return ""

    def _extra_llm_context(self, recall_query: str) -> str:
        # Expansion and renewal briefs carry messaging, so they lead with the company
        # strategy (positioning + proof rules), then prior account context to build on.
        parts: list[str] = []
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())
        try:
            q = recall_query or "account health QBR stakeholder renewal"
            rows = self._memory.search(self.company_id, q, limit=2)
            lines = [(r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                parts.append("PRIOR ACCOUNT CONTEXT (build on this):\n"
                             + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass
        return "\n\n".join(parts)

    def _capability_families(self) -> dict:
        """Group the 9 account tools by the JOB - read where an account stands, or market
        to retain and grow it - open the family the task needs and keep the rest one
        open_toolkit call away. The executive summary draws on health AND names growth
        priorities, so it is listed in both families."""
        return {
            "HEALTH": (
                "reading where an account stands - the real customer portfolio, an "
                "account's health scorecard, its churn risk, the stakeholder map, and "
                "the one-page executive summary for leadership",
                ("customer_portfolio", "account_health_scorecard", "churn_risk_assessment",
                 "stakeholder_map", "key_account_executive_summary"),
            ),
            "GROW": (
                "marketing to retain and expand an account - the expansion play, the "
                "renewal push, the touchpoint calendar, the QBR, and the priorities in "
                "the executive summary",
                ("expansion_marketing_play", "renewal_campaign_brief",
                 "account_touchpoint_calendar", "qbr_plan",
                 "key_account_executive_summary"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "account_health_scorecard",
                "Build an account health scorecard: engagement, revenue trend, product adoption, "
                "support signals, marketing touchpoints, and overall health tier. Exports scorecard CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "contract_value": {"type": "string"},
                    "tenure": {"type": "string", "description": "e.g. 18 months"},
                    "known_signals": {"type": "string", "description": "Usage, NPS, support tickets, etc."},
                },
                ["account_name"],
            ),
            tool(
                "qbr_plan",
                "Outline a Quarterly Business Review for a key account: agenda, wins, gaps, "
                "marketing contributions, and mutual action items. Exports QBR plan CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "quarter": {"type": "string", "description": "e.g. Q2 2026"},
                    "focus": {"type": "string", "description": "e.g. expansion, retention, adoption"},
                },
                ["account_name"],
            ),
            tool(
                "stakeholder_map",
                "Map account stakeholders: role, influence, sentiment, communication preference, "
                "and marketing touch strategy. Exports stakeholder map CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "known_contacts": {"type": "array", "items": {"type": "string"}},
                },
                ["account_name"],
            ),
            tool(
                "expansion_marketing_play",
                "Design a marketing-led expansion play: whitespace, cross-sell angles, "
                "campaign hooks, and proof points - not sales closing. Exports play brief CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "current_products": {"type": "array", "items": {"type": "string"}},
                    "expansion_goal": {"type": "string"},
                },
                ["account_name", "expansion_goal"],
            ),
            tool(
                "churn_risk_assessment",
                "Assess churn risk for an account: risk score, warning signals, root causes, "
                "and mitigation actions marketing can own. Exports risk matrix CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "signals": {"type": "array", "items": {"type": "string"},
                                "description": "e.g. usage drop, champion left, support escalations"},
                },
                ["account_name"],
            ),
            tool(
                "account_touchpoint_calendar",
                "Plan marketing touchpoints for an account over a period: events, emails, "
                "content, executive outreach. Exports calendar CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "weeks": {"type": "string", "description": "e.g. 8, 12"},
                    "objective": {"type": "string", "description": "e.g. deepen relationship, upsell"},
                },
                ["account_name"],
            ),
            tool(
                "renewal_campaign_brief",
                "Brief a renewal-focused marketing push: value recap, proof points, "
                "objection handling themes, and timeline - for Parker/Elliot to execute. "
                "Exports renewal brief CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "renewal_date": {"type": "string"},
                    "risk_level": {"type": "string", "description": "low, medium, high"},
                },
                ["account_name", "renewal_date"],
            ),
            tool(
                "key_account_executive_summary",
                "One-page executive summary for Taylor: account snapshot, health, risks, "
                "opportunities, and recommended marketing priorities. Exports summary CSV/xlsx.",
                {
                    "account_name": {"type": "string"},
                    "audience": {"type": "string", "description": "e.g. Taylor, leadership"},
                },
                ["account_name"],
            ),
            tool(
                "customer_portfolio",
                "The REAL customer portfolio, from converted leads: who our customers are, where "
                "they came from, their score, when they converted. The grounded view of the "
                "accounts to manage - not a made-up list. Use to see the book of business before "
                "prioritising accounts.",
                {"limit": {"type": "integer", "description": "Max accounts, default 50"}},
                [],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "account_health_scorecard": self._account_health_scorecard,
            "qbr_plan": self._qbr_plan,
            "stakeholder_map": self._stakeholder_map,
            "expansion_marketing_play": self._expansion_marketing_play,
            "churn_risk_assessment": self._churn_risk_assessment,
            "account_touchpoint_calendar": self._account_touchpoint_calendar,
            "renewal_campaign_brief": self._renewal_campaign_brief,
            "key_account_executive_summary": self._key_account_executive_summary,
            "customer_portfolio": self._customer_portfolio,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Real customer grounding (converted leads = customers) ───────────────────

    def _customers(self) -> list[dict]:
        try:
            from app.repositories.lead_repository import LeadRepository
            rows = LeadRepository().list_for_company(self.company_id, limit=1000)
        except Exception as e:
            log.warning(f"customer read failed: {e}")
            return []
        return [r for r in rows if (r.get("status") or "").lower() == "converted"]

    def _find_customer(self, account: str) -> dict | None:
        """Match a named account to a real converted-lead customer, so a scorecard is
        grounded in that customer's actual record instead of a guess about the name."""
        a = (account or "").strip().lower()
        if not a:
            return None
        for c in self._customers():
            name = (c.get("company_name") or c.get("name") or "").lower()
            if name and (a in name or name in a):
                return c
        return None

    def _customer_portfolio(self, args: dict):
        limit = min(int(args.get("limit") or 50), 200)
        customers = self._customers()[:limit]
        if not customers:
            return ({"success": True, "no_customers": True,
                     "instruction": "No converted customers in the leads table yet, so there is no "
                                    "portfolio to manage. Say so plainly - accounts appear here once "
                                    "leads convert; nothing is invented before then."},
                    {"type": "customer_portfolio", "count": 0, "agent": self.ROLE})
        rows = []
        for c in customers:
            rows.append([c.get("company_name") or c.get("name") or "(unnamed)",
                         c.get("source_detail") or c.get("source") or "-",
                         c.get("score") if c.get("score") is not None else "-",
                         str(c.get("captured_at") or c.get("created_at") or "")[:10]])
        self._publish_table("Customer portfolio", ["account", "source", "score", "converted"], rows)
        return (
            {"success": True, "count": len(customers),
             "accounts": [{"account": c.get("company_name") or c.get("name"),
                           "source": c.get("source_detail") or c.get("source"),
                           "score": c.get("score")} for c in customers],
             "instruction": "Present the real customer book: who they are, where they came from, "
                            "their lead score. These are actual converted customers - the accounts "
                            "worth managing. Recommend which to prioritise (highest score / value)."},
            {"type": "customer_portfolio", "count": len(customers), "agent": self.ROLE},
        )

    # ── Tool implementations ───────────────────────────────────────────────────

    def _account_health_scorecard(self, args: dict):
        account = (args.get("account_name") or "").strip()
        if not account:
            return self._err("account_health_scorecard", "account_name required")
        value = args.get("contract_value") or ""
        tenure = args.get("tenure") or ""
        signals = args.get("known_signals") or ""

        # Ground it in the real customer record when this account is a converted lead, so
        # the scorecard reasons over what we actually know (source, score, when they
        # converted) instead of guessing about a name. What we don't track (product usage,
        # support tickets, NPS) is named as unknown rather than invented.
        import json as _json
        record = self._find_customer(account)
        grounding = ""
        if record:
            grounding = ("\nREAL CUSTOMER RECORD (ground the scorecard in this, and mark any "
                         "dimension we have no data for as 'not tracked' rather than scoring it "
                         "from imagination):\n"
                         + _json.dumps({"company": record.get("company_name") or record.get("name"),
                                        "source": record.get("source_detail") or record.get("source"),
                                        "score": record.get("score"),
                                        "converted_at": str(record.get("captured_at") or "")[:10],
                                        "notes": record.get("notes")}, default=str))
        else:
            grounding = ("\nThis account is NOT a converted customer in our records, so there is no "
                         "real data to score. Say the scorecard is a framework/estimate to confirm, "
                         "not a measured health read - do not present guessed scores as fact.")

        data = self._llm_json_ctx(
            f"Account health scorecard for '{account}'"
            f"{self._opt('contract_value', value)}"
            f"{self._opt('tenure', tenure)}"
            f"{self._opt('known_signals', signals)}.\n" + grounding + "\n"
            "Return JSON: {\"overall_tier\": str (green/yellow/red), \"dimensions\": "
            "[{\"dimension\": str, \"score\": str (1-10 or 'not tracked'), \"evidence\": str, "
            "\"trend\": str}], \"summary\": str, \"recommended_actions\": [str]}",
            evidence=grounding,
            recall_query=f"account health {account}",
            max_tokens=2600,
        )
        dimensions = data.get("dimensions") or []
        if not dimensions:
            return self._empty_llm("account_health_scorecard")

        rows = [[d.get("dimension"), d.get("score"), d.get("evidence"), d.get("trend")]
                for d in dimensions]
        rows.append(["OVERALL", data.get("overall_tier"), data.get("summary"), ""])
        self._publish_table(f"Account health - {account}",
                            ["dimension", "score", "evidence", "trend"], rows)
        self._auto_save(f"Health scorecard for {account}: tier={data.get('overall_tier')}, "
                        f"{len(dimensions)} dimensions")
        return (
            {"success": True, "account_name": account, "overall_tier": data.get("overall_tier"),
             "actions": self._sample(data.get("recommended_actions") or []),
             "instruction": self._file_instruction("health scorecard")},
            {"type": "account_health_scorecard", "account": account, "agent": self.ROLE},
        )

    def _qbr_plan(self, args: dict):
        account = (args.get("account_name") or "").strip()
        if not account:
            return self._err("qbr_plan", "account_name required")
        quarter = args.get("quarter") or "next quarter"
        focus = args.get("focus") or "value delivery"

        data = self._llm_json_ctx(
            f"QBR plan for '{account}', {quarter}, focus: {focus}.\n"
            "Return JSON: {\"agenda\": [{\"section\": str, \"duration_min\": str, "
            "\"owner\": str, \"talking_points\": str}], \"wins\": [str], "
            "\"gaps\": [str], \"action_items\": [{\"item\": str, \"owner\": str, \"due\": str}]}",
            recall_query=f"QBR {account}",
            max_tokens=2800,
        )
        agenda = data.get("agenda") or []
        if not agenda:
            return self._empty_llm("qbr_plan")

        rows = [[a.get("section"), a.get("duration_min"), a.get("owner"), a.get("talking_points")]
                for a in agenda]
        self._publish_table(f"QBR plan - {account} ({quarter})",
                            ["section", "duration_min", "owner", "talking_points"], rows)
        self._auto_save(f"QBR plan for {account} ({quarter}): {len(agenda)} agenda sections")
        return (
            {"success": True, "account_name": account, "quarter": quarter,
             "action_items": len(data.get("action_items") or []),
             "instruction": self._file_instruction("QBR agenda")},
            {"type": "qbr_plan", "account": account, "agent": self.ROLE},
        )

    def _stakeholder_map(self, args: dict):
        account = (args.get("account_name") or "").strip()
        if not account:
            return self._err("stakeholder_map", "account_name required")
        contacts = args.get("known_contacts") or []

        data = self._llm_json_ctx(
            f"Stakeholder map for account '{account}'"
            f"{self._opt_list('known contacts', contacts)}.\n"
            "Return JSON: {\"stakeholders\": [{\"name\": str, \"role\": str, "
            "\"influence\": str (high/medium/low), \"sentiment\": str, "
            "\"comm_preference\": str, \"marketing_approach\": str}]}",
            recall_query=f"stakeholders {account}",
            max_tokens=2600,
        )
        stakeholders = data.get("stakeholders") or []
        if not stakeholders:
            return self._empty_llm("stakeholder_map")

        rows = [[s.get("name"), s.get("role"), s.get("influence"),
                 s.get("sentiment"), s.get("comm_preference"), s.get("marketing_approach")]
                for s in stakeholders]
        self._publish_table(f"Stakeholder map - {account}",
                            ["name", "role", "influence", "sentiment", "comm_preference",
                             "marketing_approach"], rows)
        self._auto_save(f"Stakeholder map for {account}: {len(stakeholders)} contacts mapped")
        return (
            {"success": True, "account_name": account, "stakeholder_count": len(stakeholders),
             "stakeholders": [s.get("name") for s in self._sample(stakeholders)],
             "instruction": self._file_instruction("stakeholder map")},
            {"type": "stakeholder_map", "account": account, "agent": self.ROLE},
        )

    def _expansion_marketing_play(self, args: dict):
        account = (args.get("account_name") or "").strip()
        goal = (args.get("expansion_goal") or "").strip()
        if not account or not goal:
            return self._err("expansion_marketing_play", "account_name and expansion_goal required")
        products = args.get("current_products") or []

        data = self._llm_json_ctx(
            f"Marketing-led expansion play for '{account}', goal: {goal}"
            f"{self._opt_list('current products', products)}.\n"
            "Return JSON: {\"whitespace\": str, \"angles\": [{\"angle\": str, \"proof_point\": str, "
            "\"channel\": str, \"cta\": str}], \"timeline\": str, \"success_metrics\": [str]}",
            recall_query=f"expansion {account}",
            max_tokens=2600,
        )
        angles = data.get("angles") or []
        if not angles:
            return self._empty_llm("expansion_marketing_play")

        rows = [[a.get("angle"), a.get("proof_point"), a.get("channel"), a.get("cta")]
                for a in angles]
        self._publish_table(f"Expansion play - {account}",
                            ["angle", "proof_point", "channel", "cta"], rows)
        self._auto_save(f"Expansion play for {account}: {len(angles)} angles, goal={goal}")
        return (
            {"success": True, "account_name": account, "angles": len(angles),
             "whitespace": (data.get("whitespace") or "")[:200],
             "instruction": self._file_instruction("expansion play")},
            {"type": "expansion_marketing_play", "account": account, "agent": self.ROLE},
        )

    def _churn_risk_assessment(self, args: dict):
        account = (args.get("account_name") or "").strip()
        if not account:
            return self._err("churn_risk_assessment", "account_name required")
        signals = args.get("signals") or []

        data = self._llm_json_ctx(
            f"Churn risk assessment for '{account}'"
            f"{self._opt_list('signals', signals)}.\n"
            "Return JSON: {\"risk_score\": str (1-10), \"risk_tier\": str, "
            "\"warning_signals\": [{\"signal\": str, \"severity\": str, \"evidence\": str}], "
            "\"root_causes\": [str], \"marketing_mitigations\": [{\"action\": str, "
            "\"owner\": str, \"timeline\": str}]}",
            recall_query=f"churn risk {account}",
            max_tokens=2600,
        )
        warnings = data.get("warning_signals") or []
        if not warnings and not data.get("marketing_mitigations"):
            return self._empty_llm("churn_risk_assessment")

        rows = [[w.get("signal"), w.get("severity"), w.get("evidence")] for w in warnings]
        for m in (data.get("marketing_mitigations") or []):
            rows.append(["MITIGATION", m.get("action"), m.get("owner"), m.get("timeline")])
        self._publish_table(f"Churn risk - {account}",
                            ["item", "severity", "detail", "timeline"], rows)
        self._auto_save(f"Churn risk for {account}: score={data.get('risk_score')}, "
                        f"tier={data.get('risk_tier')}")
        return (
            {"success": True, "account_name": account, "risk_score": data.get("risk_score"),
             "risk_tier": data.get("risk_tier"),
             "mitigations": len(data.get("marketing_mitigations") or []),
             "instruction": self._file_instruction("churn risk matrix")},
            {"type": "churn_risk_assessment", "account": account, "agent": self.ROLE},
        )

    def _account_touchpoint_calendar(self, args: dict):
        account = (args.get("account_name") or "").strip()
        if not account:
            return self._err("account_touchpoint_calendar", "account_name required")
        weeks = args.get("weeks") or "8"
        objective = args.get("objective") or "strengthen relationship"

        data = self._llm_json_ctx(
            f"Marketing touchpoint calendar for '{account}' over {weeks} weeks. "
            f"Objective: {objective}.\n"
            "Return JSON: {\"touchpoints\": [{\"week\": int, \"date_hint\": str, "
            "\"touchpoint_type\": str, \"channel\": str, \"message_theme\": str, "
            "\"owner\": str (marketing role)}]}",
            recall_query=f"account touchpoints {account}",
            max_tokens=2800,
        )
        touchpoints = data.get("touchpoints") or []
        if not touchpoints:
            return self._empty_llm("account_touchpoint_calendar")

        rows = [[t.get("week"), t.get("date_hint"), t.get("touchpoint_type"),
                 t.get("channel"), t.get("message_theme"), t.get("owner")] for t in touchpoints]
        self._publish_table(f"Touchpoint calendar - {account}",
                            ["week", "date_hint", "touchpoint_type", "channel",
                             "message_theme", "owner"], rows)
        self._auto_save(f"Touchpoint calendar for {account}: {len(touchpoints)} touchpoints over {weeks}w")
        return (
            {"success": True, "account_name": account, "touchpoints": len(touchpoints),
             "instruction": self._file_instruction("touchpoint calendar")},
            {"type": "account_touchpoint_calendar", "account": account, "agent": self.ROLE},
        )

    def _renewal_campaign_brief(self, args: dict):
        account = (args.get("account_name") or "").strip()
        renewal = (args.get("renewal_date") or "").strip()
        if not account or not renewal:
            return self._err("renewal_campaign_brief", "account_name and renewal_date required")
        risk = args.get("risk_level") or "medium"

        data = self._llm_json_ctx(
            f"Renewal marketing brief for '{account}', renewal: {renewal}, risk: {risk}.\n"
            "Brief is for Parker (campaigns) and Elliot (email) to execute - not sales closing.\n"
            "Return JSON: {\"value_recap\": [str], \"proof_points\": [str], "
            "\"objection_themes\": [{\"objection\": str, \"response_angle\": str}], "
            "\"timeline\": [{\"milestone\": str, \"date_offset\": str, \"channel\": str, "
            "\"deliverable\": str}], \"kpis\": [str]}",
            recall_query=f"renewal {account}",
            max_tokens=2800,
        )
        timeline = data.get("timeline") or []
        if not timeline:
            return self._empty_llm("renewal_campaign_brief")

        rows = [[t.get("milestone"), t.get("date_offset"), t.get("channel"), t.get("deliverable")]
                for t in timeline]
        self._publish_table(f"Renewal brief - {account}",
                            ["milestone", "date_offset", "channel", "deliverable"], rows)
        self._auto_save(f"Renewal brief for {account} (renewal {renewal}, risk={risk})")
        return (
            {"success": True, "account_name": account, "renewal_date": renewal,
             "milestones": len(timeline),
             "instruction": self._file_instruction("renewal brief - hand to Parker/Elliot")},
            {"type": "renewal_campaign_brief", "account": account, "agent": self.ROLE},
        )

    def _key_account_executive_summary(self, args: dict):
        account = (args.get("account_name") or "").strip()
        if not account:
            return self._err("key_account_executive_summary", "account_name required")
        audience = args.get("audience") or "Taylor"

        data = self._llm_json_ctx(
            f"Executive summary for key account '{account}', audience: {audience}.\n"
            "Return JSON: {\"snapshot\": str, \"health\": str, \"revenue_context\": str, "
            "\"top_risks\": [str], \"opportunities\": [str], "
            "\"marketing_priorities\": [{\"priority\": str, \"rationale\": str, \"owner\": str}]}",
            recall_query=f"account summary {account}",
            max_tokens=2400,
        )
        priorities = data.get("marketing_priorities") or []
        if not data.get("snapshot"):
            return self._empty_llm("key_account_executive_summary")

        rows = [[p.get("priority"), p.get("rationale"), p.get("owner")] for p in priorities]
        rows.insert(0, ["SNAPSHOT", data.get("snapshot"), data.get("health")])
        self._publish_table(f"Executive summary - {account}",
                            ["item", "detail", "owner"], rows)
        self._auto_save(f"Executive summary for {account} ({audience})")
        return (
            {"success": True, "account_name": account,
             "health": data.get("health"),
             "priorities": [p.get("priority") for p in self._sample(priorities)],
             "instruction": self._file_instruction("executive summary for Taylor")},
            {"type": "key_account_executive_summary", "account": account, "agent": self.ROLE},
        )
