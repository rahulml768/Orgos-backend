"""Ads → Lead → Revenue funnel attribution (soft join via UTM campaign).

WHY THIS FILE EXISTS. Logan today stops at Google Ads conversions / CPA. The CRM
funnel (leads → conversations → meetings → deals → revenue) already lives in
first-party tables, but nothing joined Ads spend to those rows. This module is
that join - and ONLY that join.

WHAT IT IS NOT. It does not invent gclid→campaign mapping without Click View.
Campaign join is still utm_campaign. A stored gclid proves a paid Google click
and enables offline conversion upload when a deal is won.

LAYERS:
  - Pure functions / dataclasses here: given Ads rows + lead/meeting/deal rows,
    produce a FunnelReport. No DB, no network, no agent. Unit-tested as arithmetic.
  - ads_funnel_service.py loads the rows and calls build_funnel_report.
  - Logan's ads_revenue_funnel tool is a thin publish wrapper over the service.

UTM SHAPE. Landing pages store {source, medium, campaign, ...}. Some reports
read {utm_source, utm_campaign}. Both are accepted; neither invents the other.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

# Lead statuses that mean a sales conversation has started (outbound or reply).
_CONVERSATION_STATUSES = frozenset({
    "contacted", "replied", "meeting", "proposal", "won", "converted",
})
# Lead statuses that already imply a meeting happened even without a meetings row.
_MEETING_STATUSES = frozenset({"meeting", "proposal", "won", "converted"})
_WON_LEAD_STATUSES = frozenset({"won", "converted"})

_GOOGLE_SOURCE_HINTS = frozenset({
    "google", "google_ads", "googleads", "adwords", "gads", "youtube",
})
_GOOGLE_MEDIUM_HINTS = frozenset({
    "cpc", "ppc", "paid", "paidsearch", "paid_search", "sem",
})


def normalize_campaign_key(name: str | None) -> str:
    """Collapse campaign names so Ads 'AI Agents - India' matches UTM 'ai-agents-india'.

    Matching is deliberate, not fuzzy: strip punctuation, lower-case, squash
    whitespace/hyphens. Do NOT stem or substring-match - that credits the wrong
    campaign when two names share a word.
    """
    raw = (name or "").strip().lower()
    if not raw:
        return ""
    raw = re.sub(r"[_\s]+", "-", raw)
    raw = re.sub(r"[^a-z0-9\-]+", "", raw)
    raw = re.sub(r"-{2,}", "-", raw).strip("-")
    return raw


def _as_utm_dict(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            import json
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


@dataclass(frozen=True)
class NormalizedUtm:
    source: str = ""
    medium: str = ""
    campaign: str = ""
    term: str = ""
    content: str = ""
    gclid: str = ""

    @property
    def campaign_key(self) -> str:
        return normalize_campaign_key(self.campaign)


def normalize_utm(utm: Any) -> NormalizedUtm:
    """Accept both landing-page keys (source/campaign) and utm_* keys."""
    d = _as_utm_dict(utm)

    def pick(*keys: str) -> str:
        for k in keys:
            v = d.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""

    return NormalizedUtm(
        source=pick("source", "utm_source"),
        medium=pick("medium", "utm_medium"),
        campaign=pick("campaign", "utm_campaign"),
        term=pick("term", "utm_term"),
        content=pick("content", "utm_content"),
        gclid=pick("gclid", "gbraid", "wbraid"),
    )


def is_google_ads_touch(utm: NormalizedUtm, *, source: str = "",
                        source_detail: str = "") -> bool:
    """True when the lead's capture metadata points at paid Google, not organic/other."""
    src = (utm.source or source or "").strip().lower().replace(" ", "_")
    med = (utm.medium or "").strip().lower().replace(" ", "_")
    detail = (source_detail or "").strip().lower()
    if utm.gclid:
        return True
    if src in _GOOGLE_SOURCE_HINTS:
        return True
    if med in _GOOGLE_MEDIUM_HINTS and (
            not src or src in _GOOGLE_SOURCE_HINTS or src in ("", "form", "landing_page")
    ):
        return True
    if "google ads" in detail or "google_ads" in detail or "adwords" in detail:
        return True
    # Campaign named in UTM with empty source - still Ads-shaped enough to attempt a join.
    if utm.campaign_key and med in _GOOGLE_MEDIUM_HINTS:
        return True
    return False


