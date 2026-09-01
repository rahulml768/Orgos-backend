"""Shared builders for the live Google Analytics (GA4) and Search Console (GSC)
reports, so any agent that owns the job produces the SAME rich, styled, real-data
report. Kept out of the agents themselves because two roles legitimately produce
them: the marketing analyst (who owns traffic/analytics) and, when the founder asks
for a combined organic report, the same analyst covering both halves - as well as
the SEO specialist for the search half.

Every figure comes straight from the connected property. Nothing is invented: an
unconnected source is stated plainly, a brand-new domain with no impressions is
stated plainly, and anything the API does not return (revenue with no ecommerce,
index-coverage internals) is shown as 'not tracked', never filled with a number.

Each function takes the calling `agent` and uses agent.company_id, agent.ROLE,
agent._publish_report(title, spec) and agent._err(name, msg) - the surface every
EmployeeAgent already exposes.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from app.core.logger import get_logger

log = get_logger(__name__)


def _n(x) -> int:
    try:
        return int(float(x or 0))
    except Exception:
        return 0


def _dur(secs) -> str:
    try:
        s = int(float(secs or 0))
    except Exception:
        return "0s"
    return f"{s // 60}m {s % 60}s" if s >= 60 else f"{s}s"


def _ga_date(d: str) -> str:
    try:
        return datetime.strptime(str(d), "%Y%m%d").strftime("%d %b")
    except Exception:
        return str(d)


def _gsc_date(d: str) -> str:
    try:
        return datetime.strptime(str(d), "%Y-%m-%d").strftime("%d %b")
    except Exception:
        return str(d)


def _rows(res: dict) -> list:
    """Rows out of a report result, only when it actually resolved with data."""
    if not res or isinstance(res, Exception) or not res.get("connected") or res.get("failure"):
        return []
    return (res.get("data") or {}).get("rows") or []


# ── Google Analytics 4 ─────────────────────────────────────────────────────────

def build_ga4_report(agent, days: int = 30):
    """Full live GA4 report - executive KPIs, sessions trend, traffic sources, top
    pages, geography, devices, new-vs-returning, top events. Real data or an honest
    not-connected / no-data path."""
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    svc = AnalyticsReportsService()
    cid = agent.company_id

    async def gather():
        calls = {
            "totals": svc.ga4_report(cid, days=days, dimensions=[],
                metrics=["activeUsers", "newUsers", "sessions", "screenPageViews",
                         "engagementRate", "bounceRate", "averageSessionDuration",
                         "conversions", "totalRevenue"]),
            "trend": svc.ga4_report(cid, days=days, dimensions=["date"],
                metrics=["sessions", "activeUsers"]),
            "channels": svc.ga4_report(cid, days=days,
                dimensions=["sessionDefaultChannelGroup"], metrics=["sessions"]),
            "pages": svc.ga4_report(cid, days=days, dimensions=["landingPage"],
                metrics=["sessions", "activeUsers"]),
            "countries": svc.ga4_report(cid, days=days, dimensions=["country"],
                metrics=["sessions"]),
            "devices": svc.ga4_report(cid, days=days, dimensions=["deviceCategory"],
                metrics=["sessions"]),
            "nvr": svc.ga4_report(cid, days=days, dimensions=["newVsReturning"],
                metrics=["activeUsers"]),
            "events": svc.ga4_report(cid, days=days, dimensions=["eventName"],
                metrics=["eventCount"]),
            "funnel": svc.ga4_funnel(cid, days=days),
        }
        out = await asyncio.gather(*calls.values(), return_exceptions=True)
        return dict(zip(calls.keys(), out))

    try:
        R = asyncio.run(gather())
    except Exception as e:
        return agent._err("analytics_report", f"GA4 read failed: {str(e)[:120]}")

    totals_res = R.get("totals")
    if isinstance(totals_res, Exception) or not (totals_res or {}).get("connected"):
        return (
            {"connected": False, "provider": "google_analytics",
             "instruction": (
                 "Google Analytics (GA4) is NOT connected. Say that in ONE short line and point "
                 "at the Connect card - never ask for account emails, property/view IDs, "
                 "service-account keys, or auth methods. Invent NO traffic numbers."
             )},
            {"type": "connect_tool_suggestion", "provider": "google_analytics",
             "reason": "Connect Google Analytics to pull the real traffic report",
             "agent": agent.ROLE},
        )
    if totals_res.get("failure"):
        return (
            {"connected": True, "resolved": False, "error": totals_res.get("error"),
             "instruction": "GA4 is connected but the report could not resolve - relay the exact "
                            "reason above, invent no numbers."},
            {"type": "analytics_report", "connected": True, "resolved": False, "agent": agent.ROLE},
        )

    prop = totals_res.get("property") or "our property"
    tdata = totals_res.get("data") or {}
    trow = (tdata.get("rows") or [{}])[0] if tdata.get("rows") else (tdata.get("totals") or {})

    users = _n(trow.get("activeUsers"))
    new_users = _n(trow.get("newUsers"))
    sessions = _n(trow.get("sessions"))
    views = _n(trow.get("screenPageViews"))
    eng_rate = round(float(trow.get("engagementRate") or 0) * 100, 1)
    bounce = round(float(trow.get("bounceRate") or 0) * 100, 1)
    avg_dur = _dur(trow.get("averageSessionDuration"))
    conversions = _n(trow.get("conversions"))
    revenue = round(float(trow.get("totalRevenue") or 0), 2)
    returning = max(users - new_users, 0)

    if users == 0 and sessions == 0:
        return (
            {"connected": True, "no_data": True, "property": prop,
             "instruction": "GA4 IS connected but recorded no traffic in this window. State that "
                            "honestly - connected, no traffic yet - never a fabricated number."},
            {"type": "analytics_report", "connected": True, "rows": 0, "agent": agent.ROLE},
        )

    def pie(res, dim, metric="sessions", top=8, label_fallback="Unassigned"):
        rows = [{"label": r.get(dim) or label_fallback, "value": _n(r.get(metric))}
                for r in _rows(res)]
        rows = [r for r in rows if r["value"] > 0]
        rows.sort(key=lambda r: r["value"], reverse=True)
        return rows[:top]

    channels = pie(R.get("channels"), "sessionDefaultChannelGroup")
    countries = pie(R.get("countries"), "country")
    devices = pie(R.get("devices"), "deviceCategory")
    nvr = pie(R.get("nvr"), "newVsReturning", metric="activeUsers", label_fallback="unknown")
    events = pie(R.get("events"), "eventName", metric="eventCount", top=10)
    pages = [{"label": r.get("landingPage") or "/", "s": _n(r.get("sessions")),
              "u": _n(r.get("activeUsers"))} for r in _rows(R.get("pages"))]
    pages = [p for p in pages if p["s"] > 0]
    pages.sort(key=lambda p: p["s"], reverse=True)
    pages = pages[:10]
    trend_bars = [{"label": _ga_date(r.get("date")), "value": _n(r.get("sessions"))}
                  for r in _rows(R.get("trend"))]

    summary = [
        f"{users:,} active users ({new_users:,} new, {returning:,} returning) drove "
        f"{sessions:,} sessions and {views:,} pageviews in the last {days} days.",
        f"Engagement rate {eng_rate}% · bounce rate {bounce}% · avg. session {avg_dur}.",
    ]
    if channels:
        summary.append(f"Top channel: {channels[0]['label']} ({channels[0]['value']:,} sessions).")

    sections = [
        {"icon": "\U0001F4CA", "heading": "Executive summary", "status": "info", "items": [
            {"label": "Active users", "detail": f"{users:,}", "status": "info"},
            {"label": "New users", "detail": f"{new_users:,}", "status": "info"},
            {"label": "Sessions", "detail": f"{sessions:,}", "status": "info"},
            {"label": "Pageviews", "detail": f"{views:,}", "status": "info"},
            {"label": "Engagement rate", "detail": f"{eng_rate}%", "status": "info"},
            {"label": "Bounce rate", "detail": f"{bounce}%", "status": "info"},
            {"label": "Avg. session duration", "detail": avg_dur, "status": "info"},
            {"label": "Conversions", "detail": f"{conversions:,}", "status": "info"},
            {"label": "Revenue", "detail": (f"${revenue:,.2f}" if revenue else "$0 (no ecommerce tracked)"),
             "status": "info"},
        ]},
    ]
    if trend_bars:
        sections.append({"icon": "\U0001F4C8", "heading": f"Sessions trend - last {days} days",
                         "chart": {"type": "bar", "data": trend_bars, "unit": ""}})
    if channels:
        sections.append({"icon": "\U0001F310", "heading": "Traffic sources",
                         "chart": {"type": "pie", "data": channels},
                         "table": {"headers": ["Channel", "Sessions"],
                                   "rows": [[c["label"], f"{c['value']:,}"] for c in channels]}})
    if pages:
        sections.append({"icon": "\U0001F4C4", "heading": "Top landing pages",
                         "table": {"headers": ["Page", "Sessions", "Users"],
                                   "rows": [[p["label"], f"{p['s']:,}", f"{p['u']:,}"] for p in pages]}})
    if countries:
        sections.append({"icon": "\U0001F5FA", "heading": "Top countries",
                         "chart": {"type": "pie", "data": countries},
                         "table": {"headers": ["Country", "Sessions"],
                                   "rows": [[c["label"], f"{c['value']:,}"] for c in countries]}})
    if devices:
        sections.append({"icon": "\U0001F4F1", "heading": "Devices",
                         "chart": {"type": "pie", "data": devices}})
    if nvr:
        sections.append({"icon": "\U0001F465", "heading": "New vs returning users",
                         "chart": {"type": "pie", "data": nvr}})
    if events:
        sections.append({"icon": "⚡", "heading": "Top events",
                         "table": {"headers": ["Event", "Count"],
                                   "rows": [[e["label"], f"{e['value']:,}"] for e in events]}})
    # Engagement funnel - from the same GA4 property (runFunnelReport), auto-collected events.
    fres = R.get("funnel")
    fsteps = [{"label": s.get("step"), "value": _n(s.get("users"))}
              for s in ((fres.get("data") or {}).get("steps") or [])] \
        if (fres and not isinstance(fres, Exception) and fres.get("connected") and not fres.get("failure")) else []
    if fsteps and any(f["value"] > 0 for f in fsteps):
        start = fsteps[0]["value"] or 1
        frows = [[f["label"], f"{f['value']:,}", f"{round(f['value'] / start * 100)}%"] for f in fsteps]
        sections.append({
            "icon": "\U0001F53B", "heading": "Engagement funnel",
            "note": "How users progress through the session - each step's users and % who reach it "
                    "from the start (auto-collected events; define custom steps for a conversion funnel).",
            "chart": {"type": "bar", "data": fsteps, "unit": ""},
            "table": {"headers": ["Step", "Users", "% of start"], "rows": frows},
        })
    sections.append({
        "icon": "\U0001F512", "heading": "Not tracked yet", "status": "info",
        "note": "These need a data source we haven't connected - shown honestly rather than estimated.",
        "items": [
            {"label": "Revenue / MRR / ARR", "status": "info",
             "detail": "No billing or ecommerce source connected - connect Stripe / GA4 ecommerce to populate."},
            {"label": "Realtime, retention & cohorts", "status": "info",
             "detail": "Not in this snapshot - can be added from the GA4 Realtime & cohort APIs."},
        ],
    })

    spec = {
        "title": "Google Analytics 4 report",
        "subtitle": f"Live GA4 · {prop} · last {days} days",
        "stats": [
            {"label": "Users", "value": f"{users:,}"},
            {"label": "Sessions", "value": f"{sessions:,}"},
            {"label": "Pageviews", "value": f"{views:,}"},
            {"label": "Engagement", "value": f"{eng_rate}%"},
        ],
        "summary": summary,
        "sections": sections,
        "footer": "Live Google Analytics 4 data · Zavorik AI",
    }
    agent._publish_report("Google Analytics 4 report", spec)

    return (
        {"connected": True, "property": prop, "window_days": days,
         "totals": {"active_users": users, "new_users": new_users, "sessions": sessions,
                    "pageviews": views, "engagement_rate_pct": eng_rate, "bounce_rate_pct": bounce,
                    "avg_session": avg_dur, "conversions": conversions, "revenue": revenue},
         "top_channels": channels, "top_countries": countries, "devices": devices,
         "instruction": "Present the REAL GA4 numbers above and reference the published report "
                        "(it has the full breakdown + a Download PDF button). Every figure is "
                        "measured - state it plainly. Do NOT add any metric GA4 did not return. "
                        "These figures are OUR OWN connected property (" + str(prop) + "). If the "
                        "task also named a DIFFERENT website, that was for a separate SEO audit "
                        "only - NEVER attribute this traffic to that other site and NEVER say "
                        "analytics is 'not connected' for it; this report is about our own site "
                        "and the data is right here."},
        {"type": "analytics_report", "connected": True, "sessions": sessions, "agent": agent.ROLE},
    )


# ── Google Search Console ──────────────────────────────────────────────────────

def build_gsc_report(agent, days: int = 28):
    """Full live GSC organic report - clicks, impressions, CTR, average position, top
    queries and pages, geography, devices, search appearance, the trend, and winning
    vs declining keywords. Real data or an honest not-connected / new-domain path."""
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService
    svc = AnalyticsReportsService()
    cid = agent.company_id

    async def gather():
        calls = {
            "totals": svc.search_console_report(cid, days=days, dimensions=[], row_limit=1),
            "queries": svc.search_console_report(cid, days=days, dimensions=["query"], row_limit=25),
            "pages": svc.search_console_report(cid, days=days, dimensions=["page"], row_limit=15),
            "countries": svc.search_console_report(cid, days=days, dimensions=["country"], row_limit=10),
            "devices": svc.search_console_report(cid, days=days, dimensions=["device"], row_limit=5),
            "appearance": svc.search_console_report(cid, days=days, dimensions=["searchAppearance"], row_limit=10),
            "trend": svc.search_console_report(cid, days=days, dimensions=["date"], row_limit=days + 2),
            "cur_q": svc.search_console_report(cid, days=days, dimensions=["query"], row_limit=250),
            "prev_q": svc.search_console_report(cid, days=days, dimensions=["query"], row_limit=250, offset_days=days),
        }
        out = await asyncio.gather(*calls.values(), return_exceptions=True)
        return dict(zip(calls.keys(), out))

    try:
        R = asyncio.run(gather())
    except Exception as e:
        return agent._err("search_console_report", f"GSC read failed: {str(e)[:120]}")

    totals_res = R.get("totals")
    if isinstance(totals_res, Exception) or not (totals_res or {}).get("connected"):
        return (
            {"connected": False, "provider": "google_search_console",
             "instruction": (
                 "Google Search Console is NOT connected. Say that in ONE short line and point "
                 "at the Connect card - never ask for verification codes, site URLs, or "
                 "admin-panel steps. Invent NO search numbers."
             )},
            {"type": "connect_tool_suggestion", "provider": "google_search_console",
             "reason": "Connect Google Search Console to pull the real organic search report",
             "agent": agent.ROLE},
        )
    if totals_res.get("failure"):
        return (
            {"connected": True, "resolved": False, "error": totals_res.get("error"),
             "instruction": "GSC is connected but could not resolve - relay the exact reason "
                            "above (e.g. no verified site), invent no numbers."},
            {"type": "search_console_report", "connected": True, "resolved": False, "agent": agent.ROLE},
        )

    site = totals_res.get("site") or "our site"
    trow = (_rows(R.get("totals")) or [{}])[0]
    clicks = _n(trow.get("clicks"))
    impressions = _n(trow.get("impressions"))
    ctr = round(float(trow.get("ctr") or 0) * 100, 2)
    position = round(float(trow.get("position") or 0), 1)

    if impressions == 0 and clicks == 0:
        # Still publish a report so the founder gets a Search Console deliverable (not a
        # silent "pending"), honestly showing the connected-but-no-data state.
        agent._publish_report("Google Search Console report", {
            "title": "Google Search Console report",
            "subtitle": f"Live GSC · {site} · last {days} days",
            "stats": [{"label": "Clicks", "value": "0"}, {"label": "Impressions", "value": "0"},
                      {"label": "CTR", "value": "0%"}, {"label": "Avg position", "value": "—"}],
            "summary": [f"Search Console is connected for {site}, but it recorded 0 impressions "
                        f"and 0 clicks in the last {days} days.",
                        "This is normal for a brand-new or newly-verified domain Google hasn't "
                        "started showing in search yet - data appears over the coming days/weeks."],
            "sections": [{"icon": "\U0001F50D", "heading": "No search activity yet", "status": "info",
                          "items": [{"label": "Impressions", "detail": "0", "status": "info"},
                                    {"label": "Clicks", "detail": "0", "status": "info"}],
                          "note": "As pages get indexed and shown, clicks, impressions, CTR, "
                                  "average position and top queries will start populating here."}],
            "footer": "Live Google Search Console data · Zavorik AI",
        })
        return (
            {"connected": True, "no_data": True, "site": site, "window_days": days,
             "instruction": "Search Console IS connected (site: " + str(site) + ") but recorded "
                            "ZERO impressions and clicks in this window - typical for a brand-new "
                            "or newly-verified domain that Google has not started showing in search "
                            "yet. State this honestly: connected, no search data yet, and it will "
                            "populate over the coming days/weeks as pages get indexed and shown. "
                            "Invent NO keyword, click or impression numbers."},
            {"type": "search_console_report", "connected": True, "rows": 0, "agent": agent.ROLE},
        )

    def pos_map(key):
        m = {}
        for r in _rows(R.get(key)):
            q = r.get("query")
            if q and (r.get("impressions") or 0) > 0:
                m[q] = {"pos": float(r.get("position") or 0), "clicks": _n(r.get("clicks"))}
        return m

    cur, prev = pos_map("cur_q"), pos_map("prev_q")
    winning, declining = [], []
    for q, c in cur.items():
        p = prev.get(q)
        if not p or not p["pos"] or not c["pos"]:
            continue
        delta = round(p["pos"] - c["pos"], 1)  # +ve = moved up
        if delta >= 1:
            winning.append([q, f"{round(p['pos'])} → {round(c['pos'])}", f"+{delta}"])
        elif delta <= -1:
            declining.append([q, f"{round(p['pos'])} → {round(c['pos'])}", f"{delta}"])
    winning.sort(key=lambda r: float(r[2]), reverse=True)
    declining.sort(key=lambda r: float(r[2]))

    def cprows(key, label_dim, top):
        out = []
        for r in _rows(R.get(key)):
            out.append({
                "label": r.get(label_dim) or "—",
                "clicks": _n(r.get("clicks")), "impr": _n(r.get("impressions")),
                "ctr": round(float(r.get("ctr") or 0) * 100, 1),
                "pos": round(float(r.get("position") or 0), 1),
            })
        out = [o for o in out if o["impr"] > 0]
        out.sort(key=lambda o: o["clicks"], reverse=True)
        return out[:top]

    queries = cprows("queries", "query", 20)
    pages = cprows("pages", "page", 12)
    countries = cprows("countries", "country", 8)
    devices = cprows("devices", "device", 5)
    appearance = cprows("appearance", "searchAppearance", 8)
    trend_bars = [{"label": _gsc_date(r.get("date")), "value": _n(r.get("clicks"))}
                  for r in _rows(R.get("trend"))]

    summary = [
        f"{clicks:,} clicks from {impressions:,} impressions (CTR {ctr}%) at an average "
        f"position of {position} over the last {days} days.",
        f"Property: {site}.",
    ]
    if queries:
        summary.append(f"Top query: “{queries[0]['label']}” "
                       f"({queries[0]['clicks']:,} clicks, pos {queries[0]['pos']}).")

    sections = [
        {"icon": "\U0001F50D", "heading": "Executive summary", "status": "info", "items": [
            {"label": "Total clicks", "detail": f"{clicks:,}", "status": "info"},
            {"label": "Total impressions", "detail": f"{impressions:,}", "status": "info"},
            {"label": "Average CTR", "detail": f"{ctr}%", "status": "info"},
            {"label": "Average position", "detail": f"{position}", "status": "info"},
        ]},
    ]
    if trend_bars:
        sections.append({"icon": "\U0001F4C8", "heading": f"Clicks trend - last {days} days",
                         "chart": {"type": "bar", "data": trend_bars, "unit": ""}})
    if queries:
        sections.append({"icon": "\U0001F5DD", "heading": "Top search queries",
                         "table": {"headers": ["Query", "Clicks", "Impressions", "CTR", "Position"],
                                   "rows": [[q["label"], f"{q['clicks']:,}", f"{q['impr']:,}",
                                             f"{q['ctr']}%", f"{q['pos']}"] for q in queries]}})
    if winning:
        sections.append({"icon": "\U0001F4C8", "heading": "Winning keywords (moved up)",
                         "status": "pass",
                         "table": {"headers": ["Query", "Position", "Change"], "rows": winning[:10]}})
    if declining:
        sections.append({"icon": "\U0001F4C9", "heading": "Declining keywords (need attention)",
                         "status": "warning",
                         "table": {"headers": ["Query", "Position", "Change"], "rows": declining[:10]}})
    if pages:
        sections.append({"icon": "\U0001F4C4", "heading": "Top landing pages",
                         "table": {"headers": ["Page", "Clicks", "Impressions", "CTR", "Position"],
                                   "rows": [[p["label"], f"{p['clicks']:,}", f"{p['impr']:,}",
                                             f"{p['ctr']}%", f"{p['pos']}"] for p in pages]}})
    if countries:
        sections.append({"icon": "\U0001F5FA", "heading": "Top countries",
                         "chart": {"type": "pie", "data": [{"label": c["label"], "value": c["clicks"]}
                                                           for c in countries if c["clicks"] > 0]},
                         "table": {"headers": ["Country", "Clicks", "Impressions"],
                                   "rows": [[c["label"], f"{c['clicks']:,}", f"{c['impr']:,}"] for c in countries]}})
    if devices:
        sections.append({"icon": "\U0001F4F1", "heading": "Devices",
                         "chart": {"type": "pie", "data": [{"label": d["label"], "value": d["clicks"]}
                                                           for d in devices if d["clicks"] > 0]}})
    if appearance:
        sections.append({"icon": "✨", "heading": "Search appearance",
                         "table": {"headers": ["Type", "Clicks", "Impressions", "CTR"],
                                   "rows": [[a["label"], f"{a['clicks']:,}", f"{a['impr']:,}",
                                             f"{a['ctr']}%"] for a in appearance]}})
    sections.append({
        "icon": "\U0001F512", "heading": "Not in this report", "status": "info",
        "note": "Search Analytics doesn't expose these - shown honestly rather than estimated.",
        "items": [
            {"label": "Index coverage, crawl stats & manual actions", "status": "info",
             "detail": "Need the URL Inspection API / the Coverage & Crawl reports - not part of the "
                       "Search Analytics data this report reads."},
            {"label": "Core Web Vitals", "status": "info",
             "detail": "Measured live in the SEO site audit (site_audit) from PageSpeed, not here."},
        ],
    })

    spec = {
        "title": "Google Search Console report",
        "subtitle": f"Live GSC · {site} · last {days} days",
        "stats": [
            {"label": "Clicks", "value": f"{clicks:,}"},
            {"label": "Impressions", "value": f"{impressions:,}"},
            {"label": "CTR", "value": f"{ctr}%"},
            {"label": "Avg position", "value": f"{position}"},
        ],
        "summary": summary,
        "sections": sections,
        "footer": "Live Google Search Console data · Zavorik AI",
    }
    agent._publish_report("Google Search Console report", spec)

    return (
        {"connected": True, "site": site, "window_days": days,
         "totals": {"clicks": clicks, "impressions": impressions, "ctr_pct": ctr, "avg_position": position},
         "top_queries": queries[:10], "winning": winning[:10], "declining": declining[:10],
         "instruction": "Present the REAL Search Console numbers above and reference the published "
                        "report (full breakdown + a Download PDF button). Every figure is measured - "
                        "state it plainly. Do NOT add any metric GSC did not return. These figures "
                        "are OUR OWN verified property (" + str(site) + "). If the task also named a "
                        "DIFFERENT website, that was for a separate SEO audit only - NEVER attribute "
                        "this search data to that other site and NEVER say Search Console is 'not "
                        "connected' for it; this report is about our own site and the data is here."},
        {"type": "search_console_report", "connected": True, "clicks": clicks, "agent": agent.ROLE},
    )
