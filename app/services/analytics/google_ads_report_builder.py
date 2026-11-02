"""Google Ads report builders - styled HTML + Excel for each PPC report type.

Mirrors analytics_report_builder.py: the agent owns the tool call; this module owns
structure. Every report_type has a DIFFERENT section layout (not one table renamed
eight ways). Figures come only from GoogleAdsApiService - unconnected / empty windows
are stated plainly.

Deliverables:
  - HTML via agent._publish_report (Download PDF = browser print)
  - Excel via agent._publish_table (openable in Google Sheets)
"""

from __future__ import annotations

import asyncio
import re
from contextvars import ContextVar
from urllib.parse import urlsplit

from app.core.logger import get_logger
from app.core.money import money
from app.services.analytics.ads_platform_service import _run_async

log = get_logger(__name__)

REPORT_TYPES = (
    "performance",
    "campaigns",
    "keywords",
    "search_terms",
    "ads",
    "budget",
    "conversions",
    "account_health",
    # Both added because the account itself asked for them: three of the eight above
    # return zero rows on a Performance Max account and always will, and nothing here
    # could answer "what did my agents change in my ad account".
    "asset_groups",
    "changes",
)

_DEFAULT_DAYS = {
    "performance": 7,
    "campaigns": 7,
    "keywords": 30,
    "search_terms": 14,
    "ads": 30,
    "budget": 7,
    "conversions": 30,
    "account_health": 30,
    "asset_groups": 30,
    # Google keeps 30 days of change history; two weeks is the window a founder asks
    # about ("what happened this fortnight") and it keeps the table readable.
    "changes": 14,
}


#: The currency of the account THIS report is being built for. A ContextVar rather than a
#: parameter because fifty-one call sites format money and none of them needed to know
#: which account they were in - and rather than a module global because two companies can
#: be building a report at the same moment, and the one thing worse than an unlabelled
#: figure is one wearing another account's currency.
_REPORT_CURRENCY: ContextVar[str] = ContextVar("_REPORT_CURRENCY", default="")


def _money(v) -> str:
    """A money figure in the currency the account is actually billed in.

    This said "$" for every account that ever ran a report. On the workspace it was
    written against - which bills in rupees - the founder opened a styled report saying
    their daily budget was $101.35. It is ₹101.35. Nothing was converting anything; the
    symbol was simply hard-coded, and it made every report on this account wrong by about
    ninety times in the reader's head.
    """
    if v is None:
        return "—"
    try:
        return money(float(v), _REPORT_CURRENCY.get())
    except (TypeError, ValueError):
        return "—"


def _num(v) -> str:
    if v is None:
        return "—"
    try:
        n = float(v)
        return f"{n:,.0f}" if n == int(n) else f"{n:,.2f}"
    except (TypeError, ValueError):
        return "—"


def _pct(v) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.2f}%"
    except (TypeError, ValueError):
        return "—"


def _run(coro):
    from app.services.analytics.ads_platform_service import _run_async
    return _run_async(coro)


def _connect_card(agent):
    return (
        {"connected": False, "provider": "google_ads",
         "instruction": (
             "Google Ads is NOT connected. Say that in ONE short line and point at the "
             "Connect card - never invent spend, CPA, or ROAS figures."
         )},
        {"type": "connect_tool_suggestion", "provider": "google_ads",
         "reason": "Connect Google Ads to pull the real PPC report",
         "agent": agent.ROLE},
    )


def _publish(agent, title: str, spec: dict, *,
             xlsx_title: str, headers: list[str], rows: list[list]) -> None:
    agent._publish_report(title, spec)
    if rows and hasattr(agent, "_publish_table"):
        agent._publish_table(xlsx_title, headers, rows)


def _campaign_health(c: dict, *, tracking_ok: bool) -> tuple[str, str]:
    spend = float(c.get("spend") or 0)
    conv = float(c.get("conversions") or 0)
    status = (c.get("status") or "").upper()
    if status and status != "ENABLED":
        return "⚪ Paused / not serving", "info"
    if spend >= 50 and conv <= 0:
        if not tracking_ok:
            return "🟡 Needs attention — spend with 0 conv (tracking may be silent)", "warning"
        return "🔴 Critical — spend with 0 conversions", "issue"
    util = c.get("budget_utilization_pct")
    if isinstance(util, (int, float)) and util >= 95 and conv > 0:
        return "🟡 Needs attention — budget limited", "warning"
    if spend > 0 and conv > 0:
        return "🟢 Healthy", "pass"
    if spend <= 0:
        return "⚪ No spend in window", "info"
    return "🟡 Needs attention", "warning"


def _waste_negatives(terms: list[dict], *, min_cost: float = 5.0) -> list[str]:
    stop = {"a", "an", "the", "for", "to", "of", "and", "or", "in", "on", "with", "ai"}
    counts: dict[str, float] = {}
    for t in terms:
        if float(t.get("conversions") or 0) > 0:
            continue
        if float(t.get("cost") or 0) < min_cost:
            continue
        for tok in re.findall(r"[a-z0-9]+", (t.get("term") or "").lower()):
            if len(tok) < 3 or tok in stop:
                continue
            counts[tok] = counts.get(tok, 0) + float(t.get("cost") or 0)
    return [w for w, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:12]]


