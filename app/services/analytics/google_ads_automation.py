"""Google Ads PPC automation — protective Tier-1 actions, Tier-2 approvals, Tier-3 never.

Daily tick (once per company local day):
  detect → reason → data → propose / auto-act → approval → execute → verify

Tier 1 (auto, protective only — reduces spend or stops waste):
  - Clear irrelevant search-term negatives
  - Pause obviously bad keywords (spend+clicks thresholds, not brand, tracking OK)

Tier 2 (founder approval):
  - Campaign pause recommendation
  - Budget change (up modestly when capped+profitable; down when CPA runaway)
  - Bid increases on clear winners

Tier 3 (never autonomous, never queued for silent spend-up):
  - Enable / launch campaign
  - Major budget increase (>50%)
  - Conversion goal / account bidding / delete

When conversion tracking is silent, zero-conversion mutates are blocked (Rule 7).
"""

from __future__ import annotations

import re
from typing import Any

from app.core.logger import get_logger
from app.core.money import money
from app.repositories.company_repository import CompanyRepository
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.memory_repository import MemoryRepository
from app.services.analytics.ads_platform_service import _run_async
from app.services.company.audit_service import AuditService
from app.services.company.company_clock import local_date
from app.services.workflow.approval_service import ApprovalService
from app.utils.provider_utils import is_provider_connected

log = get_logger(__name__)

# ── Blast-radius caps (one company, one daily pass) ───────────────────────────
MAX_NEGATIVES_PER_CAMPAIGN = 5
MAX_KEYWORD_PAUSES = 8
MAX_APPROVALS = 6
MAX_BID_CHANGES_PER_CAMPAIGN = 5

# ── Tier-1 thresholds ─────────────────────────────────────────────────────────
NEG_MIN_COST = 8.0
NEG_MIN_CLICKS = 5
KW_PAUSE_MIN_SPEND = 50.0
KW_PAUSE_MIN_CLICKS = 20

# ── Tier-2 thresholds ─────────────────────────────────────────────────────────
CAMP_PAUSE_MIN_SPEND = 200.0
CAMP_PAUSE_MIN_DAYS = 14
BID_UP_MIN_CONV = 3.0
BID_UP_MIN_CLICKS = 15
BID_UP_PCT = 0.15          # +15%
BUDGET_UP_LOST_IS = 0.35   # budget-limited
BUDGET_UP_PCT = 0.20       # +20% (modest; >50% is Tier-3)
BUDGET_DOWN_CPA_MULT = 2.0
MAJOR_BUDGET_UP_PCT = 0.50

# ── Anomaly alerts ────────────────────────────────────────────────────────────
SPEND_SPIKE_MULT = 2.0
CPA_SPIKE_MULT = 1.5
LOOKBACK_SHORT = 3
LOOKBACK_LONG = 7
LOOKBACK_AUDIT = 14

_STOP = frozenset({
    "a", "an", "the", "for", "to", "of", "and", "or", "in", "on", "with", "ai",
    "my", "our", "your", "best", "top", "free", "online", "near", "me",
})


