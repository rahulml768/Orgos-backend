"""Noa - Marketing Analyst.

Answers the question every other marketing agent creates and none of them can settle:
what actually worked. Reads real captured leads, real campaign metrics and real
analytics - and where a number was never measured, says so instead of estimating it.

The research analyst studies the market. This one studies our own results.
"""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class MarketingAnalyst(ContentBaseAgent):

    ROLE = "marketing_analyst"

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
            "assigning all of them somewhere so the table looks complete."
        )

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
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "lead_source_report": self._lead_source_report,
            "funnel_report": self._funnel_report,
            "channel_performance": self._channel_performance,
            "measurement_gaps": self._measurement_gaps,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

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

        rows = sorted(([s, n, f"{n / len(leads) * 100:.0f}%"] for s, n in by_source.items()),
                      key=lambda r: -r[1])
        self._publish_table(f"Lead sources - last {days} days",
                            ["source", "leads", "share"], rows)
        return ({"success": True, "days": days, "total": len(leads),
                 "by_source": by_source, "by_campaign": by_campaign,
                 "unattributed": untraceable,
                 "instruction": "Report the real split. "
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
        if captured:
            self._publish_table(f"Lead funnel - last {days} days",
                                ["stage", "leads", "share"], rows)

        # Traffic and visitor counts live in analytics, which this tool does not read.
        # Presenting a funnel that starts at "lead" as if it started at "visitor" would
        # overstate conversion enormously, so the missing top is stated, not implied.
        return ({"success": True, "days": days, "captured": captured, "by_stage": counts,
                 "visible_from": "lead capture onward",
                 "instruction": "Present the funnel from lead capture onward. State clearly "
                                "that visits and traffic are NOT included here - without "
                                "analytics connected, no visitor-to-lead rate can be given."
                                + ("" if captured else " No leads yet, so there is no funnel to "
                                   "show; say that instead of showing empty stages.")},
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