def _spec_performance(days: int, totals: dict, camps: list, keywords: list,
                      terms: list, tracking_ok: bool) -> tuple[dict, list[str], list[list]]:
    top_c = sorted([c for c in camps if c.get("conversions")],
                   key=lambda c: -float(c.get("conversions") or 0))[:5]
    worst_c = sorted([c for c in camps if float(c.get("spend") or 0) > 0],
                     key=lambda c: (float(c.get("conversions") or 0),
                                   -float(c.get("spend") or 0)))[:5]
    top_k = sorted([k for k in keywords if k.get("conversions")],
                   key=lambda k: -float(k.get("conversions") or 0))[:5]
    worst_k = sorted([k for k in keywords if float(k.get("cost") or 0) > 0
                      and not k.get("conversions")],
                     key=lambda k: -float(k.get("cost") or 0))[:5]
    waste = sorted([t for t in terms if float(t.get("cost") or 0) > 0
                    and not t.get("conversions")],
                   key=lambda t: -float(t.get("cost") or 0))[:8]
    waste_spend = round(sum(float(t.get("cost") or 0) for t in waste), 2)

    narrative = []
    for c in camps:
        spend = float(c.get("spend") or 0)
        conv = float(c.get("conversions") or 0)
        if spend >= 30 and conv <= 0:
            narrative.append({
                "label": c.get("name") or "Campaign",
                "status": "issue" if tracking_ok else "warning",
                "detail": (
                    f"Spend {_money(spend)} · 0 conversions → likely inefficient"
                    + ("" if tracking_ok else " (confirm tracking before pausing)")
                ),
            })
        elif conv > 0 and c in top_c[:3]:
            narrative.append({
                "label": c.get("name") or "Campaign",
                "status": "pass",
                "detail": (
                    f"{_num(conv)} conversions · CPA {_money(c.get('cpa'))} · "
                    f"spend {_money(spend)}"
                ),
            })

    actions = []
    if waste:
        actions.append({
            "priority": "high",
            "action": f"Review search-term waste (~{_money(waste_spend)} on non-converting queries)",
            "impact": "Stop irrelevant clicks", "effort": "Low", "when": "Today",
        })
    for c in worst_c[:2]:
        if float(c.get("conversions") or 0) <= 0 and float(c.get("spend") or 0) >= 30:
            actions.append({
                "priority": "high",
                "action": f"Investigate / hold spend on '{c.get('name')}'",
                "impact": "Cut zero-conversion spend", "effort": "Medium", "when": "This week",
            })
    if not actions:
        actions.append({
            "priority": "low", "action": "Keep monitoring — no critical waste flagged",
            "impact": "Stability", "effort": "Low", "when": "This week",
        })

    sections = [
        {"icon": "📊", "heading": "What happened — account KPIs", "status": "info",
         "items": [
             {"label": "Spend", "detail": _money(totals.get("spend")), "status": "info"},
             {"label": "Impressions", "detail": _num(totals.get("impressions")), "status": "info"},
             {"label": "Clicks", "detail": _num(totals.get("clicks")), "status": "info"},
             {"label": "CTR", "detail": _pct(totals.get("ctr")), "status": "info"},
             {"label": "Avg CPC", "detail": _money(totals.get("avg_cpc")), "status": "info"},
             {"label": "Conversions", "detail": _num(totals.get("conversions")), "status": "info"},
             {"label": "Conv. rate", "detail": _pct(totals.get("conversion_rate")), "status": "info"},
             {"label": "Cost / conversion", "detail": _money(totals.get("cpa")), "status": "info"},
             {"label": "Conversion value", "detail": _money(totals.get("conversion_value")),
              "status": "info"},
             {"label": "ROAS", "detail": _num(totals.get("roas")), "status": "info"},
         ]},
        {"icon": "🔎", "heading": "Why — campaign callouts", "status": "info",
         "note": "What happened → why it matters. Figures are Google's for this window.",
         "items": narrative or [
             {"label": "No sharp outliers",
              "detail": "Spend and conversions look even across campaigns.",
              "status": "pass"}]},
        {"icon": "🏆", "heading": "Top campaigns", "status": "pass",
         "table": {"headers": ["Campaign", "Spend", "Conv", "CPA", "ROAS"],
                   "rows": [[c.get("name"), _money(c.get("spend")), _num(c.get("conversions")),
                             _money(c.get("cpa")), _num(c.get("roas"))] for c in top_c]
                   or [["—", "—", "—", "—", "—"]]}},
        {"icon": "⚠️", "heading": "Worst campaigns (by spend without results)", "status": "warning",
         "table": {"headers": ["Campaign", "Spend", "Conv", "CPA"],
                   "rows": [[c.get("name"), _money(c.get("spend")), _num(c.get("conversions")),
                             _money(c.get("cpa"))] for c in worst_c]
                   or [["—", "—", "—", "—"]]}},
        {"icon": "🔑", "heading": "Top keywords", "status": "pass",
         "table": {"headers": ["Keyword", "Campaign", "Cost", "Conv", "CPA", "QS"],
                   "rows": [[k.get("keyword"), k.get("campaign"), _money(k.get("cost")),
                             _num(k.get("conversions")), _money(k.get("cpa")),
                             _num(k.get("quality_score"))] for k in top_k]
                   or [["—", "—", "—", "—", "—", "—"]]}},
        {"icon": "📉", "heading": "Worst keywords (spend, 0 conv)", "status": "issue",
         "table": {"headers": ["Keyword", "Campaign", "Cost", "Clicks", "CTR"],
                   "rows": [[k.get("keyword"), k.get("campaign"), _money(k.get("cost")),
                             _num(k.get("clicks")), _pct(k.get("ctr"))] for k in worst_k]
                   or [["—", "—", "—", "—", "—"]]}},
        {"icon": "🗑️", "heading": "Search-term waste", "status": "warning",
         "note": f"Non-converting queries with cost (~{_money(waste_spend)} shown).",
         "table": {"headers": ["Search term", "Campaign", "Cost", "Clicks"],
                   "rows": [[t.get("term"), t.get("campaign"), _money(t.get("cost")),
                             _num(t.get("clicks"))] for t in waste]
                   or [["—", "—", "—", "—"]]}},
    ]
    spec = {
        "title": "Google Ads Performance Report",
        "subtitle": f"PPC performance · last {days} days · live Google Ads",
        "stats": [
            {"label": "Spend", "value": _money(totals.get("spend"))},
            {"label": "Conversions", "value": _num(totals.get("conversions"))},
            {"label": "CPA", "value": _money(totals.get("cpa"))},
            {"label": "ROAS", "value": _num(totals.get("roas"))},
        ],
        "summary": [
            f"Account spent {_money(totals.get('spend'))} for "
            f"{_num(totals.get('conversions'))} conversions "
            f"(CPA {_money(totals.get('cpa'))}) over the last {days} days.",
            "This report answers: what happened → why → what to do next.",
        ],
        "sections": sections,
        "action_plan": actions,
        "footer": "Live Google Ads · Performance report · Agentra",
    }
    xrows = [[c.get("name"), c.get("status"), _money(c.get("spend")),
              _num(c.get("conversions")), _money(c.get("cpa")), _num(c.get("roas"))]
             for c in camps]
    return spec, ["Campaign", "Status", "Spend", "Conv", "CPA", "ROAS"], xrows