def campaign_key_for_lead(lead: dict) -> str | None:
    """The Ads campaign key this lead should join to, or None if unattributed."""
    utm = normalize_utm(lead.get("utm"))
    if utm.campaign_key:
        return utm.campaign_key
    return None


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def lead_in_window(lead: dict, *, since: datetime, until: datetime | None = None) -> bool:
    captured = _parse_ts(lead.get("captured_at") or lead.get("created_at"))
    if not captured:
        return False
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=timezone.utc)
    if captured < since:
        return False
    if until and captured > until:
        return False
    return True


UNMATCHED_KEY = "__unmatched_google__"
UNMATCHED_LABEL = "(Google Ads touch — no utm_campaign)"


@dataclass
class FunnelRow:
    """One campaign's Ads metrics joined to OrgOS CRM outcomes."""

    campaign_key: str
    campaign_name: str
    ads_status: str = ""
    spend: float = 0.0
    clicks: int = 0
    ads_conversions: float = 0.0  # Google platform conversions — NOT OrgOS leads
    leads: int = 0
    conversations: int = 0
    meetings: int = 0
    deals_won: int = 0
    revenue: float = 0.0
    unvalued_wins: int = 0

    @property
    def cpl(self) -> float | None:
        return round(self.spend / self.leads, 2) if self.leads else None

    @property
    def cost_per_meeting(self) -> float | None:
        return round(self.spend / self.meetings, 2) if self.meetings else None

    @property
    def revenue_roas(self) -> float | None:
        return round(self.revenue / self.spend, 2) if self.spend and self.revenue else None

    def as_table_row(self) -> list:
        return [
            self.campaign_name,
            self.ads_status or "—",
            round(self.spend, 2),
            self.clicks,
            round(self.ads_conversions, 2),
            self.leads,
            self.conversations,
            self.meetings,
            self.deals_won,
            round(self.revenue, 2) if self.revenue or self.deals_won else "—",
            self.cpl if self.cpl is not None else "—",
            self.cost_per_meeting if self.cost_per_meeting is not None else "—",
            self.revenue_roas if self.revenue_roas is not None else "—",
        ]


@dataclass
class FunnelReport:
    """Full Ads→Revenue window. attribution_model states what we can and cannot claim."""

    days: int
    attribution_model: str = (
        "utm_campaign (campaign join) + gclid when present (click proof / offline upload)"
    )
    rows: list[FunnelRow] = field(default_factory=list)
    google_leads_total: int = 0
    google_leads_matched: int = 0
    google_leads_unmatched: int = 0
    google_leads_with_gclid: int = 0
    non_google_leads_excluded: int = 0
    gaps: list[str] = field(default_factory=list)

    @property
    def totals(self) -> FunnelRow:
        t = FunnelRow(campaign_key="__total__", campaign_name="TOTAL")
        for r in self.rows:
            if r.campaign_key == UNMATCHED_KEY:
                # Unmatched still counts toward CRM outcomes + any spend we can't
                # place; include in totals so the founder sees the whole Google touch.
                pass
            t.spend += r.spend
            t.clicks += r.clicks
            t.ads_conversions += r.ads_conversions
            t.leads += r.leads
            t.conversations += r.conversations
            t.meetings += r.meetings
            t.deals_won += r.deals_won
            t.revenue += r.revenue
            t.unvalued_wins += r.unvalued_wins
        t.spend = round(t.spend, 2)
        t.ads_conversions = round(t.ads_conversions, 2)
        t.revenue = round(t.revenue, 2)
        return t

    def table_headers(self) -> list[str]:
        return [
            "campaign", "status", "spend", "clicks", "ads_conv",
            "leads", "conversations", "meetings", "deals_won", "revenue",
            "CPL", "cost/meeting", "rev ROAS",
        ]

    def table_rows(self) -> list[list]:
        body = [r.as_table_row() for r in self.rows]
        body.append(self.totals.as_table_row())
        return body

    def to_dict(self) -> dict:
        return {
            "days": self.days,
            "attribution_model": self.attribution_model,
            "google_leads_total": self.google_leads_total,
            "google_leads_matched": self.google_leads_matched,
            "google_leads_unmatched": self.google_leads_unmatched,
            "google_leads_with_gclid": self.google_leads_with_gclid,
            "non_google_leads_excluded": self.non_google_leads_excluded,
            "gaps": list(self.gaps),
            "campaigns": [
                {**asdict(r),
                 "cpl": r.cpl,
                 "cost_per_meeting": r.cost_per_meeting,
                 "revenue_roas": r.revenue_roas}
                for r in self.rows
            ],
            "totals": {
                **asdict(self.totals),
                "cpl": self.totals.cpl,
                "cost_per_meeting": self.totals.cost_per_meeting,
                "revenue_roas": self.totals.revenue_roas,
            },
        }


