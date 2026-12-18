"""Noa - Marketing Analyst.

Answers the question every other marketing agent creates and none of them can settle:
what actually worked. Reads real captured leads, real campaign metrics and real
analytics - and where a number was never measured, says so instead of estimating it.

The research analyst studies the market. This one studies our own results.
"""

from __future__ import annotations

import re

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)

#: A money amount with its period when one is given: "$200 / month", "€1,500", "300 USD".
_AMOUNT = re.compile(
    r"(?:[$€£₹]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|INR|dollars)\b)"
    r"(?:\s?(?:/|per|a)\s?(?:mo(?:nth)?|week|day|y(?:ea)?r)\b)?", re.I)
#: A figure a tool returned under a money field, written without a currency sign: "ad_spend": 120.
_MONEY_FIELD = re.compile(
    r"\b(?:\w*_)?(?:spend|budget|cost|cpc|cpa|cac|revenue|price|mrr|arr)\w*\W{0,6}(\d[\d,]*(?:\.\d+)?)", re.I)


def _amount(text: str) -> float:
    return float(re.search(r"\d[\d,]*(?:\.\d+)?", text).group(0).replace(",", ""))


def unread_amounts(text: str, read: str) -> list[str]:
    """Money amounts in `text` that nothing in `read` gave: a budget the model proposed."""
    known = {_amount(m.group(0)) for m in _AMOUNT.finditer(read or "")}
    known |= {float(m.group(1).replace(",", "")) for m in _MONEY_FIELD.finditer(read or "")}
    return list(dict.fromkeys(m.group(0) for m in _AMOUNT.finditer(text or "")
                              if _amount(m.group(0)) not in known))


def without_amounts(text: str, amounts: list[str]) -> str:
    """`text` with each amount gone: an aside holding one goes whole, a bare one becomes words."""
    for a in amounts:
        text = re.sub(r"\s?\([^()]*" + re.escape(a) + r"[^()]*\)", "", text)
        text = text.replace(a, "an amount you set")
    return text