def _spec_campaigns(days: int, camps: list, tracking_ok: bool, findings: list) -> tuple:
    rows_data = []
    items = []
    for c in camps:
        health, st = _campaign_health(c, tracking_ok=tracking_ok)
        items.append({
            "label": f"{c.get('name')} — {health}",
            "status": st,
            "detail": (
                f"{c.get('type') or '—'} · budget {_money(c.get('daily_budget'))}/day · "
                f"spend {_money(c.get('spend'))} · conv {_num(c.get('conversions'))} · "
                f"CPA {_money(c.get('cpa'))}"
            ),
        })
        rows_data.append([
            c.get("name"), c.get("status"), c.get("type"),
            _money(c.get("daily_budget")), _money(c.get("spend")),
            _num(c.get("impressions")), _num(c.get("clicks")), _pct(c.get("ctr")),
            _money(c.get("avg_cpc")), _num(c.get("conversions")), _money(c.get("cpa")),
            _money(c.get("conversion_value")), _num(c.get("roas")),
            _pct(c.get("search_is")), _pct(c.get("lost_is_budget")),
            _pct(c.get("lost_is_rank")), health,
        ])
    g_items = [{"label": f.get("rule") or f.get("campaign") or "Finding",
                "status": "issue" if (f.get("severity") or "").lower() == "critical"
                else "warning",
                "detail": f"{f.get('detail') or ''} → {f.get('recommend') or ''}".strip(" →")}
               for f in (findings or [])[:8]]
    sections = [
        {"icon": "📋", "heading": "Campaign roster + health", "status": "info",
         "note": "Health uses spend, conversions, budget pressure, and tracking status.",
         "items": items or [{"label": "No campaigns",
                             "detail": "Account has no rows in this window.",
                             "status": "info"}]},
        {"icon": "📐", "heading": "Full campaign metrics", "status": "info",
         "table": {"headers": [
             "Campaign", "Status", "Type", "Budget/day", "Spend", "Impr", "Clicks",
             "CTR", "CPC", "Conv", "CPA", "Value", "ROAS", "Search IS",
             "Lost IS (budget)", "Lost IS (rank)", "Health"],
             "rows": rows_data or [["—"] * 17]}},
    ]
    if g_items:
        sections.append({"icon": "🛡️", "heading": "Guardian findings", "status": "warning",
                         "items": g_items})
    spec = {
        "title": "Google Ads Campaign Performance",
        "subtitle": f"Per-campaign health · last {days} days",
        "stats": [
            {"label": "Campaigns", "value": str(len(camps))},
            {"label": "Critical", "value": str(sum(1 for i in items if i["status"] == "issue"))},
            {"label": "Attention", "value": str(sum(1 for i in items if i["status"] == "warning"))},
        ],
        "summary": [
            f"{len(camps)} campaign(s) scored for the last {days} days.",
            "🟢 Healthy · 🟡 Needs attention · 🔴 Critical — based on measured spend/conversions.",
        ],
        "sections": sections,
        "footer": "Live Google Ads · Campaign report · Agentra",
    }
    return spec, [
        "Campaign", "Status", "Type", "Budget/day", "Spend", "Impr", "Clicks", "CTR",
        "CPC", "Conv", "CPA", "Value", "ROAS", "Search IS", "Lost IS budget",
        "Lost IS rank", "Health",
    ], rows_data


def _spec_keywords(days: int, keywords: list) -> tuple:
    winners = sorted(
        [k for k in keywords if float(k.get("conversions") or 0) > 0],
        key=lambda k: (-float(k.get("conversions") or 0), float(k.get("cpa") or 1e9)),
    )[:10]
    losers = sorted(
        [k for k in keywords if float(k.get("cost") or 0) > 0 and not k.get("conversions")],
        key=lambda k: -float(k.get("cost") or 0),
    )[:10]
    all_rows = [[
        k.get("keyword"), k.get("campaign"), k.get("ad_group"), k.get("match_type"),
        k.get("status"), _num(k.get("impressions")), _num(k.get("clicks")),
        _pct(k.get("ctr")), _money(k.get("avg_cpc")), _money(k.get("cost")),
        _num(k.get("conversions")), _money(k.get("cpa")), _pct(k.get("conversion_rate")),
        _num(k.get("quality_score")),
    ] for k in keywords]
    sections = [
        {"icon": "✅", "heading": "Winners — converting keywords", "status": "pass",
         "note": "High conversions · watch CPA, CTR, Quality Score.",
         "table": {"headers": ["Keyword", "Campaign", "Cost", "Conv", "CPA", "CTR", "QS"],
                   "rows": [[k.get("keyword"), k.get("campaign"), _money(k.get("cost")),
                             _num(k.get("conversions")), _money(k.get("cpa")),
                             _pct(k.get("ctr")), _num(k.get("quality_score"))]
                            for k in winners] or [["—", "—", "—", "—", "—", "—", "—"]]}},
        {"icon": "❌", "heading": "Losers — spend with 0 conversions", "status": "issue",
         "table": {"headers": ["Keyword", "Campaign", "Cost", "Clicks", "CTR", "QS"],
                   "rows": [[k.get("keyword"), k.get("campaign"), _money(k.get("cost")),
                             _num(k.get("clicks")), _pct(k.get("ctr")),
                             _num(k.get("quality_score"))] for k in losers]
                   or [["—", "—", "—", "—", "—", "—"]]}},
        {"icon": "📑", "heading": "Full keyword table (PPC — not SEO)", "status": "info",
         "table": {"headers": [
             "Keyword", "Campaign", "Ad group", "Match", "Status", "Impr", "Clicks",
             "CTR", "Avg CPC", "Cost", "Conv", "CPA", "Conv rate", "QS"],
             "rows": all_rows[:40] or [["—"] * 14]}},
    ]
    actions = []
    for k in losers[:3]:
        actions.append({
            "priority": "medium",
            "action": f"Consider pausing '{k.get('keyword')}' (spent {_money(k.get('cost'))}, 0 conv)",
            "impact": "Cut waste", "effort": "Low", "when": "This week",
        })
    for k in winners[:2]:
        actions.append({
            "priority": "low",
            "action": f"Protect / consider bid up on '{k.get('keyword')}'",
            "impact": "Scale winners", "effort": "Low", "when": "This week",
        })
    spec = {
        "title": "Google Ads Keyword Performance",
        "subtitle": f"PPC keywords bought · last {days} days · not an SEO report",
        "stats": [
            {"label": "Keywords", "value": str(len(keywords))},
            {"label": "Winners", "value": str(len(winners))},
            {"label": "Zero-conv spend", "value": _money(
                sum(float(k.get("cost") or 0) for k in losers))},
        ],
        "summary": [
            "Keyword = what YOU targeted. Search-term report covers what users typed.",
            f"{len(keywords)} keywords in the last {days} days.",
        ],
        "sections": sections,
        "action_plan": actions or [{
            "priority": "low", "action": "No clear pause/scale actions from this window",
            "impact": "—", "effort": "—", "when": "Later"}],
        "footer": "Live Google Ads · Keyword report · Agentra",
    }
    return spec, [
        "Keyword", "Campaign", "Ad group", "Match", "Status", "Impr", "Clicks",
        "CTR", "Avg CPC", "Cost", "Conv", "CPA", "Conv rate", "QS",
    ], all_rows


