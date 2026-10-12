"""Sam - Sales Analyst.

Lives in the numbers: pipeline health, forecasts, win/loss patterns, and
quota/capacity math. Works from data the team provides plus company memory -
where a number is missing, Sam says so instead of inventing it. Sam does NOT
prospect, write outreach, or run deals.

Built on ContentBaseAgent - the shared executor base (memory-aware LLM calls,
auto-saved learnings, CSV/xlsx exports).
"""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class SalesAnalyst(ContentBaseAgent):

    ROLE = "sales_analyst"
    _READ_ONLY_TOOLS = (
        "pipeline_status", "pipeline_health_review", "sales_forecast",
        "win_loss_analysis", "quota_capacity_plan",
    )
    # Their work names people to reach - see EmployeeAgent._NAMES_PEOPLE.
    _NAMES_PEOPLE = True

    def _finish_after_tool_round(self, done: list) -> bool:
        # A pipeline snapshot is fully answered by this deterministic tool. Another
        # open tool turn was measured drifting into image reads and blog approvals
        # after the requested numbers had already been returned.
        craft = [name for name in (self._plan or []) if name not in self._LEAN_CORE]
        return craft == ["pipeline_status"] and any(
            tc.function.name == "pipeline_status" and result.get("success")
            for tc, (result, _action) in done)

    def _final_synthesis(self, messages: list, delegations: list | None = None) -> str:
        snapshot = getattr(self, "_pipeline_snapshot", None)
        craft = [name for name in (getattr(self, "_plan", None) or []) if name not in self._LEAN_CORE]
        if snapshot and craft == ["pipeline_status"] and not delegations:
            # This opener uses the existing report handback protocol, so Alex preserves
            # the same evidence instead of asking a second model to rewrite the counts.
            chrome = self._REPORT_CHROME.get(self._report_register(), self._REPORT_CHROME["en"])
            lines = [chrome["one"], "", "Sales pipeline (saved business records)",
                     f"Total: {snapshot['total']}. Reply queue: {snapshot.get('needs_a_reply', 0)}. "
                     f"Waiting on a person: {snapshot.get('waiting_on_a_human', 0)}."]
            lines += [f"- {stage}: {count}" for stage, count in snapshot.get("at_stage", {}).items()]
            lines += [f"- {row['company']}: {row['status']}. "
                      f"Recorded reason: {row.get('evidence') or 'unknown'}"
                      for row in snapshot.get("closed_records", [])]
            for work in snapshot.get("saved_work", []):
                owner = (getattr(self, "_pipeline_owner_names", {}) or {}).get(work.get("owner"))
                owner = owner or str(work.get("owner") or "Sales").replace("_", " ")
                lines.append(f"- {work['company']}: {work.get('state') or 'pending'}; next owner: {owner}. "
                             f"{work.get('reason') or ''}"
                             + (f" Next review: {work['next_review_at']}." if work.get('next_review_at') else ""))
            if snapshot.get("account_evidence"):
                lines += ["", "Saved buyer evidence (identity is not buying intent):"]
                for account in snapshot["account_evidence"]:
                    evidence = account["buyer_identity"]
                    lines.append(f"- {account['company']} [lead {account['lead_id']}]: "
                                 f"{account['status']}; buyer identity "
                                 f"{'confirmed' if evidence['confirmed'] else 'unconfirmed'}. "
                                 f"Source: {evidence.get('source_url') or 'not recorded'}. "
                                 f"Evidence: {evidence.get('evidence') or 'not recorded'}. "
                                 f"Checked: {evidence.get('checked_at') or 'not recorded'}.")
                if snapshot.get("account_evidence_truncated"):
                    lines.append("Buyer evidence is limited to 30 active records; the funnel counts cover all business leads.")
            return "\n".join(lines)
        return super()._final_synthesis(messages, delegations)

    def _specialty_brief(self) -> str:
        return (
            "You are the Sales Analyst - turn pipeline data into decisions.\n"
            "DO NOT: prospect (SDR), write outreach (outreach specialist), or run deals "
            "(account executive).\n"
            "DO: pipeline health reviews, forecasts, win/loss analysis, quota & capacity "
            "planning, conversion diagnostics.\n"
            "DATA RULES (non-negotiable):\n"
            "- Analyse ONLY numbers given in the task/context or found in company memory. "
            "A missing number is reported as 'no data' - NEVER estimated silently.\n"
            "- Every insight ends with the action it implies ('so we should…').\n"
            "- Forecasts show assumptions explicitly, with a base/upside/downside range, "
            "never a single false-precision number."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        for p in ("hubspot", "salesforce"):
            if self.provider_connected(p):
                parts.append(f"{p} connected")
        return ", ".join(parts)

    def _extra_tools(self) -> list:
        return [
            tool(
                "pipeline_status",
                "THE funnel as it actually stands - counted from the leads themselves, not "
                "estimated. How many were researched, qualified, contacted, replied, have a "
                "meeting or a proposal, and how many are waiting on a human. Use this "
                "whenever the founder asks how the pipeline is doing, what happened to the "
                "leads we found, or where things stand. Needs no input.",
                {},
                [],
            ),
            tool(
                "pipeline_health_review",
                "Judge the pipeline's health - coverage, stage conversion, stuck deals, "
                "concentration risk. Reads the stored pipeline by default; only pass "
                "`pipeline_data` when the numbers come from somewhere else (a CRM export, a "
                "spreadsheet). Exports CSV/xlsx.",
                {
                    "pipeline_data": {"type": "string", "description":
                                      "Only if the data is NOT in our pipeline - paste it."},
                    "period": {"type": "string", "description": "e.g. Q3, this month (optional)"},
                },
                [],
            ),
            tool(
                "sales_forecast",
                "Forecast revenue from pipeline + historicals with explicit assumptions and "
                "base/upside/downside scenarios. Exports CSV/xlsx.",
                {
                    "pipeline_data": {"type": "string"},
                    "historicals": {"type": "string", "description": "Past performance data (optional)"},
                    "horizon": {"type": "string", "description": "e.g. this quarter, next 90 days"},
                },
                ["pipeline_data"],
            ),
            tool(
                "win_loss_analysis",
                "Analyse won/lost deals for patterns: why we win, why we lose, by segment/"
                "source/competitor, with actions. Exports CSV/xlsx.",
                {
                    "deals_data": {"type": "string", "description": "Won/lost deals with any known reasons"},
                },
                ["deals_data"],
            ),
            tool(
                "quota_capacity_plan",
                "Work backwards from a revenue target to required activity: deals needed, "
                "pipeline coverage, leads/meetings per period given conversion rates. "
                "Missing rates are flagged, not invented. Exports CSV/xlsx.",
                {
                    "target": {"type": "string", "description": "Revenue/deals target"},
                    "known_rates": {"type": "string", "description": "Known conversion rates/ACV (optional)"},
                    "period": {"type": "string", "description": "e.g. quarter, month"},
                },
                ["target"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "pipeline_status":
            return self._pipeline_status(args)
        if name == "pipeline_health_review":
            return self._pipeline_health_review(args)
        if name == "sales_forecast":
            return self._sales_forecast(args)
        if name == "win_loss_analysis":
            return self._win_loss_analysis(args)
        if name == "quota_capacity_plan":
            return self._quota_capacity_plan(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    #: The funnel, in the order it happens. Reported in full including the empty stages -
    #: "0 replied" is the most useful number on the page when 40 were contacted, and a
    #: funnel that silently omits its zeroes reads as if the drop-off never happened.
    FUNNEL = ("researched", "qualified", "contacted", "replied", "meeting", "proposal", "won")
    ENDED = ("disqualified", "lost")

    def _pipeline_status(self, _args: dict):
        """The funnel counted off the leads themselves. No model, no estimate.

        This is the question a founder actually asks - of the leads we found last week, how
        many were emailed, how many replied - and until leads carried a stage there was no
        way to answer it. It stays deterministic on purpose: a number a model produced is a
        number nobody can check against the rows.
        """
        self._pipeline_snapshot = None
        try:
            from app.repositories.conversation_repository import ConversationRepository
            from app.repositories.lead_repository import LeadRepository

            from app.services.outreach.sales_work import business_leads, internal_test
            all_leads = LeadRepository().list_for_company(self.company_id, limit=2000)
            test_ids = {str(l["id"]) for l in all_leads if internal_test(l)}
            leads = business_leads(all_leads)
            waiting = ConversationRepository().awaiting_human(self.company_id, limit=200)
            to_answer = ConversationRepository().needing_reply(self.company_id, limit=200)
            waiting = [row for row in waiting if str(row.get("lead_id")) not in test_ids]
            to_answer = [row for row in to_answer if str(row.get("lead_id")) not in test_ids]
        except Exception as e:
            log.warning(f"pipeline unreadable: {e}")
            return self._err("pipeline_status",
                             "The pipeline could not be read, so no numbers are given "
                             "rather than guessed ones.")
        if not leads:
            self._pipeline_snapshot = {"success": True, "total": 0}
            return ({"success": True, "total": 0,
                     "instruction": "Say plainly that no leads are in the pipeline yet, and "
                                    "that build_lead_list is what puts them there."},
                    {"type": "pipeline_status", "total": 0, "agent": self.ROLE})

        counts = {stage: 0 for stage in self.FUNNEL}
        ended = {stage: 0 for stage in self.ENDED}
        opted_out = 0
        for lead in leads:
            status = lead.get("status") or "new"
            if status == "new":
                status = "researched"          # inbound and outbound share the entry stage
            if status in counts:
                counts[status] += 1
            elif status in ended:
                ended[status] += 1
            if lead.get("do_not_contact"):
                opted_out += 1

        # Reached, not sitting-at: a lead that replied was also contacted, and a funnel that
        # counts only current stages shows contacted dropping as things go well.
        #
        # Counted from each lead's own trail rather than by summing the stages ahead of it,
        # because summing loses every lead that ended. Three companies researched and one
        # disqualified came out as "researched: 2" - the drop-off from research to qualified,
        # which is the first thing a founder looks at, was invisible.
        reached = {stage: 0 for stage in self.FUNNEL}
        for lead in leads:
            trail = {step.get("stage") for step in (lead.get("pipeline") or [])}
            status = lead.get("status") or "new"
            here = self.FUNNEL.index(status) if status in self.FUNNEL else -1
            for i, stage in enumerate(self.FUNNEL):
                if (stage == "qualified" and "qualified" not in trail and status != "qualified"
                        and any(step.get("qualification_pending") for step in (lead.get("pipeline") or []))):
                    continue
                # In its trail, or implied by where it sits now - a lead moved straight to
                # `contacted` was researched whether or not anything wrote that down.
                if stage in trail or (here >= i) or stage == "researched":
                    reached[stage] += 1

        rows = [[stage, counts[stage], reached[stage],
                 f"{round(100 * reached[stage] / max(reached['researched'], 1))}%"]
                for stage in self.FUNNEL]
        rows += [[stage, ended[stage], "-", "-"] for stage in self.ENDED if ended[stage]]
        self._publish_table("Pipeline status", ["stage", "sitting here", "reached", "of all"],
                            rows)

        result = {"success": True, "total": len(leads),
                  "at_stage": counts, "reached": reached, "ended": ended,
                  "needs_a_reply": len(to_answer), "waiting_on_a_human": len(waiting),
                  "opted_out": opted_out,
                  "instruction": (
                      "Give the funnel in 3-5 short lines, biggest drop-off first. These are "
                      "counted rows, not estimates - do not round them or add any number "
                      "that is not here."
                  )}
        from app.services.outreach.sales_work import work_state
        result["saved_work"] = [
            {"lead_id": str(lead["id"]), "company": lead.get("company_name") or "",
             **work_state(lead)} for lead in leads
            if lead.get("status") not in self.ENDED and not lead.get("do_not_contact")
            and work_state(lead)]
        result["closed_records"] = [
            {"company": lead.get("company_name") or "", "status": lead.get("status"),
             "evidence": next((str(step["note"])[:500]
                               for step in reversed(lead.get("pipeline") or [])
                               if isinstance(step, dict) and step.get("stage") == lead.get("status")
                               and step.get("note")), "")}
            for lead in leads if lead.get("status") in self.ENDED]
        active = [lead for lead in leads if lead.get("status") not in self.ENDED and not lead.get("do_not_contact")]
        result["account_evidence"] = []
        for lead in active[:30]:
            qualification = lead.get("qualification") if isinstance(lead.get("qualification"), dict) else {}
            identity = qualification.get("buyer_identity") if isinstance(qualification.get("buyer_identity"), dict) else {}
            result["account_evidence"].append({
                "lead_id": str(lead["id"]), "company": lead.get("company_name") or "",
                "status": lead.get("status") or "new",
                "buyer_identity": {"confirmed": identity.get("confirmed") is True,
                    "source_url": str(identity.get("source_url") or "")[:1000],
                    "evidence": str(identity.get("evidence") or "")[:500],
                    "checked_at": identity.get("checked_at")},
            })
        result["account_evidence_truncated"] = len(active) > 30
        result["instruction"] += (
            " Report next actions and owners from saved_work. A future review is scheduled "
            "work, not an empty queue. Use the saved owner role and installed employee names; "
            "do not invent a Sales Operations team or say nothing is pending when saved_work "
            "has entries. Closed-record reasons come only from closed_records evidence; "
            "if missing, say unknown. Cite account_evidence for a selected account's buyer "
            "identity; do not invent evidence or treat confirmed identity as buying intent "
            "or qualification. Unconfirmed accounts remain unconfirmed. Reporting this "
            "data changes no assignment or setting."
        )
        if waiting:
            result["instruction"] += (
                f" Say clearly that {len(waiting)} conversation(s) are stopped and waiting "
                "on a person - that is the queue costing us deals right now."
            )
        self._pipeline_snapshot = result
        node = getattr(self, "node", {}) or {}
        if node.get("department_id"):
            from app.repositories.agent_repository import AgentRepository
            self._pipeline_owner_names = {a.get("role"): a.get("name")
                                          for a in AgentRepository().get_by_department(node["department_id"]) or []}
        return (result, {"type": "pipeline_status", "total": len(leads), "agent": self.ROLE})

    def _pipeline_health_review(self, args: dict):
        data_in = (args.get("pipeline_data") or "").strip()
        source = "pasted data"
        if not data_in:
            # Reading our own pipeline beats asking the founder to paste it back to us. The
            # source is named in the output either way: the moment both feed one review they
            # will disagree, and a reader who cannot tell which was used cannot resolve it.
            data_in, source = self._stored_pipeline_text()
            if not data_in:
                return self._err(
                    "pipeline_health_review",
                    "No leads in the pipeline and nothing pasted. Run build_lead_list, or "
                    "paste the pipeline data to review.",
                )
        period = args.get("period") or ""

        data = self._llm_json_ctx(
            f"Review this pipeline{self._opt('period', period)}:\n{data_in[:3000]}\n"
            "Compute only from the data given - anything missing is 'no data'.\n"
            "Won, converted, lost and disqualified records are closed; do not call them "
            "stalled deals. An owner and next review already saved on a lead are assigned "
            "work, not an unassigned gap. Contact availability and buyer qualification "
            "are separate facts; a missing email alone does not establish missing fit.\n"
            "Return JSON: {\"findings\": [{\"area\": str (coverage/conversion/velocity/"
            "concentration/stuck_deals), \"finding\": str, \"evidence\": str, "
            "\"action\": str, \"severity\": str (ok/watch/act_now)}], \"summary\": str}",
            recall_query=f"pipeline review {period}",
            max_tokens=2400,
        )
        findings = data.get("findings") or []
        if not findings:
            return self._empty_llm("pipeline_health_review")

        rows = [[f.get("area"), f.get("finding"), f.get("evidence"),
                 f.get("action"), f.get("severity")] for f in findings]
        self._publish_table(f"Pipeline health{f' - {period}' if period else ''}",
                            ["area", "finding", "evidence", "action", "severity"], rows)
        self._auto_save(f"Pipeline review{f' {period}' if period else ''}: "
                        f"{data.get('summary', '')[:160]}")
        return (
            {"success": True, "summary": data.get("summary"),
             "findings_count": len(findings), "top_findings": self._sample(findings),
             "source": source,
             "instruction": f"Say which numbers this is based on: {source}."},
            {"type": "pipeline_reviewed", "period": period, "source": source,
             "agent": self.ROLE},
        )

    def _stored_pipeline_text(self) -> tuple[str, str]:
        """Our own leads, as text a reviewer can reason over."""
        try:
            from app.repositories.lead_repository import LeadRepository

            from app.services.outreach.sales_work import business_leads, work_state
            leads = business_leads(LeadRepository().list_for_company(self.company_id, limit=500))
        except Exception as e:
            log.warning(f"stored pipeline unreadable: {e}")
            return "", "pasted data"
        if not leads:
            return "", "pasted data"
        lines = []
        for l in leads:
            trail = l.get("pipeline") if isinstance(l.get("pipeline"), list) else []
            stage_note = (trail[-1].get("note") if trail and isinstance(trail[-1], dict) else "")
            lines.append(
                f"{l.get('company_name') or l.get('target_domain') or 'unnamed'} | "
                f"stage={l.get('status')} | score={l.get('score') if l.get('score') is not None else '-'} | "
                f"last touch={(l.get('last_touch_at') or '-')[:10]} | "
                f"next action={work_state(l).get('state') or '-'} | "
                f"owner={work_state(l).get('owner') or '-'} | "
                f"reason={work_state(l).get('reason') or '-'} | "
                f"next review={work_state(l).get('next_review_at') or '-'} | "
                f"contact email={'present' if l.get('email') else 'missing'} | "
                f"do not contact={bool(l.get('do_not_contact'))} | "
                f"stage evidence={str(stage_note or l.get('notes') or '-')[:300]}"
            )
        return "\n".join(lines), f"our own pipeline ({len(leads)} leads)"

    def _sales_forecast(self, args: dict):
        pipeline = (args.get("pipeline_data") or "").strip()
        if not pipeline:
            return self._err("sales_forecast", "pipeline_data required")
        historicals = args.get("historicals") or ""
        horizon = args.get("horizon") or "this quarter"

        data = self._llm_json_ctx(
            f"Forecast revenue for {horizon} from:\nPIPELINE:\n{pipeline[:2500]}\n"
            f"HISTORICALS:\n{historicals[:1000] or '(none provided)'}\n"
            "Show assumptions explicitly. Where a conversion rate isn't given or in memory, "
            "flag it as an assumption with your reasoning - never silent estimates.\n"
            "Return JSON: {\"scenarios\": [{\"scenario\": str (base/upside/downside), "
            "\"amount\": str, \"reasoning\": str}], \"assumptions\": [str], "
            "\"biggest_swing_factor\": str}",
            recall_query=f"forecast {horizon} conversion rates",
            max_tokens=2000,
        )
        scenarios = data.get("scenarios") or []
        if not scenarios:
            return self._empty_llm("sales_forecast")

        rows = [[s.get("scenario"), s.get("amount"), s.get("reasoning")] for s in scenarios]
        self._publish_table(f"Forecast - {horizon}",
                            ["scenario", "amount", "reasoning"], rows)
        scenario_line = "; ".join(
            f"{s.get('scenario')}={s.get('amount')}" for s in scenarios)
        self._auto_save(f"Forecast {horizon}: {scenario_line}")
        return (
            {"success": True, "scenarios": scenarios,
             "assumptions": data.get("assumptions"),
             "biggest_swing_factor": data.get("biggest_swing_factor")},
            {"type": "forecast_built", "horizon": horizon, "agent": self.ROLE},
        )

    def _win_loss_analysis(self, args: dict):
        deals = (args.get("deals_data") or "").strip()
        if not deals:
            return self._err("win_loss_analysis", "deals_data required")

        data = self._llm_json_ctx(
            f"Win/loss analysis on:\n{deals[:3000]}\n"
            "Patterns only from the data given.\n"
            "Return JSON: {\"patterns\": [{\"pattern\": str, \"side\": str (win/loss), "
            "\"evidence\": str, \"action\": str}], \"headline\": str}",
            recall_query="win loss patterns lost deals reasons",
            max_tokens=2000,
        )
        patterns = data.get("patterns") or []
        if not patterns:
            return self._empty_llm("win_loss_analysis")

        rows = [[p.get("pattern"), p.get("side"), p.get("evidence"), p.get("action")]
                for p in patterns]
        self._publish_table("Win/loss analysis",
                            ["pattern", "side", "evidence", "action"], rows)
        self._auto_save(f"Win/loss: {data.get('headline', '')[:180]}")
        return (
            {"success": True, "headline": data.get("headline"),
             "patterns_count": len(patterns), "patterns": self._sample(patterns)},
            {"type": "win_loss_analysed", "agent": self.ROLE},
        )

    def _quota_capacity_plan(self, args: dict):
        target = (args.get("target") or "").strip()
        if not target:
            return self._err("quota_capacity_plan", "target required")
        rates = args.get("known_rates") or ""
        period = args.get("period") or "quarter"

        data = self._llm_json_ctx(
            f"Work backwards from target '{target}' for the {period}.\n"
            f"Known rates/ACV: {rates or '(none provided)'}\n"
            "Show the funnel math step by step. Every rate you use must either come from the "
            "known rates/memory or be flagged '[ASSUMED]' with the value you assumed.\n"
            "Return JSON: {\"funnel\": [{\"stage\": str, \"needed\": str, \"rate_used\": str, "
            "\"rate_source\": str (provided/memory/ASSUMED)}], \"weekly_activity\": str, "
            "\"feasibility_note\": str}",
            recall_query=f"conversion rates ACV quota {period}",
            max_tokens=2000,
        )
        funnel = data.get("funnel") or []
        if not funnel:
            return self._empty_llm("quota_capacity_plan")

        rows = [[f.get("stage"), f.get("needed"), f.get("rate_used"), f.get("rate_source")]
                for f in funnel]
        self._publish_table(f"Quota plan - {target} ({period})",
                            ["stage", "needed", "rate_used", "rate_source"], rows)
        self._auto_save(f"Quota plan for {target}/{period}: {data.get('weekly_activity', '')[:120]}")
        return (
            {"success": True, "funnel": funnel,
             "weekly_activity": data.get("weekly_activity"),
             "feasibility_note": data.get("feasibility_note")},
            {"type": "quota_planned", "target": target[:60], "agent": self.ROLE},
        )