class MarketingAnalyst(ContentBaseAgent):

    ROLE = "marketing_analyst"

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        # Told every figure comes from a tool, a snapshot still proposed "$200 / month" for ads.
        made_up = unread_amounts(base.get("output") or "", self._read_this_run())
        if made_up:
            log.warning(f"analyst: took out amounts no tool returned {made_up[:4]}")
            base["output"] = without_amounts(base["output"], made_up)
        return base

    def _specialty_brief(self) -> str:
        return (
            "YOU MEASURE WHAT HAPPENED - nobody else in this team does. Content, ads, SEO "
            "and demand gen all produce work; you are the only one who says whether it "
            "worked, and the team will plan around whatever you report.\n"
            "That makes one rule absolute: EVERY FIGURE YOU GIVE MUST COME FROM A TOOL "
            "RESULT. Not from what a channel 'typically' does, not from an industry "
            "benchmark dressed as this company's number. If a metric was never measured, "
            "the honest answer is that it was never measured, followed by what would have "
            "to be connected or tracked to know it. A founder can act on 'we can't see "
            "this yet'. A founder who budgets against a number you invented loses money.\n"
            "Where you do have data, be direct about what it means - including when the "
            "answer is that a channel is not working. Attribution is judgement, not fact: "
            "say which leads you can trace to a source and which you cannot, rather than "
            "assigning all of them somewhere so the table looks complete.\n"
            "RUN, DON'T ASK OR PROMISE. For an analytics / Google Analytics / Search "
            "Console / traffic report, call your reporting tool STRAIGHT AWAY - it uses OUR "
            "OWN site automatically and defaults to a sensible window, so never stop to ask "
            "the founder for our own URL, property ID, account email, service-account key, "
            "or auth method, and never make them supply a date range you could just default. "
            "The tool returns the real numbers when the source is connected, and surfaces a "
            "Connect card when it is not - either way you RUN it and relay exactly what it "
            "returned. NEVER promise to 'run live queries and pull the real numbers' before "
            "you have actually run the tool and seen them, and NEVER invent a credentials "
            "form. If a source is not connected, say so in your first line and point at the "
            "Connect card - connection is the only blocker.\n"
            "YOUR REPORT IS ABOUT WHATEVER PROPERTY THE TOOL RETURNED - that is our own "
            "connected site, and its real numbers ARE the answer. Ground every word in that "
            "tool result, never in a URL from the request. If the SAME request also named a "
            "DIFFERENT website (for an audit, a competitor teardown, anything), that site is "
            "NOT the subject of your analytics: never relabel our numbers as its, never write "
            "'not connected for <that site>', and never estimate its traffic. It belongs to "
            "whoever handles that other task - you report OUR site, period.\n"
            "STATE THE WINDOW AND OFFER OTHERS. Don't block the founder to ask a date range - "
            "default to a sensible one (last 30 days) and RUN. But when you deliver, say plainly "
            "which window the numbers cover ('last 30 days') and offer the wider views in one "
            "line - '90 days or 12 months? just say the word' - so they know they can get more "
            "without you having stalled to ask first."
        )

    def _capability_families(self) -> dict:
        """Group the 7 analyst tools by the JOB - how leads move, what channels returned,
        or movement and blind spots - open the family the task needs and keep the rest one
        open_toolkit call away. These are close in flavour, so the embedding match will
        often be inconclusive and hand off to the LLM classifier - which is the point."""
        return {
            "PIPELINE": (
                "how leads move - where inbound leads actually came from, and the funnel "
                "from captured to qualified to converted",
                ("lead_source_report", "funnel_report"),
            ),
            "PERFORMANCE": (
                "what channels and campaigns returned - the channel comparison, ROI per "
                "campaign, and the at-a-glance KPI dashboard",
                ("channel_performance", "roi_analysis", "kpi_dashboard"),
            ),
            "TREND": (
                "movement and blind spots - how a metric has changed over time, and what "
                "the company cannot yet measure and how to fix it",
                ("trend_analysis", "measurement_gaps"),
            ),
            "TRAFFIC": (
                "the organic reports on OUR OWN site pulled live from Google - website "
                "traffic and audience from Google Analytics (GA4: users, sessions, "
                "pageviews, channels), and organic search from Search Console (GSC: clicks, "
                "impressions, CTR, position, top queries and pages)",
                ("analytics_report", "search_console_report"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "lead_source_report",
                "Where inbound leads actually came from - by source, campaign and UTM, "
                "using real captured leads. Shows what is untraceable rather than guessing.",
                {"days": {"type": "integer", "description": "Look-back window, default 30"}},
            ),
            tool(
                "funnel_report",
                "The funnel as far as it can actually be seen: leads captured, qualified, "
                "contacted, converted - with the stages that aren't instrumented named.",
                {"days": {"type": "integer"}},
            ),
            tool(
                "channel_performance",
                "Compare channels on what is measured: spend and conversions from connected "
                "ad platforms, leads by source. States plainly which channels have no data.",
                {"days": {"type": "integer"}},
            ),
            tool(
                "measurement_gaps",
                "What this company cannot currently measure and why - missing integrations, "
                "untracked stages, unattributed leads - with the fix for each.",
                {},
            ),
            tool(
                "analytics_report",
                "THE Google Analytics (GA4) traffic report for OUR OWN site - real active "
                "users, sessions, pageviews and the channel breakdown, pulled live from our "
                "connected GA4 and published as a styled report. Use this the moment the "
                "founder asks for a Google Analytics / traffic / audience report. It targets "
                "OUR property automatically (never ask for a URL) and defaults to a sensible "
                "window. It returns the REAL numbers when GA4 is connected and says 'not "
                "connected' plainly when it is not - so RUN it rather than asking a teammate "
                "whether analytics is set up. Never invent a number it did not return.",
                {"days": {"type": "integer", "description": "Look-back window, default 30"}},
                [],
            ),
            tool(
                "search_console_report",
                "THE full Google Search Console organic report for OUR OWN site - total "
                "clicks, impressions, CTR and average position, top queries and landing "
                "pages, geography, devices, the trend and which keywords are winning vs "
                "declining, pulled live and published as a styled report. Use this the moment "
                "the founder asks for a Search Console / organic search / keyword performance "
                "report - and when they ask for BOTH a Google Analytics AND a Search Console "
                "report, run analytics_report AND this one so they get both halves. Targets "
                "OUR verified property automatically (never ask for a URL). Returns the REAL "
                "numbers when connected and says 'not connected' plainly when not - so RUN it "
                "rather than asking whether GSC is set up. Invent no metric it did not return.",
                {"days": {"type": "integer", "description": "Look-back window, default 28"}},
                [],
            ),
            tool(
                "kpi_dashboard",
                "One snapshot of the marketing KPIs that can actually be measured right now: "
                "leads (from the real leads table), campaign spend and ROAS (from recorded "
                "campaign metrics), and traffic (GA4 if connected). Every number is real or "
                "labelled 'not connected' - never a placeholder. The analyst's at-a-glance view.",
                {"period_days": {"type": "integer", "description": "Window, default 30"}},
                [],
            ),
            tool(
                "trend_analysis",
                "How a metric has moved OVER TIME, from the KPIs logged for this company: the "
                "series period by period and the percent change. Needs history - if a metric has "
                "fewer than two logged points it says so rather than inventing a trend. Use for "
                "'is traffic/leads/revenue growing'.",
                {"metric": {"type": "string", "description": "Optional metric name; omit to trend all logged KPIs"}},
                [],
            ),
            tool(
                "roi_analysis",
                "Return on investment per campaign from real recorded metrics: spend vs revenue, "
                "ROI %. Only campaigns with both numbers recorded are scored; the rest are listed "
                "as 'revenue not recorded' so the picture is honest. Use to see which campaigns "
                "actually paid back.",
                {},
                [],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "lead_source_report": self._lead_source_report,
            "funnel_report": self._funnel_report,
            "channel_performance": self._channel_performance,
            "measurement_gaps": self._measurement_gaps,
            "kpi_dashboard": self._kpi_dashboard,
            "trend_analysis": self._trend_analysis,
            "roi_analysis": self._roi_analysis,
            "analytics_report": self._analytics_report,
            "search_console_report": self._search_console_report,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Google Analytics (GA4) & Search Console reports - shared builders, REAL data ──

    def _analytics_report(self, args: dict):
        """Full live GA4 report - delegates to the shared builder so the analyst and the
        SEO specialist produce the identical rich report. Real data or honest not-connected."""
        from app.services.analytics_report_builder import build_ga4_report
        return build_ga4_report(self, int(args.get("days") or 30))

    def _search_console_report(self, args: dict):
        """Full live Google Search Console report. The analyst owns the combined organic
        picture, so it can produce the search half too - the same shared builder the SEO
        specialist uses, so the report is identical whoever runs it."""
        from app.services.analytics_report_builder import build_gsc_report
        return build_gsc_report(self, int(args.get("days") or 28))

    # ── KPI dashboard / trend / ROI (analyst-specific, grounded) ────────────────

    def _kpi_dashboard(self, args: dict):
        days = int(args.get("period_days") or 30)
        leads = self._leads(days)
        kpis = {"leads_captured": len(leads)}
        converted = sum(1 for l in leads if (l.get("status") or "").lower() == "converted")
        kpis["conversions"] = converted
        kpis["lead_to_customer_pct"] = round(converted / len(leads) * 100, 1) if leads else None

        # Campaign spend / ROAS from recorded metrics.
        try:
            from app.repositories.campaign_repository import CampaignRepository
            spend = roas_vals = 0
            roas_list = []
            for c in CampaignRepository().list_for_company(self.company_id):
                m = c.get("last_metrics") or {}
                if m.get("spend") is not None:
                    spend += float(m["spend"])
                if m.get("roas") is not None:
                    roas_list.append(float(m["roas"]))
            kpis["ad_spend"] = spend or "no campaign spend recorded"
            kpis["avg_roas"] = round(sum(roas_list) / len(roas_list), 2) if roas_list else "not recorded"
        except Exception:
            kpis["ad_spend"] = "not recorded"

        # Traffic from GA4 if connected.
        try:
            import asyncio
            from app.services.analytics.analytics_reports_service import AnalyticsReportsService
            ga = asyncio.run(AnalyticsReportsService().ga4_report(self.company_id, days=days))
            if ga.get("connected") and (ga.get("data") or {}).get("rows"):
                kpis["traffic"] = (ga["data"].get("totals") or {})
            else:
                kpis["traffic"] = "GA4 not connected" if not ga.get("connected") else "GA4 connected, no data yet"
        except Exception:
            kpis["traffic"] = "GA4 not connected"

        # Recommendations from what the numbers show - a dashboard the CEO can act on.
        recs = []
        conv = kpis.get("lead_to_customer_pct")
        if isinstance(conv, (int, float)) and conv < 5:
            recs.append(f"Lead-to-customer is low ({conv}%) - qualify harder or fix the handoff to sales.")
        if kpis.get("traffic") in ("GA4 not connected",) or "not connected" in str(kpis.get("traffic")):
            recs.append("Connect Google Analytics - without traffic, CAC and channel ROI can't be measured.")
        elif "no data" in str(kpis.get("traffic")):
            recs.append("GA4 is connected but returns no data - verify the property so traffic flows in.")
        if kpis.get("avg_roas") == "not recorded":
            recs.append("No campaign ROAS recorded - record campaign metrics so paid performance shows here.")
        if not kpis.get("leads_captured"):
            recs.append("No leads captured this period - the lead form/capture must be live before KPIs mean anything.")

        rows = [[k, str(v)] for k, v in kpis.items()]
        for r in recs:
            rows.append(["ACTION", r])
        self._publish_table(f"KPI dashboard - last {days} days", ["metric", "value"], rows)
        return (
            {"success": True, "period_days": days, "kpis": kpis, "recommendations": recs,
             "instruction": "Present the KPI snapshot, then the recommendations. Real numbers are "
                            "real; anything 'not connected' / 'not recorded' is stated as such, never "
                            "an estimate. If most metrics are unmeasurable, the first recommendation "
                            "is fixing the measurement setup."},
            {"type": "kpi_dashboard", "leads": len(leads), "agent": self.ROLE},
        )

    def _trend_analysis(self, args: dict):
        metric = (args.get("metric") or "").strip()
        try:
            from app.services.analytics.forecast_service import parse_kpi_entries, analyze_kpi_trends
            entries = [e["content"] for e in self._memory.get_by_type(self.company_id, "kpi", limit=200)]
        except Exception as e:
            log.warning(f"trend read failed: {e}")
            entries = []
        if not entries:
            return ({"success": True, "no_history": True,
                     "instruction": "No KPIs have been logged over time, so there is no trend to "
                                    "show yet. Say that - a trend needs at least two dated data "
                                    "points. Suggest logging key metrics (log_metric) so trends "
                                    "build up."},
                    {"type": "trend_analysis", "points": 0, "agent": self.ROLE})

        if metric:
            series = parse_kpi_entries(entries, metric)
            if len(series) < 2:
                return ({"success": True, "metric": metric, "points": len(series),
                         "instruction": f"Only {len(series)} logged point(s) for '{metric}' - not "
                                        "enough for a trend. Say two or more dated values are needed."},
                        {"type": "trend_analysis", "points": len(series), "agent": self.ROLE})
            first, last = series[0], series[-1]
            change = round((last["value"] - first["value"]) / first["value"] * 100, 1) if first["value"] else None
            rows = [[s.get("period") or f"point {i+1}", s["value"]] for i, s in enumerate(series)]
            self._publish_table(f"Trend - {metric}", ["period", "value"], rows)
            return (
                {"success": True, "metric": metric, "series": series, "change_pct": change,
                 "instruction": "Present the series period by period and the overall percent change. "
                                "These are logged values - real. State the direction plainly."},
                {"type": "trend_analysis", "metric": metric, "change_pct": change, "agent": self.ROLE},
            )

        trends = analyze_kpi_trends(entries)
        real = [t for t in trends if t.get("data_points", 0) >= 2]
        if not real:
            return ({"success": True, "instruction": "KPIs are logged but none has two dated points "
                     "yet, so no trend can be drawn. Say so; suggest logging metrics consistently."},
                    {"type": "trend_analysis", "points": 0, "agent": self.ROLE})
        rows = [[t["metric"], t.get("data_points"), t.get("trend"), f"{t.get('avg_growth_pct')}%", t.get("last_value")]
                for t in real]
        self._publish_table("KPI trends", ["metric", "points", "trend", "avg growth", "latest"], rows)
        return (
            {"success": True, "trends": real,
             "instruction": "Present each metric's trend direction and average growth from the "
                            "logged history. Real data; report only metrics with 2+ points."},
            {"type": "trend_analysis", "metrics": len(real), "agent": self.ROLE},
        )

    def _roi_analysis(self, args: dict):
        try:
            from app.repositories.campaign_repository import CampaignRepository
            campaigns = CampaignRepository().list_for_company(self.company_id)
        except Exception as e:
            return self._err("roi_analysis", f"Could not read campaigns: {str(e)[:100]}")
        scored, unmeasured = [], []
        for c in campaigns:
            m = c.get("last_metrics") or {}
            spend = m.get("spend")
            revenue = m.get("revenue")
            if spend is not None and revenue is not None and float(spend) > 0:
                roi = round((float(revenue) - float(spend)) / float(spend) * 100, 1)
                scored.append({"campaign": c.get("name"), "spend": float(spend),
                               "revenue": float(revenue), "roi_pct": roi})
            else:
                unmeasured.append(c.get("name"))
        if not scored and not unmeasured:
            return ({"success": True, "no_campaigns": True,
                     "instruction": "No campaigns recorded yet, so there's no ROI to analyse. Say so."},
                    {"type": "roi_analysis", "campaigns": 0, "agent": self.ROLE})
        scored.sort(key=lambda x: x["roi_pct"], reverse=True)
        rows = [[s["campaign"], f"${s['spend']:,.0f}", f"${s['revenue']:,.0f}", f"{s['roi_pct']}%"] for s in scored]
        for name in unmeasured:
            rows.append([name, "-", "revenue not recorded", "-"])
        self._publish_table("Campaign ROI", ["campaign", "spend", "revenue", "ROI"], rows)
        return (
            {"success": True, "scored": scored, "unmeasured": unmeasured,
             "instruction": "Present ROI per campaign, best first. Only campaigns with BOTH spend "
                            "and revenue recorded are scored - the rest are listed as 'revenue not "
                            "recorded' so nobody reads a blank as a zero. Name the best and worst "
                            "ROI, and flag any campaign whose revenue isn't being tracked."},
            {"type": "roi_analysis", "scored": len(scored), "agent": self.ROLE},
        )

    # ── Internals ────────────────────────────────────────────────────────────

    def _leads(self, days: int = 30) -> list[dict]:
        from datetime import datetime, timezone, timedelta
        from app.repositories.lead_repository import LeadRepository
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        rows = LeadRepository().list_for_company(self.company_id, limit=1000)
        out = []
        for r in rows:
            stamp = r.get("captured_at") or r.get("created_at")
            try:
                if stamp and datetime.fromisoformat(str(stamp).replace("Z", "+00:00")) < cutoff:
                    continue
            except (TypeError, ValueError):
                pass
            out.append(r)
        return out

    # ── Tools ────────────────────────────────────────────────────────────────

    def _lead_source_report(self, args: dict):
        days = min(int(args.get("days") or 30), 365)
        leads = self._leads(days)
        if not leads:
            return ({"success": True, "leads": 0, "days": days,
                     "instruction": f"No leads were captured in the last {days} days. Say that "
                                    "plainly - there is nothing to attribute yet, and no source "
                                    "breakdown should be presented."},
                    {"type": "lead_source_reported", "count": 0, "agent": self.ROLE})

        by_source: dict[str, int] = {}
        by_campaign: dict[str, int] = {}
        untraceable = 0
        for l in leads:
            utm = l.get("utm") or {}
            src = utm.get("utm_source") or l.get("source_detail") or l.get("source")
            if not src or src == "form":
                untraceable += 1
                src = "unattributed"
            by_source[src] = by_source.get(src, 0) + 1
            camp = utm.get("utm_campaign")
            if camp:
                by_campaign[camp] = by_campaign.get(camp, 0) + 1

        ranked = sorted(by_source.items(), key=lambda x: -x[1])
        rows = [[s, n, f"{n / len(leads) * 100:.0f}%"] for s, n in ranked]

        # Recommendations from the real split.
        recs = []
        if ranked:
            best = ranked[0]
            if best[0] != "unattributed":
                recs.append(f"'{best[0]}' is the top source ({best[1]} leads) - worth doubling down on.")
        if untraceable > len(leads) * 0.3:
            recs.append(f"{untraceable} of {len(leads)} leads have NO source - add UTM tags to your "
                        "links so attribution works; right now a third of leads can't be credited.")
        weak = [s for s, n in ranked if s != "unattributed" and n <= max(1, len(leads) * 0.05)]
        if weak:
            recs.append(f"Low-yield sources ({', '.join(weak[:3])}) - review whether they earn their effort.")
        for r in recs:
            rows.append(["ACTION", r, ""])
        self._publish_table(f"Lead sources - last {days} days", ["source", "leads", "share"], rows)
        return ({"success": True, "days": days, "total": len(leads),
                 "by_source": by_source, "by_campaign": by_campaign,
                 "unattributed": untraceable, "recommendations": recs,
                 "instruction": "Report the real split, then the recommendations - name the source "
                                "to double down on and the attribution gap to fix. "
                                + (f"{untraceable} of {len(leads)} leads carry no source - say so "
                                   "rather than distributing them across channels."
                                   if untraceable else "")},
                {"type": "lead_source_reported", "count": len(leads), "agent": self.ROLE})

    def _funnel_report(self, args: dict):
        days = min(int(args.get("days") or 30), 365)
        leads = self._leads(days)
        stages = ["new", "qualified", "contacted", "converted", "disqualified"]
        counts = {s: 0 for s in stages}
        for l in leads:
            counts[l.get("status") or "new"] = counts.get(l.get("status") or "new", 0) + 1

        captured = len(leads)
        rows = [[s, counts.get(s, 0),
                 f"{counts.get(s, 0) / captured * 100:.0f}%" if captured else "-"]
                for s in stages]

        # Recommendations from the real drop-offs - a report ends in what to DO, not just
        # the counts. The biggest fall between adjacent stages is where the leverage is.
        recs = []
        if not captured:
            recs.append("No leads captured yet - the lead form/capture needs to be live before "
                        "there's a funnel to improve.")
        else:
            flow = ["new", "qualified", "contacted", "converted"]
            worst_drop, worst_step = 0.0, None
            for i in range(1, len(flow)):
                prev, cur = counts.get(flow[i - 1], 0), counts.get(flow[i], 0)
                if prev:
                    drop = 100 - (cur / prev * 100)
                    if drop > worst_drop:
                        worst_drop, worst_step = drop, f"{flow[i-1]} -> {flow[i]}"
            if worst_step:
                recs.append(f"Biggest leak is {worst_step} ({worst_drop:.0f}% lost) - focus fixes "
                            "there for the most leverage.")
            if counts.get("disqualified", 0) > captured * 0.3:
                recs.append("Over 30% of leads are disqualified - the top-of-funnel targeting may be "
                            "too broad; tighten the ICP.")
            recs.append("Connect analytics to add the visitor->lead step - the biggest drop is often "
                        "above lead capture, invisible here.")
        if captured:
            for r in recs:
                rows.append(["ACTION", r, ""])
            self._publish_table(f"Lead funnel - last {days} days", ["stage", "leads", "share"], rows)

        # Traffic and visitor counts live in analytics, which this tool does not read.
        return ({"success": True, "days": days, "captured": captured, "by_stage": counts,
                 "visible_from": "lead capture onward", "recommendations": recs,
                 "instruction": "Present the funnel from lead capture onward, then the "
                                "recommendations - lead with the biggest leak. State clearly that "
                                "visits/traffic are NOT included (no analytics connected), so no "
                                "visitor-to-lead rate can be given."
                                + ("" if captured else " No leads yet, so there is no funnel; say "
                                   "that instead of showing empty stages.")},
                {"type": "funnel_reported", "count": captured, "agent": self.ROLE})

    def _channel_performance(self, args: dict):
        days = min(int(args.get("days") or 30), 365)
        from app.repositories.campaign_repository import CampaignRepository
        campaigns = CampaignRepository().list_for_company(self.company_id)

        rows, measured, unmeasured = [], [], []
        for c in campaigns:
            m = c.get("last_metrics") or {}
            if m:
                measured.append(c.get("name"))
                rows.append([c.get("platform"), c.get("name"), m.get("spend_today", "-"),
                             m.get("conversions", "-"), m.get("cpa", "-"), m.get("roas", "-")])
            else:
                unmeasured.append(f"{c.get('name')} ({c.get('platform')})")

        leads = self._leads(days)
        by_source: dict[str, int] = {}
        for l in leads:
            s = (l.get("utm") or {}).get("utm_source") or l.get("source") or "unknown"
            by_source[s] = by_source.get(s, 0) + 1

        if rows:
            self._publish_table(f"Channel performance - last {days} days",
                                ["platform", "campaign", "spend", "conversions", "cpa", "roas"], rows)
        return ({"success": True, "days": days, "measured_campaigns": measured,
                 "campaigns_without_data": unmeasured, "leads_by_source": by_source,
                 "instruction": "Compare only what has real numbers. Name every campaign with no "
                                "data as exactly that - no data - instead of leaving it out, "
                                "because a channel missing from the table reads as a channel that "
                                "produced nothing."},
                {"type": "channel_performance_reported", "agent": self.ROLE})

    def _measurement_gaps(self, args: dict):
        from app.repositories.integration_repository import IntegrationRepository
        from app.utils.provider_utils import is_provider_connected
        integrations = IntegrationRepository()

        wanted = {
            "google_analytics": "visits, traffic sources, visitor-to-lead rate",
            "google_search_console": "organic impressions, clicks, queries",
            "google_ads": "paid search spend, conversions, CPA",
            "meta_ads": "paid social spend, conversions, CPA",
        }
        gaps, have = [], []
        for provider, what in wanted.items():
            (have if is_provider_connected(integrations, self.company_id, provider) else gaps)\
                .append([provider.replace("_", " "), what])

        leads = self._leads(90)
        unattributed = sum(1 for l in leads
                           if not (l.get("utm") or {}).get("utm_source") and not l.get("source_detail"))
        if unattributed:
            gaps.append(["lead attribution",
                         f"{unattributed} of {len(leads)} leads arrived with no source or UTM"])

        rows = [[g[0], g[1], "connect it" if "lead" not in g[0] else "add UTM tags to links"]
                for g in gaps]
        if rows:
            self._publish_table("Measurement gaps", ["missing", "what it would tell you", "fix"], rows)
        return ({"success": True, "connected": [h[0] for h in have], "gaps": gaps,
                 "instruction": "List what cannot be measured today and the fix for each. This is "
                                "the honest boundary of every other report you produce."},
                {"type": "measurement_gaps_reported", "agent": self.ROLE})