def _spec_search_terms(days: int, terms: list) -> tuple:
    converting = sorted(
        [t for t in terms if float(t.get("conversions") or 0) > 0],
        key=lambda t: -float(t.get("conversions") or 0),
    )[:15]
    waste = sorted(
        [t for t in terms if float(t.get("cost") or 0) > 0 and not t.get("conversions")],
        key=lambda t: -float(t.get("cost") or 0),
    )[:20]
    negs = _waste_negatives(terms)
    sections = [
        {"icon": "💡", "heading": "Keyword vs search term", "status": "info",
         "note": "Keyword = what you targeted. Search term = what the user actually searched.",
         "items": [
             {"label": "Converting terms", "detail": f"{len(converting)} with conversions",
              "status": "pass"},
             {"label": "Waste candidates",
              "detail": f"{len(waste)} with cost and 0 conversions", "status": "warning"},
         ]},
        {"icon": "✅", "heading": "Converting search terms", "status": "pass",
         "table": {"headers": ["Search term", "Campaign", "Cost", "Clicks", "Conv"],
                   "rows": [[t.get("term"), t.get("campaign"), _money(t.get("cost")),
                             _num(t.get("clicks")), _num(t.get("conversions"))]
                            for t in converting] or [["—", "—", "—", "—", "—"]]}},
        {"icon": "❌", "heading": "Waste — cost, no conversions", "status": "issue",
         "table": {"headers": ["Search term", "Campaign", "Cost", "Clicks", "Impr"],
                   "rows": [[t.get("term"), t.get("campaign"), _money(t.get("cost")),
                             _num(t.get("clicks")), _num(t.get("impressions"))]
                            for t in waste] or [["—", "—", "—", "—", "—"]]}},
        {"icon": "🚫", "heading": "Suggested negative keywords", "status": "warning",
         "note": "Token suggestions from waste — review before adding (Tier 1 automation).",
         "items": [{"label": n, "detail": "Suggested negative", "status": "warning"}
                   for n in negs]
         or [{"label": "None yet",
              "detail": "Not enough clear waste to suggest negatives.", "status": "info"}]},
    ]
    spec = {
        "title": "Google Ads Search Terms Report",
        "subtitle": f"What users typed · last {days} days",
        "stats": [
            {"label": "Terms", "value": str(len(terms))},
            {"label": "Waste rows", "value": str(len(waste))},
            {"label": "Negatives", "value": str(len(negs))},
        ],
        "summary": [
            "Use this to add negatives — not to rewrite SEO keywords.",
            f"{len(terms)} search terms pulled for the last {days} days.",
        ],
        "sections": sections,
        "action_plan": ([{
            "priority": "high",
            "action": f"Add negatives: {', '.join(negs[:8])}",
            "impact": "Cut irrelevant spend", "effort": "Low", "when": "Today",
        }] if negs else []),
        "footer": "Live Google Ads · Search terms · Agentra",
    }
    xrows = [[t.get("term"), t.get("campaign"), _money(t.get("cost")),
              _num(t.get("clicks")), _num(t.get("conversions"))] for t in terms]
    return spec, ["Search term", "Campaign", "Cost", "Clicks", "Conv"], xrows


def _spec_ads(days: int, ads: list) -> tuple:
    best = sorted(
        [a for a in ads if float(a.get("conversions") or 0) > 0],
        key=lambda a: (-float(a.get("conversions") or 0), float(a.get("cpa") or 1e9)),
    )[:5]
    worst = sorted(
        [a for a in ads if float(a.get("cost") or 0) > 0],
        key=lambda a: (float(a.get("conversions") or 0), -float(a.get("cost") or 0)),
    )[:5]
    weak = []
    for a in worst[:3]:
        heads = a.get("headlines") or []
        weak.append({
            "label": f"Ad {a.get('ad_id')} · {a.get('campaign')}",
            "status": "warning",
            "detail": (
                f"Spend {_money(a.get('cost'))} · conv {_num(a.get('conversions'))} · "
                f"CTR {_pct(a.get('ctr'))}. Headlines: {', '.join(heads[:3]) or '(none)'}"
            ),
        })
    table_rows = [[
        a.get("ad_id"), a.get("campaign"), a.get("ad_group"), a.get("status"),
        a.get("approval"), _num(a.get("impressions")), _num(a.get("clicks")),
        _pct(a.get("ctr")), _money(a.get("cost")), _num(a.get("conversions")),
        _money(a.get("cpa")),
        " | ".join((a.get("headlines") or [])[:3]),
    ] for a in ads[:40]]
    sections = [
        {"icon": "🥇", "heading": "Best performing ads", "status": "pass",
         "table": {"headers": ["Ad ID", "Campaign", "Conv", "CPA", "CTR", "Cost"],
                   "rows": [[a.get("ad_id"), a.get("campaign"), _num(a.get("conversions")),
                             _money(a.get("cpa")), _pct(a.get("ctr")), _money(a.get("cost"))]
                            for a in best] or [["—", "—", "—", "—", "—", "—"]]}},
        {"icon": "🥉", "heading": "Worst performing ads", "status": "issue",
         "table": {"headers": ["Ad ID", "Campaign", "Conv", "Cost", "CTR"],
                   "rows": [[a.get("ad_id"), a.get("campaign"), _num(a.get("conversions")),
                             _money(a.get("cost")), _pct(a.get("ctr"))] for a in worst]
                   or [["—", "—", "—", "—", "—"]]}},
        {"icon": "✍️", "heading": "Weak creatives to replace", "status": "warning",
         "items": weak or [{"label": "None flagged", "detail": "No weak ads in this sample.",
                            "status": "pass"}]},
        {"icon": "📄", "heading": "Ad inventory", "status": "info",
         "table": {"headers": [
             "Ad ID", "Campaign", "Ad group", "Status", "Approval", "Impr", "Clicks",
             "CTR", "Cost", "Conv", "CPA", "Headlines"],
             "rows": table_rows or [["—"] * 12]}},
    ]
    spec = {
        "title": "Google Ads Ad Performance",
        "subtitle": f"RSA / ad creative results · last {days} days",
        "stats": [
            {"label": "Ads", "value": str(len(ads))},
            {"label": "Converting", "value": str(len(best))},
        ],
        "summary": ["Compare creatives by CPA and CTR — replace weak RSAs, don't guess policy."],
        "sections": sections,
        "footer": "Live Google Ads · Ad report · Agentra",
    }
    return spec, [
        "Ad ID", "Campaign", "Ad group", "Status", "Approval", "Impr", "Clicks",
        "CTR", "Cost", "Conv", "CPA", "Headlines",
    ], table_rows