class GoogleAdsAutomation:
    """Protective PPC loop for connected Google Ads accounts."""

    def __init__(self) -> None:
        self._companies = CompanyRepository()
        self._integrations = IntegrationRepository()
        self._memory = MemoryRepository()
        self._approvals = ApprovalService()
        self._audit = AuditService()

    # ── Entry points ──────────────────────────────────────────────────────────

    def run_for_all_companies(self, briefing_hour: int | None = None) -> dict:
        totals = {
            "companies": 0, "ran": 0, "skipped": 0,
            "tier1": 0, "tier2": 0, "alerts": 0, "errors": 0,
        }
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"ppc automation: list companies failed: {e}")
            return totals

        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            totals["companies"] += 1
            try:
                out = self.run_company(cid, company=c, force=False,
                                       briefing_hour=briefing_hour)
                if out.get("skipped"):
                    totals["skipped"] += 1
                else:
                    totals["ran"] += 1
                    totals["tier1"] += len(out.get("tier1") or [])
                    totals["tier2"] += len(out.get("tier2") or [])
                    totals["alerts"] += len(out.get("alerts") or [])
                    self._tell_founder(cid, c, out.get("alerts") or [])
            except Exception as e:
                totals["errors"] += 1
                log.warning(f"ppc automation failed for {cid}: {e}")
        if totals["ran"] or totals["tier1"] or totals["tier2"]:
            log.info(f"PPC automation: {totals}")
        return totals

    def _tell_founder(self, company_id: str, company: dict, alerts: list) -> None:
        """Put the day's findings in front of the founder. Never fatal.

        These were computed every day and delivered nowhere: `main.py` took the result of
        this pass and called `log.info` on it. Tier-2 items became approval cards the
        founder could see, and the ALERTS - tracking silent, spend spikes, a campaign that
        stopped serving - went to a log file on a server.

        The one that made this worth fixing is tracking silence. On the workspace this was
        written against, two conversion actions are switched on and neither has recorded
        anything in thirty days, so every conversion-based bid is bidding toward zero. The
        pass has known that each day for as long as it has been running. Nobody was told.

        Goes out the way every other unprompted thing Alex says goes out - chat, Slack,
        email, WhatsApp - so it lands wherever the founder already reads.
        """
        if not alerts:
            return
        try:
            from app.services.social.digest_delivery import deliver

            lines = []
            for a in alerts[:6]:
                where = f" [{a.get('campaign')}]" if a.get("campaign") else ""
                lines.append(f"- {a.get('detail')}{where}")
            more = len(alerts) - len(lines)
            body = ("Google Ads - what today's check found:\n\n" + "\n".join(lines)
                    + (f"\n\n...and {more} more." if more > 0 else "")
                    + "\n\nNothing here was changed automatically. Ask me about any of "
                      "them and I will open the account and go through it.")
            sent = deliver(
                company_id, company, body,
                header=":mag: *Google Ads*\n\n",
                subject="Google Ads: today's findings",
                kind="ads_alerts", subject_id=company_id,
            )
            log.info(f"ppc alerts for {company_id[:8]}: {len(alerts)} finding(s) -> "
                     f"{ {k: v for k, v in sent.items() if k != 'refs'} }")
        except Exception as e:
            # A finding that could not be delivered is worth a line; it must not stop the
            # pass, which has already done the useful half.
            log.warning(f"ppc alerts not delivered for {company_id[:8]}: {e}")

    def run_company(
        self,
        company_id: str,
        *,
        company: dict | None = None,
        force: bool = False,
        dry_run: bool = False,
        briefing_hour: int | None = None,
    ) -> dict:
        """Run one company's daily PPC automation pass."""
        company = company or self._companies.get_by_id(company_id) or {}
        if not is_provider_connected(self._integrations, company_id, "google_ads"):
            return {"skipped": True, "reason": "google_ads not connected"}

        if briefing_hour is not None and not force:
            from app.services.company.company_clock import is_past_local_hour
            if not is_past_local_hour(company_id, briefing_hour, company=company):
                return {"skipped": True, "reason": "before local briefing hour"}

        if not force and self._already_ran_today(company_id, company=company):
            return {"skipped": True, "reason": "already ran today"}

        result = self._evaluate(company_id, company=company, dry_run=dry_run)
        if not dry_run and not result.get("error"):
            self._mark_ran(company_id, company=company)
        return result

    # ── Core evaluate ─────────────────────────────────────────────────────────

    def _evaluate(self, company_id: str, *, company: dict, dry_run: bool) -> dict:
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        svc = GoogleAdsApiService()
        brand_tokens = self._brand_tokens(company)

        health = _run_async(svc.conversion_tracking_health(company_id, days=30))
        tracking_verdict = (health or {}).get("verdict") or "unknown"
        blind = tracking_verdict in ("nothing_enabled", "configured_but_silent")

        camps_res = _run_async(svc.campaign_period_metrics(
            company_id, days=LOOKBACK_AUDIT))
        if not camps_res.get("success"):
            return {"success": False, "error": camps_res.get("error") or "no campaign metrics",
                    "tier1": [], "tier2": [], "alerts": [], "tier3_blocked": []}

        short_res = _run_async(svc.campaign_period_metrics(
            company_id, days=LOOKBACK_SHORT))
        long_res = _run_async(svc.campaign_period_metrics(
            company_id, days=LOOKBACK_LONG))

        camps = [c for c in (camps_res.get("campaigns") or [])
                 if (c.get("status") or "").upper() == "ENABLED"]
        short_by = {(c.get("name") or ""): c for c in (short_res.get("campaigns") or [])}
        long_by = {(c.get("name") or ""): c for c in (long_res.get("campaigns") or [])}

        kw_res = _run_async(svc.keyword_performance(
            company_id, days=LOOKBACK_AUDIT, limit=80))
        keywords = [k for k in (kw_res.get("keywords") or [])
                    if (k.get("status") or "").upper() == "ENABLED"]

        terms_res = _run_async(svc.search_terms(
            company_id, days=min(LOOKBACK_AUDIT, 30), limit=120))
        terms = terms_res.get("terms") or []

        guardian = _run_async(svc.campaign_guardian(
            company_id, days=LOOKBACK_LONG))
        findings = guardian.get("findings") or [] if guardian.get("success") else []

        actions: list[dict] = []
        alerts: list[dict] = []
        tier1: list[dict] = []
        tier2: list[dict] = []
        tier3_blocked: list[dict] = []

        # Rule 7 — tracking silent comes first
        if blind:
            alerts.append(self._alert(
                "tracking_silent", None,
                f"Conversion tracking verdict: {tracking_verdict}. "
                "Zero-conversion pauses and smart-bid changes are blocked until tracking records.",
                data={"verdict": tracking_verdict, "health": {
                    k: health.get(k) for k in ("recording", "silent", "tracking_status")
                    if health.get(k) is not None
                }}))

        # What this account bills in - resolved once, then carried into every rule
        # that states a figure. These lines go out by Slack, email and WhatsApp each
        # morning, and until now every one of them said dollars about rupees.
        cur = _run_async(svc.account_currency(company_id)) or ""
        # Kept for the rules and the approval titles that are not handed `cur`.
        self._cur = cur

        # Rules 8–10 + guardian findings → alerts / Tier-2
        self._anomaly_alerts(camps, short_by, long_by, alerts, cur)
        self._guardian_alerts(findings, alerts, blind)

        # Rule 3 — negatives (Tier 1)
        self._plan_negatives(company_id, svc, camps, terms, brand_tokens,
                            actions, dry_run)

        # Rules 1, 2, 4 — keyword pause Tier1; campaign pause Tier2
        self._plan_keyword_pauses(company_id, svc, keywords, brand_tokens, blind,
                                  actions, dry_run)
        self._plan_campaign_pauses(company_id, camps, brand_tokens, blind,
                                   actions, dry_run, cur)

        # Rules 5–6 — bid up / budget (Tier 2); major budget up → Tier 3 block
        if not blind:
            self._plan_bid_ups(company_id, keywords, actions, dry_run)
            self._plan_budget_changes(company_id, camps, actions, tier3_blocked,
                                      dry_run, cur)

        # Execute planned actions under caps
        for act in actions:
            tier = act.get("tier")
            if tier == 1:
                if len(tier1) >= MAX_KEYWORD_PAUSES + MAX_NEGATIVES_PER_CAMPAIGN * 3:
                    break
                out = self._do_tier1(company_id, svc, act, dry_run)
                if out:
                    tier1.append(out)
            elif tier == 2:
                if len(tier2) >= MAX_APPROVALS:
                    continue
                out = self._do_tier2(company_id, act, dry_run)
                if out:
                    tier2.append(out)

        summary = {
            "success": True,
            "company_id": company_id,
            "dry_run": dry_run,
            "tracking": tracking_verdict,
            "blind": blind,
            "campaigns_watched": len(camps),
            "tier1": tier1,
            "tier2": tier2,
            "alerts": alerts,
            "tier3_blocked": tier3_blocked,
            "instruction": (
                "Tier-1 actions already applied (or would be, on dry_run). "
                "Tier-2 items are pending founder approval. "
                "Alerts need eyes, not silent mutation."
            ),
        }
        self._audit_pass(company_id, summary)
        return summary

    # ── Planners ──────────────────────────────────────────────────────────────

    def _plan_negatives(
        self, company_id: str, svc, camps: list, terms: list,
        brand_tokens: set[str], actions: list, dry_run: bool,
    ) -> None:
        by_camp: dict[str, list] = {}
        for t in terms:
            camp = (t.get("campaign") or "").strip()
            if not camp:
                continue
            by_camp.setdefault(camp, []).append(t)

        camp_names = {(c.get("name") or "") for c in camps}
        for camp, rows in by_camp.items():
            if camp not in camp_names:
                continue
            negs = self._waste_negative_tokens(rows, brand_tokens)
            if not negs:
                continue
            if self._deduped(company_id, f"neg:{camp}:{','.join(negs[:3])}"):
                continue
            actions.append({
                "tier": 1,
                "rule": "irrelevant_search_term",
                "action": "add_negatives",
                "campaign": camp,
                "terms": negs[:MAX_NEGATIVES_PER_CAMPAIGN],
                "reason": "Search terms spent with 0 conversions — phrase negatives reduce waste.",
                "data": {"sample_terms": [
                    {"term": r.get("term"), "cost": r.get("cost"),
                     "clicks": r.get("clicks")}
                    for r in sorted(rows, key=lambda x: -float(x.get("cost") or 0))[:5]
                    if float(r.get("conversions") or 0) <= 0
                ]},
            })

    def _plan_keyword_pauses(
        self, company_id: str, svc, keywords: list, brand_tokens: set[str],
        blind: bool, actions: list, dry_run: bool,
    ) -> None:
        if blind:
            return
        planned = 0
        by_camp: dict[str, list[str]] = {}
        evidence: dict[str, list] = {}
        for k in keywords:
            if planned >= MAX_KEYWORD_PAUSES:
                break
            text = (k.get("keyword") or "").strip()
            camp = (k.get("campaign") or "").strip()
            if not text or not camp:
                continue
            if self._is_brand(text, brand_tokens) or self._is_brand(camp, brand_tokens):
                continue
            spend = float(k.get("cost") or 0)
            clicks = float(k.get("clicks") or 0)
            conv = float(k.get("conversions") or 0)
            if conv > 0:
                continue
            if spend < KW_PAUSE_MIN_SPEND or clicks < KW_PAUSE_MIN_CLICKS:
                continue
            if self._deduped(company_id, f"kwpause:{camp}:{text.lower()}"):
                continue
            by_camp.setdefault(camp, []).append(text)
            evidence.setdefault(camp, []).append({
                "keyword": text, "cost": spend, "clicks": clicks,
                "conversions": conv, "quality_score": k.get("quality_score"),
            })
            planned += 1

        for camp, kws in by_camp.items():
            actions.append({
                "tier": 1,
                "rule": "keyword_waste",
                "action": "pause_keywords",
                "campaign": camp,
                "keywords": kws,
                "reason": (f"Keywords spent ≥{money(KW_PAUSE_MIN_SPEND, getattr(self, '_cur', ''), decimals=0)} with "
                           f"≥{KW_PAUSE_MIN_CLICKS:g} clicks and 0 conversions."),
                "data": {"keywords": evidence.get(camp) or []},
            })

    def _plan_campaign_pauses(
        self, company_id: str, camps: list, brand_tokens: set[str],
        blind: bool, actions: list, dry_run: bool, cur: str = "",
    ) -> None:
        if blind:
            return
        for c in camps:
            name = (c.get("name") or "").strip()
            if not name or self._is_brand(name, brand_tokens):
                continue
            spend = float(c.get("spend") or 0)
            conv = float(c.get("conversions") or 0)
            if conv > 0 or spend < CAMP_PAUSE_MIN_SPEND:
                continue
            if self._deduped(company_id, f"camppause:{name}"):
                continue
            actions.append({
                "tier": 2,
                "rule": "spend_without_conversions",
                "action": "pause_campaign",
                "campaign": name,
                "reason": (f"{money(spend, cur)} spent over ~{LOOKBACK_AUDIT}d with 0 conversions "
                           "and tracking is recording elsewhere — pause recommended."),
                "data": {
                    "spend": spend, "clicks": c.get("clicks"),
                    "impressions": c.get("impressions"), "conversions": conv,
                    "daily_budget": c.get("daily_budget"),
                    "days": LOOKBACK_AUDIT,
                },
                "risk_level": "high",
            })

    def _plan_bid_ups(
        self, company_id: str, keywords: list, actions: list, dry_run: bool,
    ) -> None:
        by_camp: dict[str, list] = {}
        for k in keywords:
            text = (k.get("keyword") or "").strip()
            camp = (k.get("campaign") or "").strip()
            bid = k.get("bid")
            conv = float(k.get("conversions") or 0)
            clicks = float(k.get("clicks") or 0)
            cpa = k.get("cpa")
            if not text or not camp or not bid:
                continue
            cur = getattr(self, "_cur", "")
            if conv < BID_UP_MIN_CONV or clicks < BID_UP_MIN_CLICKS:
                continue
            # Prefer winners: has CPA and conversions
            if cpa is None:
                continue
            qs = k.get("quality_score")
            if qs is not None and qs < 5:
                continue
            new_bid = round(float(bid) * (1 + BID_UP_PCT), 2)
            if new_bid <= float(bid):
                continue
            if self._deduped(company_id, f"bidup:{camp}:{text.lower()}"):
                continue
            bucket = by_camp.setdefault(camp, [])
            if len(bucket) >= MAX_BID_CHANGES_PER_CAMPAIGN:
                continue
            bucket.append({
                "keyword": text,
                "new_bid": new_bid,
                "reason": (f"Winner: {conv:g} conv, CPA {money(cpa, cur)}, "
                           f"bid {money(bid, cur)} → {money(new_bid, cur)}"),
            })

        for camp, changes in by_camp.items():
            actions.append({
                "tier": 2,
                "rule": "keyword_winner_bid_up",
                "action": "request_bid_changes",
                "campaign": camp,
                "changes": changes,
                "reason": "Strong converters with room to bid up (+15%).",
                "data": {"changes": changes},
                "risk_level": "high",
            })


    def _plan_budget_changes(
        self, company_id: str, camps: list, actions: list,
        tier3_blocked: list, dry_run: bool, cur: str = "",
    ) -> None:
        for c in camps:
            name = (c.get("name") or "").strip()
            budget = c.get("daily_budget")
            if not name or not budget or float(budget) <= 0:
                continue
            budget = float(budget)
            spend = float(c.get("spend") or 0)
            conv = float(c.get("conversions") or 0)
            lost = float(c.get("lost_is_budget") or 0)
            # lost_is may already be a percent (0-100) or share (0-1)
            if lost > 1:
                lost = lost / 100.0
            cpa = c.get("cpa")

            # Budget up when capped + converting
            if conv > 0 and lost >= BUDGET_UP_LOST_IS:
                pct = BUDGET_UP_PCT
                new_budget = round(budget * (1 + pct), 2)
                if pct >= MAJOR_BUDGET_UP_PCT:
                    tier3_blocked.append({
                        "rule": "major_budget_increase",
                        "campaign": name,
                        "detail": (f"Would raise {money(budget, cur, decimals=0)} → "
                                   f"{money(new_budget, cur, decimals=0)} (≥50%) — Tier 3, never auto."),
                    })
                    continue
                if self._deduped(company_id, f"budgetup:{name}"):
                    continue
                actions.append({
                    "tier": 2,
                    "rule": "budget_capped_profitable",
                    "action": "set_campaign_budget",
                    "campaign": name,
                    "daily_budget": new_budget,
                    "was_budget": budget,
                    "reason": (f"Losing {lost * 100:.0f}% IS to budget while converting "
                               f"({conv:g} conv). Propose +{int(pct * 100)}%."),
                    "data": {"was": budget, "proposed": new_budget, "lost_is_budget": lost,
                             "conversions": conv, "spend": spend, "cpa": cpa},
                    "risk_level": "high",
                })
                continue

            # Budget down when CPA looks runaway vs spend (no target CPA → use account heuristic)
            if conv > 0 and cpa and spend >= 100:
                # Without business target CPA we only flag extreme outliers via guardian;
                # modest down only if util high and CPA elevated vs conversion value.
                value = float(c.get("conversion_value") or 0)
                if value > 0 and spend > value * BUDGET_DOWN_CPA_MULT:
                    new_budget = round(budget * 0.7, 2)
                    if new_budget < 1 or self._deduped(company_id, f"budgetdown:{name}"):
                        continue
                    actions.append({
                        "tier": 2,
                        "rule": "cpa_runaway_budget_down",
                        "action": "set_campaign_budget",
                        "campaign": name,
                        "daily_budget": new_budget,
                        "was_budget": budget,
                        "reason": (f"Spend {money(spend, cur)} vs value {money(value, cur)} "
                                   f"(>{BUDGET_DOWN_CPA_MULT:g}x). Propose budget cut."),
                        "data": {"was": budget, "proposed": new_budget,
                                 "spend": spend, "value": value, "cpa": cpa},
                        "risk_level": "high",
                    })

    def _anomaly_alerts(
        self, camps: list, short_by: dict, long_by: dict, alerts: list,
        cur: str = "",
    ) -> None:
        for c in camps:
            name = (c.get("name") or "").strip()
            if not name:
                continue
            s = short_by.get(name) or {}
            L = long_by.get(name) or {}
            spend_s = float(s.get("spend") or 0)
            spend_l = float(L.get("spend") or 0)
            expected_short = (spend_l / LOOKBACK_LONG) * LOOKBACK_SHORT if spend_l else 0
            if (spend_s >= 40 and expected_short > 0
                    and spend_s >= expected_short * SPEND_SPIKE_MULT):
                alerts.append(self._alert(
                    "spend_spike", name,
                    f"{money(spend_s, cur)} in {LOOKBACK_SHORT}d vs ~{money(expected_short, cur)} expected "
                    f"from {LOOKBACK_LONG}d pace — investigate before changing bids.",
                    data={"spend_short": spend_s, "expected": round(expected_short, 2),
                          "spend_long": spend_l}))

            cpa_s = s.get("cpa")
            cpa_l = L.get("cpa")
            conv_s = float(s.get("conversions") or 0)
            if (cpa_s and cpa_l and conv_s >= 2
                    and float(cpa_s) >= float(cpa_l) * CPA_SPIKE_MULT):
                alerts.append(self._alert(
                    "cpa_spike", name,
                    f"CPA {money(cpa_s, cur)} ({LOOKBACK_SHORT}d) vs "
                    f"{money(cpa_l, cur)} ({LOOKBACK_LONG}d). Investigate search terms "
                    "before pausing or re-bidding.",
                    data={"cpa_short": cpa_s, "cpa_long": cpa_l, "conversions_short": conv_s}))

            # Rule 10 — stopped serving (enabled, no impressions in window, has budget)
            imps = float(c.get("impressions") or 0)
            budget = c.get("daily_budget")
            if budget and imps <= 0 and float(c.get("spend") or 0) <= 0:
                alerts.append(self._alert(
                    "stopped_serving", name,
                    "Enabled campaign with budget but no impressions in the window — "
                    "check bidding, policy, targeting, or ads approval.",
                    data={"daily_budget": budget, "status": c.get("status")}))

    def _guardian_alerts(self, findings: list, alerts: list, blind: bool) -> None:
        for f in findings:
            rule = f.get("rule") or "guardian"
            if rule == "tracking_not_recording":
                continue  # already handled
            sev = f.get("severity") or "info"
            if sev == "info" and rule in ("too_early", "landing_page_note"):
                continue
            alerts.append(self._alert(
                rule, f.get("campaign"),
                f.get("detail") or f.get("recommend") or rule,
                data={"recommend": f.get("recommend"), "severity": sev,
                      "blind": blind}))

    # ── Executors ─────────────────────────────────────────────────────────────

    def _do_tier1(self, company_id: str, svc, act: dict, dry_run: bool) -> dict | None:
        action = act.get("action")
        camp = act.get("campaign") or ""
        payload = {
            "tier": 1, "rule": act.get("rule"), "action": action,
            "campaign": camp, "reason": act.get("reason"), "data": act.get("data"),
            "proposed": True, "dry_run": dry_run,
        }
        if dry_run:
            self._trail(company_id, "ppc_tier1_proposed", payload)
            return {**payload, "status": "dry_run"}

        if action == "add_negatives":
            terms = act.get("terms") or []
            out = _run_async(svc.add_negative_keywords(
                company_id, campaign_name=camp, terms=terms))
            payload["execution"] = out
            payload["status"] = "applied" if out.get("success") else "failed"
            if out.get("success"):
                self._mark_dedupe(company_id,
                                 f"neg:{camp}:{','.join(terms[:3])}")
            self._trail(company_id, "ppc_tier1_negatives", payload,
                        reversible=True)
            return payload

        if action == "pause_keywords":
            kws = act.get("keywords") or []
            out = _run_async(svc.pause_keywords(
                company_id, campaign_name=camp, keywords=kws))
            payload["execution"] = {
                "success": out.get("success"),
                "paused": out.get("paused"),
                "verified": out.get("verified"),
                "error": out.get("error"),
            }
            payload["status"] = "applied" if out.get("success") else "failed"
            if out.get("success"):
                for k in kws:
                    self._mark_dedupe(company_id, f"kwpause:{camp}:{k.lower()}")
            self._trail(company_id, "ppc_tier1_pause_keywords", payload,
                        reversible=True)
            return payload
        return None

    def _do_tier2(self, company_id: str, act: dict, dry_run: bool) -> dict | None:
        action = act.get("action")
        camp = act.get("campaign") or ""
        base = {
            "tier": 2, "rule": act.get("rule"), "action": action,
            "campaign": camp, "reason": act.get("reason"), "data": act.get("data"),
            "dry_run": dry_run,
        }
        if dry_run:
            self._trail(company_id, "ppc_tier2_proposed", base)
            return {**base, "status": "dry_run"}

        if action == "request_bid_changes":
            from app.services.ads_bid_change import request_bid_changes
            result, meta = request_bid_changes(
                company_id=company_id,
                args={"campaign_name": camp, "changes": act.get("changes") or []},
                created_by="ppc_automation",
                role="google_ads_manager",
            )
            base["execution"] = result
            base["approval_id"] = result.get("approval_id") or meta.get("approval_id")
            base["status"] = ("pending_approval" if result.get("success")
                              else "failed")
            if result.get("success"):
                for ch in act.get("changes") or []:
                    self._mark_dedupe(
                        company_id,
                        f"bidup:{camp}:{(ch.get('keyword') or '').lower()}")
            self._trail(company_id, "ppc_tier2_bid_change", base)
            return base

        if action == "pause_campaign":
            approval = self._approvals.request_approval(
                company_id=company_id,
                title=f"Pause Google Ads campaign '{camp}'?",
                type="ads_campaign_pause",
                payload={
                    "platform": "google_ads",
                    "campaign_name": camp,
                    "reason": act.get("reason"),
                    "data": act.get("data") or {},
                    "summary": act.get("reason"),
                },
                risk_level=act.get("risk_level") or "high",
                created_by="ppc_automation",
            )
            if not approval:
                return {**base, "status": "failed", "error": "approval create failed"}
            self._mark_dedupe(company_id, f"camppause:{camp}")
            base["approval_id"] = approval.get("id")
            base["status"] = "pending_approval"
            self._trail(company_id, "ppc_tier2_campaign_pause", base)
            return base

        if action == "set_campaign_budget":
            was = act.get("was_budget")
            now = act.get("daily_budget")
            direction = "raise" if (was and now and float(now) > float(was)) else "cut"
            cur = getattr(self, "_cur", "")
            approval = self._approvals.request_approval(
                company_id=company_id,
                title=(f"{'Raise' if direction == 'raise' else 'Cut'} budget on "
                       f"'{camp}': {money(was, cur, decimals=0)} → {money(now, cur, decimals=0)}/day"),
                type="ads_budget_change",
                payload={
                    "platform": "google_ads",
                    "campaign_name": camp,
                    "was_budget": was,
                    "daily_budget": now,
                    "currency": cur or None,
                    "reason": act.get("reason"),
                    "data": act.get("data") or {},
                    "summary": act.get("reason"),
                },
                risk_level=act.get("risk_level") or "high",
                created_by="ppc_automation",
            )
            if not approval:
                return {**base, "status": "failed", "error": "approval create failed"}
            key = f"budget{'up' if direction == 'raise' else 'down'}:{camp}"
            self._mark_dedupe(company_id, key)
            base["approval_id"] = approval.get("id")
            base["status"] = "pending_approval"
            self._trail(company_id, "ppc_tier2_budget_change", base)
            return base
        return None

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _alert(rule: str, campaign: str | None, detail: str, *, data: dict | None = None) -> dict:
        return {"rule": rule, "campaign": campaign, "detail": detail, "data": data or {}}

    @staticmethod
    def _waste_negative_tokens(terms: list[dict], brand_tokens: set[str]) -> list[str]:
        counts: dict[str, float] = {}
        for t in terms:
            if float(t.get("conversions") or 0) > 0:
                continue
            if float(t.get("cost") or 0) < NEG_MIN_COST:
                continue
            if float(t.get("clicks") or 0) < NEG_MIN_CLICKS:
                continue
            for tok in re.findall(r"[a-z0-9]+", (t.get("term") or "").lower()):
                if len(tok) < 3 or tok in _STOP or tok in brand_tokens:
                    continue
                counts[tok] = counts.get(tok, 0) + float(t.get("cost") or 0)
        return [w for w, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:12]]

    def _brand_tokens(self, company: dict) -> set[str]:
        name = (company.get("name") or company.get("brand_name") or "").lower()
        tokens = {t for t in re.findall(r"[a-z0-9]+", name) if len(t) >= 3}
        # Common brand-ish campaign labels
        tokens.update({"brand", "branded"})
        return tokens

    @staticmethod
    def _is_brand(text: str, brand_tokens: set[str]) -> bool:
        parts = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
        return bool(parts & brand_tokens)

    def _already_ran_today(self, company_id: str, *, company: dict | None = None) -> bool:
        try:
            today = local_date(company_id, company=company)
            rows = self._memory.get_by_type(company_id, "ppc_automation_run", limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == today
        except Exception:
            return False

    def _mark_ran(self, company_id: str, *, company: dict | None = None) -> None:
        try:
            self._memory.save(
                company_id, "ppc_automation_run", title=None,
                content=local_date(company_id, company=company),
                source="ppc_automation")
        except Exception as e:
            log.debug(f"ppc mark_ran skipped: {e}")

    def _deduped(self, company_id: str, key: str) -> bool:
        """True if this exact action fingerprint already ran today."""
        try:
            today = local_date(company_id)
            needle = f"{today}|{key}"
            rows = self._memory.get_by_type(company_id, "ppc_automation_dedupe", limit=40)
            return any((r.get("content") or "").strip() == needle for r in rows)
        except Exception:
            return False

    def _mark_dedupe(self, company_id: str, key: str) -> None:
        try:
            today = local_date(company_id)
            self._memory.save(
                company_id, "ppc_automation_dedupe", title=None,
                content=f"{today}|{key}", source="ppc_automation")
        except Exception as e:
            log.debug(f"ppc dedupe mark skipped: {e}")

    def _trail(self, company_id: str, action_type: str, payload: dict,
               *, reversible: bool = False) -> None:
        try:
            self._audit.log(
                company_id,
                action_type,
                (payload.get("reason") or action_type)[:500],
                actor_type="system",
                actor_name="ppc_automation",
                entity_type="google_ads_campaign",
                entity_id=payload.get("campaign"),
                payload=payload,
                reversible=reversible,
            )
        except Exception as e:
            log.debug(f"ppc audit trail skipped: {e}")

    def _audit_pass(self, company_id: str, summary: dict) -> None:
        try:
            self._audit.log(
                company_id,
                "ppc_automation_pass",
                (f"PPC automation: {len(summary.get('tier1') or [])} tier1, "
                 f"{len(summary.get('tier2') or [])} tier2, "
                 f"{len(summary.get('alerts') or [])} alerts"),
                actor_type="system",
                actor_name="ppc_automation",
                entity_type="google_ads",
                payload={
                    "tracking": summary.get("tracking"),
                    "blind": summary.get("blind"),
                    "tier1_count": len(summary.get("tier1") or []),
                    "tier2_count": len(summary.get("tier2") or []),
                    "alerts_count": len(summary.get("alerts") or []),
                    "tier3_blocked": summary.get("tier3_blocked") or [],
                },
            )
        except Exception as e:
            log.debug(f"ppc pass audit skipped: {e}")


def run_ppc_automation_tool(agent, *, dry_run: bool = False, force: bool = True) -> tuple[dict, dict]:
    """Agent-facing wrapper — same pass the heartbeat runs, on demand."""
    blocked = agent._require_connected()
    if blocked:
        return blocked
    out = GoogleAdsAutomation().run_company(
        agent.company_id, force=force, dry_run=bool(dry_run))
    return (out, {"type": "ppc_automation_run",
                  "tier1": len(out.get("tier1") or []),
                  "tier2": len(out.get("tier2") or []),
                  "alerts": len(out.get("alerts") or []),
                  "dry_run": bool(dry_run)})