def _lead_has_conversation(lead: dict) -> bool:
    status = (lead.get("status") or "new").strip().lower()
    return status in _CONVERSATION_STATUSES


def _lead_has_meeting_stage(lead: dict) -> bool:
    status = (lead.get("status") or "new").strip().lower()
    return status in _MEETING_STATUSES


def _lead_is_won(lead: dict) -> bool:
    status = (lead.get("status") or "").strip().lower()
    return status in _WON_LEAD_STATUSES


def build_funnel_report(
    *,
    days: int,
    ads_campaigns: list[dict],
    leads: list[dict],
    meetings: list[dict],
    deals: list[dict],
) -> FunnelReport:
    """Join Ads campaign metrics to OrgOS CRM outcomes for one window.

    ads_campaigns: rows shaped like GoogleAdsApiService.campaign_period_metrics
    leads / meetings / deals: already filtered to the company (window filter on leads).
    """
    days = max(1, min(int(days or 30), 365))
    report = FunnelReport(days=days)

    by_key: dict[str, FunnelRow] = {}
    for camp in ads_campaigns or []:
        name = (camp.get("name") or "").strip() or "(unnamed campaign)"
        key = normalize_campaign_key(name)
        if not key:
            continue
        row = by_key.get(key)
        if row is None:
            row = FunnelRow(
                campaign_key=key,
                campaign_name=name,
                ads_status=str(camp.get("status") or ""),
            )
            by_key[key] = row
        row.spend = round(row.spend + float(camp.get("spend") or 0), 2)
        row.clicks += int(camp.get("clicks") or 0)
        row.ads_conversions = round(
            row.ads_conversions + float(camp.get("conversions") or 0), 2)
        # Prefer ENABLED status label if any duplicate keys collide.
        if str(camp.get("status") or "").upper() == "ENABLED":
            row.ads_status = "ENABLED"
            row.campaign_name = name

    meetings_by_lead: dict[str, list] = {}
    for m in meetings or []:
        lid = str(m.get("lead_id") or "")
        if lid:
            meetings_by_lead.setdefault(lid, []).append(m)

    deals_by_lead: dict[str, list] = {}
    for d in deals or []:
        lid = str(d.get("lead_id") or "")
        if lid:
            deals_by_lead.setdefault(lid, []).append(d)

    for lead in leads or []:
        utm = normalize_utm(lead.get("utm"))
        # A campaign UTM that matches a live Ads campaign is enough to credit, even when
        # an older form stripped source/medium.
        keyed_to_ads = bool(utm.campaign_key and utm.campaign_key in by_key)
        google = (
            is_google_ads_touch(
                utm,
                source=str(lead.get("source") or ""),
                source_detail=str(lead.get("source_detail") or ""),
            )
            or bool((lead.get("gclid") or "").strip())
            or keyed_to_ads
        )
        if not google:
            report.non_google_leads_excluded += 1
            continue

        report.google_leads_total += 1
        if utm.gclid or (lead.get("gclid") or "").strip():
            report.google_leads_with_gclid += 1
        key = campaign_key_for_lead(lead)
        if key and key in by_key:
            row = by_key[key]
            report.google_leads_matched += 1
        elif key and key not in by_key:
            # UTM names a campaign Google did not return in this window (removed / renamed).
            row = by_key.setdefault(key, FunnelRow(
                campaign_key=key,
                campaign_name=utm.campaign or key,
                ads_status="(not in Ads window)",
            ))
            report.google_leads_matched += 1
        else:
            row = by_key.setdefault(UNMATCHED_KEY, FunnelRow(
                campaign_key=UNMATCHED_KEY,
                campaign_name=UNMATCHED_LABEL,
            ))
            report.google_leads_unmatched += 1

        row.leads += 1
        if _lead_has_conversation(lead):
            row.conversations += 1

        lid = str(lead.get("id") or "")
        lead_meetings = meetings_by_lead.get(lid) or []
        if lead_meetings or _lead_has_meeting_stage(lead):
            row.meetings += 1

        won_deals = [
            d for d in (deals_by_lead.get(lid) or [])
            if (d.get("stage") or "").lower() == "won"
        ]
        if won_deals:
            row.deals_won += len(won_deals)
            for d in won_deals:
                if d.get("value") is not None:
                    try:
                        row.revenue = round(row.revenue + float(d["value"]), 2)
                    except (TypeError, ValueError):
                        row.unvalued_wins += 1
                else:
                    row.unvalued_wins += 1
        elif _lead_is_won(lead):
            # Won on the lead stage without a valued deal row - count the win, not revenue.
            row.deals_won += 1
            row.unvalued_wins += 1

    # Gaps the founder can act on - facts, not strategy essays.
    if report.google_leads_total == 0 and any(r.spend > 0 for r in by_key.values()):
        report.gaps.append(
            "Ads spent money but no leads carry Google UTM/gclid - tag final URLs with "
            "utm_source=google&utm_medium=cpc&utm_campaign=<exact campaign name>."
        )
    if report.google_leads_total and report.google_leads_with_gclid < report.google_leads_total:
        missing = report.google_leads_total - report.google_leads_with_gclid
        report.gaps.append(
            f"{missing} Google-touch lead(s) have no gclid — campaign UTM still joins them, "
            "but offline conversion upload back to Google Ads needs the click id "
            "(auto-appended on Ads final URLs; landing page now persists it)."
        )
    if report.google_leads_unmatched:
        report.gaps.append(
            f"{report.google_leads_unmatched} Google-touch lead(s) have no utm_campaign - "
            "they cannot be credited to a specific campaign."
        )
    if any(r.leads and not r.meetings for r in by_key.values() if r.campaign_key != UNMATCHED_KEY):
        report.gaps.append(
            "Some campaigns produce leads that never reach meeting - sales follow-up or "
            "offer fit, not an Ads bidding problem by default."
        )
    valued_gap = sum(r.unvalued_wins for r in by_key.values())
    if valued_gap:
        report.gaps.append(
            f"{valued_gap} won deal(s) have no stated value - revenue ROAS understates "
            "until AE records deal.value."
        )

    # Stable order: spend desc, then leads desc; unmatched last.
    rows = list(by_key.values())
    matched = [r for r in rows if r.campaign_key != UNMATCHED_KEY]
    unmatched = [r for r in rows if r.campaign_key == UNMATCHED_KEY]
    matched.sort(key=lambda r: (-r.spend, -r.leads, r.campaign_name.lower()))
    report.rows = matched + unmatched
    return report