def _spec_budget(days: int, camps: list) -> tuple:
    over = [c for c in camps if isinstance(c.get("budget_utilization_pct"), (int, float))
            and c["budget_utilization_pct"] >= 95]
    under = [c for c in camps if isinstance(c.get("budget_utilization_pct"), (int, float))
             and c["budget_utilization_pct"] < 40 and float(c.get("daily_budget") or 0) > 0]
    limited = [c for c in over if float(c.get("conversions") or 0) > 0]
    rows = [[
        c.get("name"), _money(c.get("daily_budget")), _money(c.get("period_budget")),
        _money(c.get("spend")), _pct(c.get("budget_utilization_pct")),
        _pct(c.get("lost_is_budget")), _num(c.get("conversions")), _money(c.get("cpa")),
    ] for c in camps]
    sections = [
        {"icon": "💰", "heading": "Budget utilization", "status": "info",
         "table": {"headers": [
             "Campaign", "Daily budget", "Period budget", "Spend", "Utilization",
             "Lost IS (budget)", "Conv", "CPA"],
             "rows": rows or [["—"] * 8]}},
        {"icon": "📈", "heading": "Overspending / at cap", "status": "warning",
         "items": [{"label": c.get("name"), "status": "warning",
                    "detail": f"{_pct(c.get('budget_utilization_pct'))} of period budget used"}
                   for c in over] or [{"label": "Nothing at cap",
                                       "detail": "No campaign at ≥95% utilization.",
                                       "status": "pass"}]},
        {"icon": "📉", "heading": "Underspending", "status": "info",
         "items": [{"label": c.get("name"), "status": "info",
                    "detail": f"Only {_pct(c.get('budget_utilization_pct'))} used"}
                   for c in under] or [{"label": "None", "detail": "No clear underspend.",
                                        "status": "pass"}]},
        {"icon": "🚀", "heading": "Budget opportunity (capped + converting)", "status": "pass",
         "items": [{"label": c.get("name"), "status": "pass",
                    "detail": (
                        f"Limited by budget but {_num(c.get('conversions'))} conv · "
                        f"CPA {_money(c.get('cpa'))} — consider increase (needs approval)"
                    )} for c in limited] or [
             {"label": "None", "detail": "No profitable budget-limited campaigns.",
              "status": "info"}]},
    ]
    spec = {
        "title": "Google Ads Budget Report",
        "subtitle": f"Utilization & opportunity · last {days} days",
        "stats": [
            {"label": "At cap", "value": str(len(over))},
            {"label": "Underspend", "value": str(len(under))},
            {"label": "Opportunity", "value": str(len(limited))},
        ],
        "summary": ["Budget changes are Tier 2 — propose, don't auto-raise."],
        "sections": sections,
        "footer": "Live Google Ads · Budget report · Agentra",
    }
    return spec, [
        "Campaign", "Daily budget", "Period budget", "Spend", "Utilization",
        "Lost IS budget", "Conv", "CPA",
    ], rows


def _spec_conversions(days: int, health: dict) -> tuple:
    actions = health.get("actions") or []
    verdict = health.get("verdict") or "unknown"
    items = []
    rows = []
    for a in actions:
        silent = float(a.get("conversions") or 0) <= 0 and (a.get("status") or "") == "ENABLED"
        badge = "🔴 Tracking silent" if silent else (
            "🟢 Recording" if float(a.get("conversions") or 0) > 0 else "⚪ Off / other")
        st = "issue" if silent else ("pass" if float(a.get("conversions") or 0) > 0 else "info")
        items.append({
            "label": f"{a.get('name')} — {badge}",
            "status": st,
            "detail": (
                f"Status {a.get('status')} · "
                f"{'PRIMARY' if a.get('primary') else 'secondary'} · "
                f"{_num(a.get('conversions'))} conversions / {days}d · "
                f"category {a.get('category') or '—'}"
            ),
        })
        rows.append([
            a.get("name"), a.get("status"),
            "PRIMARY" if a.get("primary") else "secondary",
            a.get("category"), _num(a.get("conversions")), badge,
        ])
    sections = [
        {"icon": "🩺", "heading": f"Tracking health — {verdict}", "status":
         "issue" if verdict in ("configured_but_silent", "nothing_enabled") else
         ("warning" if verdict == "partly_silent" else "pass"),
         "note": health.get("instruction") or "",
         "items": [
             {"label": "Tracking status", "detail": str(health.get("tracking_status") or "—"),
              "status": "info"},
             {"label": "Recording", "detail": str(health.get("recording") or 0), "status": "pass"},
             {"label": "Silent (enabled)", "detail": str(health.get("silent") or 0),
              "status": "issue"},
         ]},
        {"icon": "🎯", "heading": "Conversion actions", "status": "info", "items": items
         or [{"label": "No actions", "detail": "Nothing configured.", "status": "issue"}]},
    ]
    spec = {
        "title": "Google Ads Conversion / Tracking Report",
        "subtitle": f"Are conversions actually being counted? · last {days} days",
        "stats": [
            {"label": "Verdict", "value": str(verdict)},
            {"label": "Recording", "value": str(health.get("recording") or 0)},
            {"label": "Silent", "value": str(health.get("silent") or 0)},
        ],
        "summary": [
            "Zero conversions with ENABLED actions usually means a tag problem — not bad ads.",
            health.get("instruction") or "",
        ],
        "sections": sections,
        "footer": "Live Google Ads · Conversion tracking · Agentra",
    }
    return spec, ["Action", "Status", "Goal", "Category", "Conversions", "Health"], rows


def _spec_account_health(days: int, health: dict, findings: list, camps: list,
                         totals: dict) -> tuple:
    tracking_ok = (health.get("verdict") == "recording")
    checks = [
        {"label": "Conversion tracking",
         "status": "pass" if tracking_ok else "issue",
         "detail": health.get("instruction") or health.get("verdict")},
        {"label": "Campaigns live",
         "status": "pass" if any((c.get("status") or "") == "ENABLED" for c in camps)
         else "warning",
         "detail": f"{sum(1 for c in camps if (c.get('status') or '') == 'ENABLED')} enabled"},
        {"label": "Spend in window",
         "status": "info",
         "detail": _money((totals or {}).get("spend"))},
        {"label": "Conversions in window",
         "status": "pass" if float((totals or {}).get("conversions") or 0) > 0 else "warning",
         "detail": _num((totals or {}).get("conversions"))},
    ]
    for f in (findings or [])[:10]:
        checks.append({
            "label": f.get("rule") or "Guardian",
            "status": "issue" if (f.get("severity") or "").lower() == "critical" else "warning",
            "detail": f"{f.get('detail') or ''} · {f.get('recommend') or ''}".strip(" ·"),
        })
    areas = [
        ("Bidding strategy", "Reviewed via guardian / campaign settings — see findings."),
        ("Search terms", "Run search_terms report for negatives."),
        ("Negative keywords", "Apply waste tokens from search-terms report."),
        ("Budget", "See budget report for utilization."),
        ("Impression share", "See campaign report Lost IS columns."),
        ("Landing pages", "Use landing_page_fit for message match."),
        ("Ads policy", "Use check_ad_copy before launching new RSAs."),
    ]
    sections = [
        {"icon": "🏥", "heading": "Account health scorecard", "status": "info",
         "items": checks},
        {"icon": "📌", "heading": "Weekly PPC checklist", "status": "info",
         "items": [{"label": a, "detail": d, "status": "info"} for a, d in areas]},
    ]
    critical = sum(1 for c in checks if c["status"] == "issue")
    spec = {
        "title": "Google Ads Account Health Report",
        "subtitle": f"Weekly PPC audit · last {days} days",
        "score": max(0, 100 - critical * 18),
        "score_label": "Health",
        "stats": [
            {"label": "Issues", "value": str(critical)},
            {"label": "Findings", "value": str(len(findings or []))},
            {"label": "Spend", "value": _money((totals or {}).get("spend"))},
        ],
        "summary": [
            "Account health is a checklist — not a vanity grade.",
            health.get("instruction") or "",
        ],
        "sections": sections,
        "footer": "Live Google Ads · Account health · Agentra",
    }
    rows = [[c["label"], c["status"], c["detail"]] for c in checks]
    return spec, ["Check", "Status", "Detail"], rows


#: How Google names a change, and how a person would say it.
_CHANGE_WORDS = {
    "CAMPAIGN": "campaign", "CAMPAIGN_BUDGET": "budget",
    "CAMPAIGN_CRITERION": "campaign targeting", "AD_GROUP": "ad group",
    "AD_GROUP_CRITERION": "keyword", "AD_GROUP_AD": "ad",
    "AD_GROUP_BID_MODIFIER": "bid adjustment", "ASSET": "asset",
    "ASSET_SET": "asset set", "FEED": "feed", "FEED_ITEM": "feed item",
    "CAMPAIGN_ASSET": "campaign asset", "AD_GROUP_ASSET": "ad group asset",
    "CUSTOMER_ASSET": "account asset",
}
_VIA_WORDS = {
    "GOOGLE_ADS_API": "through the Google Ads API",
    "GOOGLE_ADS_WEB_CLIENT": "in the Google Ads web interface",
    "GOOGLE_ADS_UI": "by hand in Google Ads",
    "GOOGLE_ADS_EDITOR": "in Google Ads Editor",
    "GOOGLE_ADS_SCRIPTS": "by a Google Ads script",
    "GOOGLE_ADS_MOBILE_APP": "in the Google Ads mobile app",
    "GOOGLE_ADS_RECOMMENDATIONS": "by a Google recommendation",
    "GOOGLE_ADS_AUTOMATED_RULE": "by an automated rule",
    "SEARCH_ADS_360": "in Search Ads 360",
}


def _spec_changes(days: int, hist: dict) -> tuple:
    """Show the recorded client channels without guessing which application acted."""
    events = hist.get("events") or []
    by_api = sum(e.get("via") == "GOOGLE_ADS_API" for e in events)
    by_other = len(events) - by_api

    rows = []
    items = []
    for e in events:
        what = _CHANGE_WORDS.get(e.get("what") or "", (e.get("what") or "").lower())
        via = _VIA_WORDS.get(e.get("via") or "", (e.get("via") or "").lower())
        op = (e.get("operation") or "").lower()
        fields = (e.get("fields") or "").replace(",", ", ")
        rows.append([e.get("at"), what, op, e.get("campaign") or "—",
                     e.get("by") or "—", via, fields])
        if len(items) < 12:
            items.append({
                "label": f"{op} {what}" + (f" — {e.get('campaign')}" if e.get("campaign") else ""),
                "status": "info" if e.get("via") == "GOOGLE_ADS_API" else "warning",
                "detail": f"{e.get('at')} · {via} · {e.get('by') or 'unknown user'}"
                          + (f" · fields: {fields}" if fields else ""),
            })

    sections = [
        {"icon": "🧾", "heading": f"Who changed this account — last {days} days",
         "status": "info",
         "note": ("Google identifies the client channel, not the application. API changes "
                  "may come from OrgOS or another integration; other channels may be manual "
                  "or automated. Attribution to a specific agent needs execution evidence."),
         "items": [
             {"label": "Changes through the API", "detail": str(by_api), "status": "info"},
             {"label": "Other client channels", "detail": str(by_other), "status": "info"},
             {"label": "Window", "detail": f"last {days} days (Google keeps 30)",
              "status": "info"},
         ]},
    ]
    if items:
        sections.append({"icon": "🕐", "heading": "Most recent changes",
                         "status": "info", "items": items})
    else:
        sections.append({
            "icon": "🕐", "heading": "Nothing changed",
            "status": "info",
            "items": [{"label": "No changes recorded", "status": "info",
                       "detail": f"Google has no change events for the last {days} days. "
                                 f"Some changes and clients are not covered by this report."}]})

    if hist.get("possibly_truncated"):
        sections.append({"heading": "Result limit reached", "status": "warning",
                         "note": "Counts cover the returned events only. More changes may exist in this window."})

    spec = {
        "title": "Google Ads Change History",
        "subtitle": f"Last {days} days · {len(events)} change(s)",
        "summary": [
            f"{by_api} returned change(s) came through the API and {by_other} through other channels.",
            "Google keeps 30 days of change history; anything older is gone from this record.",
        ],
        "stats": [
            {"label": "Changes", "value": str(len(events))},
            {"label": "Through the API", "value": str(by_api)},
            {"label": "Other channels", "value": str(by_other)},
        ],
        "sections": sections,
        "footer": "Source: Google Ads change history",
    }
    headers = ["when", "what", "operation", "campaign", "who", "via", "fields changed"]
    return spec, headers, rows


def _spec_asset_groups(days: int, data: dict, expected_domain: str = "") -> tuple:
    """What a Performance Max campaign actually runs on.

    Also the one place a wrong landing domain becomes visible: PMax sends every click to
    the asset group's final URL, and nothing else in the suite reads it.
    """
    groups = data.get("asset_groups") or []
    rows = []
    items = []
    spend = 0.0
    for g in groups:
        spend += float(g.get("cost") or 0)
        rows.append([g.get("name"), g.get("campaign"), g.get("status"),
                     g.get("campaign_status"), _money(g.get("cost")),
                     _num(g.get("clicks")), _num(g.get("impressions")),
                     _num(g.get("conversions")), g.get("final_url")])
        url = g.get("final_url") or ""
        expected_host = expected_domain.lower().removeprefix("www.").rstrip(".")
        try:
            actual_host = (urlsplit(url).hostname or "").lower().removeprefix("www.").rstrip(".")
        except ValueError:
            actual_host = ""
        off_domain = bool(expected_host and url and actual_host != expected_host
                          and not actual_host.endswith("." + expected_host))
        items.append({
            "label": f"{g.get('name')} — {g.get('campaign')}",
            "status": "issue" if off_domain else (
                "info" if (g.get("campaign_status") or "") != "ENABLED" else "pass"),
            "detail": (
                f"{g.get('status')} in a {g.get('campaign_status')} campaign · "
                f"{_money(g.get('cost'))} · {_num(g.get('clicks'))} clicks · "
                f"{_num(g.get('conversions'))} conversions · sends traffic to {url or '—'}"
                + (f" — which is NOT {expected_domain}, so every click lands somewhere "
                   f"other than the site this campaign is meant to promote."
                   if off_domain else "")),
        })

    sections = [{
        "icon": "🧩",
        "heading": f"Asset groups — last {days} days",
        "status": "info",
        "note": ("Performance Max has no keywords, no search-term report of its own and no "
                 "responsive search ads. These asset groups are what it runs on, so the "
                 "keyword, search-term and ad reports will be empty for it by design - not "
                 "because something is broken."),
        "items": items or [{
            "label": "No asset groups", "status": "warning",
            "detail": "There is no Performance Max asset group in this account. Either "
                      "there is no PMax campaign, or one was created without a group - in "
                      "which case it cannot serve."}],
    }]

    spec = {
        "title": "Performance Max Asset Groups",
        "subtitle": f"Last {days} days · {len(groups)} asset group(s)",
        "summary": [
            f"{len(groups)} asset group(s) carrying {_money(spend)} of spend in this window.",
            "Keyword, search-term and ad reports do not apply to Performance Max - this "
            "is the report that describes it.",
        ],
        "stats": [
            {"label": "Asset groups", "value": str(len(groups))},
            {"label": "Spend", "value": _money(spend)},
        ],
        "sections": sections,
        "footer": "Source: Google Ads asset_group",
    }
    headers = ["asset group", "campaign", "group status", "campaign status", "spend",
               "clicks", "impressions", "conversions", "final URL"]
    return spec, headers, rows


def build_google_ads_report(agent, report_type: str, days: int | None = None,
                            campaign: str = ""):
    """Build + publish one Google Ads report. Returns (result_dict, action_dict)."""
    kind = (report_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    if kind not in REPORT_TYPES:
        return agent._err(
            "google_ads_report",
            f"Unknown report_type '{report_type}'. Use one of: {', '.join(REPORT_TYPES)}",
        )
    blocked = agent._require_connected() if hasattr(agent, "_require_connected") else None
    if blocked:
        return blocked

    # Asked once per report, before any figure is formatted.
    try:
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        _REPORT_CURRENCY.set(_run_async(
            GoogleAdsApiService().account_currency(agent.company_id)) or "")
    except Exception as e:
        log.debug(f"report currency unavailable: {e}")
        _REPORT_CURRENCY.set("")

    days = int(days) if days else _DEFAULT_DAYS[kind]
    days = max(1, min(days, 30 if kind == "changes" else 365))
    camp = (campaign or "").strip()

    from app.services.analytics.google_ads_api_service import GoogleAdsApiService
    svc = GoogleAdsApiService()
    cid = agent.company_id

    try:
        if kind == "performance":
            async def _perf():
                return await asyncio.gather(
                    svc.campaign_period_metrics(cid, days=days, campaign_name=camp),
                    svc.keyword_performance(cid, campaign_name=camp, days=days, limit=40),
                    svc.search_terms(cid, campaign_name=camp, days=min(days, 30), limit=80),
                    svc.conversion_tracking_health(cid, days=max(days, 30)),
                    return_exceptions=True,
                )
            camps_res, kw_res, terms_res, health = _run(_perf())
            if isinstance(camps_res, Exception) or not (camps_res or {}).get("success"):
                err = (camps_res.args[0] if isinstance(camps_res, Exception)
                       else (camps_res or {}).get("error"))
                if err and "customer" in str(err).lower():
                    return _connect_card(agent)
                return agent._err("google_ads_report", f"Could not read campaigns: {err}")
            camps = camps_res.get("campaigns") or []
            totals = camps_res.get("totals") or {}
            keywords = (kw_res or {}).get("keywords") or [] if isinstance(kw_res, dict) else []
            terms = (terms_res or {}).get("terms") or [] if isinstance(terms_res, dict) else []
            tracking_ok = isinstance(health, dict) and health.get("verdict") == "recording"
            if not camps and not totals.get("spend"):
                return (
                    {"connected": True, "no_data": True, "report_type": kind, "days": days,
                     "instruction": "Google Ads is connected but this window has no campaign "
                                    "metrics. Say that honestly — do not invent a performance story."},
                    {"type": "google_ads_report", "report_type": kind, "rows": 0,
                     "agent": agent.ROLE},
                )
            spec, headers, rows = _spec_performance(
                days, totals, camps, keywords, terms, tracking_ok)

        elif kind == "campaigns":
            async def _camps():
                return await asyncio.gather(
                    svc.campaign_period_metrics(cid, days=days, campaign_name=camp),
                    svc.campaign_guardian(cid, campaign_name=camp),
                    svc.conversion_tracking_health(cid, days=max(days, 30)),
                    return_exceptions=True,
                )
            camps_res, guard, health = _run(_camps())
            if isinstance(camps_res, Exception) or not (camps_res or {}).get("success"):
                return agent._err("google_ads_report", "Could not read campaign metrics")
            camps = camps_res.get("campaigns") or []
            findings = (guard or {}).get("findings") or [] if isinstance(guard, dict) else []
            tracking_ok = isinstance(health, dict) and health.get("verdict") == "recording"
            spec, headers, rows = _spec_campaigns(days, camps, tracking_ok, findings)

        elif kind == "keywords":
            kw_res = _run(svc.keyword_performance(
                cid, campaign_name=camp, days=days, limit=100))
            if not (kw_res or {}).get("success"):
                return agent._err("google_ads_report",
                                 (kw_res or {}).get("error") or "keyword read failed")
            spec, headers, rows = _spec_keywords(days, kw_res.get("keywords") or [])

        elif kind == "search_terms":
            terms_res = _run(svc.search_terms(
                cid, campaign_name=camp, days=days, limit=200))
            if not (terms_res or {}).get("success"):
                return agent._err("google_ads_report",
                                 (terms_res or {}).get("error") or "search terms read failed")
            spec, headers, rows = _spec_search_terms(days, terms_res.get("terms") or [])

        elif kind == "ads":
            ads_res = _run(svc.list_ads(cid, campaign_name=camp, days=days))
            if not (ads_res or {}).get("success"):
                return agent._err("google_ads_report",
                                 (ads_res or {}).get("error") or "ads read failed")
            spec, headers, rows = _spec_ads(days, ads_res.get("ads") or [])

        elif kind == "budget":
            camps_res = _run(svc.campaign_period_metrics(
                cid, days=days, campaign_name=camp))
            if not (camps_res or {}).get("success"):
                return agent._err("google_ads_report", "Could not read budgets")
            spec, headers, rows = _spec_budget(days, camps_res.get("campaigns") or [])

        elif kind == "conversions":
            health = _run(svc.conversion_tracking_health(cid, days=days))
            if not (health or {}).get("success"):
                return agent._err("google_ads_report",
                                 (health or {}).get("error") or "tracking read failed")
            spec, headers, rows = _spec_conversions(days, health)

        elif kind == "changes":
            hist = _run(svc.change_history(cid, days=days))
            if not (hist or {}).get("success"):
                return agent._err("google_ads_report",
                                  (hist or {}).get("error") or "change history read failed")
            spec, headers, rows = _spec_changes(days, hist)

        elif kind == "asset_groups":
            data = _run(svc.asset_groups(cid, days=days))
            if not (data or {}).get("success"):
                return agent._err("google_ads_report",
                                  (data or {}).get("error") or "asset group read failed")
            # The site this campaign is supposed to promote, so a final URL pointing at a
            # preview build or an old domain is named rather than merely printed.
            expected = ""
            try:
                site = str(agent._company_website() or "")
                expected = site.split("//")[-1].split("/")[0].replace("www.", "")
            except Exception as e:
                log.debug(f"expected domain unavailable: {e}")
            spec, headers, rows = _spec_asset_groups(days, data, expected)

        else:  # account_health
            async def _health():
                return await asyncio.gather(
                    svc.campaign_period_metrics(cid, days=min(days, 30)),
                    svc.campaign_guardian(cid),
                    svc.conversion_tracking_health(cid, days=days),
                    return_exceptions=True,
                )
            camps_res, guard, health = _run(_health())
            for label, result in (("campaign metrics", camps_res),
                                  ("campaign checks", guard), ("conversion tracking", health)):
                if not isinstance(result, dict) or not result.get("success"):
                    return agent._err("google_ads_report", f"Could not read {label}; account health could not be verified.")
            camps = (camps_res or {}).get("campaigns") or [] if isinstance(camps_res, dict) else []
            totals = (camps_res or {}).get("totals") or {} if isinstance(camps_res, dict) else {}
            findings = (guard or {}).get("findings") or [] if isinstance(guard, dict) else []
            health = health if isinstance(health, dict) else {}
            spec, headers, rows = _spec_account_health(days, health, findings, camps, totals)

    except Exception as e:
        log.warning(f"google_ads_report failed: {e}")
        return agent._err("google_ads_report", f"Report failed: {str(e)[:160]}")

    title = spec["title"]
    _publish(agent, title, spec,
             xlsx_title=f"{title} — data",
             headers=headers, rows=rows)

    return (
        {"connected": True, "report_type": kind, "days": days,
         "title": title, "rows": len(rows),
         "files": "HTML report (Download PDF in browser) + Excel (open in Sheets)",
         "instruction": (
             f"The {kind.replace('_', ' ')} report is published as HTML + Excel. "
             "Present the headline stats and 2-3 actions — do not dump every row into chat. "
             "PDF: Download PDF on the HTML. Sheets: open the Excel file."
         )},
        {"type": "google_ads_report", "report_type": kind, "days": days,
         "agent": agent.ROLE},
    )
