"""
Google Ads API through Pipedream's Connect Proxy.

Pipedream's prebuilt google_ads components do not exist (every call 404s), so this
talks to the Google Ads REST API directly and lets the proxy inject the customer's
OAuth token. Two things the proxy does NOT do for us:

  - the `developer-token` header, which identifies Zavorik AI (not the customer) and is
    mandatory on every Google Ads call. Custom headers only reach the target when
    prefixed with `x-pd-proxy-`; sent plainly they are dropped and Google answers
    DEVELOPER_TOKEN_PARAMETER_MISSING.
  - the customer id, which we resolve per company and cache.

Failures return None / an error dict - never a fabricated or stale figure - because
callers use this to decide whether real money is being spent.
"""

from __future__ import annotations

import asyncio
import base64
import re

import httpx

from app.core.config import (
    GOOGLE_ADS_DEVELOPER_TOKEN, GOOGLE_ADS_API_VERSION,
    PIPEDREAM_PROJECT_ID, PIPEDREAM_ENVIRONMENT,
)
from app.core.http_client import get_client
from app.core.logger import get_logger
from app.core.money import money
from app.repositories.integration_repository import IntegrationRepository
from app.utils.provider_utils import resolve_connected_integration

log = get_logger(__name__)

_PD = "https://api.pipedream.com/v1"
_ADS = "https://googleads.googleapis.com"


#: Google bills in whole units of 10,000 micros and rejects anything else OUTRIGHT -
#: NON_MULTIPLE_OF_MINIMUM_CURRENCY_UNIT on a budget, VALUE_NOT_MULTIPLE_OF_BILLABLE_UNIT
#: on a bid. Not a warning; the entire mutate fails and no campaign is created.
#:
#: EVERY money field has to pass through here, which is why it is one function and not a
#: line inside the budget helper. It was a line inside the budget helper, the budget was
#: rounded, and the ad group's cpc bid - derived from the budget, so equally fractional -
#: still went out at 333,400 and failed the whole create. A rule applied to one of two
#: money fields reads exactly like a rule that does not work.
_BILLABLE_UNIT = 10_000


def _billable(micros) -> int:
    """Round a micro amount onto Google's billable unit, never below one unit."""
    return max(int(round(float(micros) / _BILLABLE_UNIT)) * _BILLABLE_UNIT, _BILLABLE_UNIT)


#: How a campaign decides what to pay, and what each strategy needs to work.
#:
#: THE PAIRING IS THE POINT. Every "smart" strategy here optimises toward conversions, so
#: on an account that counts none it optimises toward a number that never moves - Google
#: keeps bidding, the budget keeps going, and the thing it is steering by is always zero.
#: That failure is invisible: the campaign looks modern and runs perfectly.
#:
#: So each strategy carries whether it NEEDS conversion tracking, and the create refuses
#: the combination rather than producing a campaign that cannot work. Manual CPC is the
#: honest default for an account with nothing to measure - it bids on clicks, which is a
#: thing that definitely happens.
BID_STRATEGIES = {
    "manual_cpc": {
        "needs_conversions": False,
        "label": "Manual CPC - you set the price per click",
        "field": "manualCpc", "value": {"enhancedCpcEnabled": False},
    },
    "maximize_clicks": {
        "needs_conversions": False,
        "label": "Maximize Clicks - most visits for the budget",
        "field": "targetSpend", "value": {},
    },
    "maximize_conversions": {
        "needs_conversions": True,
        "label": "Maximize Conversions - most conversions for the budget",
        "field": "maximizeConversions", "value": {},
    },
    "target_cpa": {
        "needs_conversions": True,
        "label": "Target CPA - as many conversions as possible at a target cost",
        "field": "maximizeConversions", "value": {},   # target rides in the value
    },
    "maximize_conversion_value": {
        "needs_conversions": True,
        "label": "Maximize Conversion Value - most revenue for the budget",
        "field": "maximizeConversionValue", "value": {},
    },
}


def _bidding_config(strategy: str, target_cpa=None) -> tuple[str, dict, dict]:
    """(strategy_key, the campaign field Google wants, the spec). Falls back to manual."""
    key = (strategy or "manual_cpc").strip().lower().replace("-", "_").replace(" ", "_")
    spec = BID_STRATEGIES.get(key)
    if not spec:
        key, spec = "manual_cpc", BID_STRATEGIES["manual_cpc"]
    value = dict(spec["value"])
    if key == "target_cpa" and target_cpa is not None:
        from app.utils.money import parse_money
        amount, _ = parse_money(target_cpa)
        if amount and amount > 0:
            value["targetCpaMicros"] = _billable(amount * 1_000_000)
    return key, {spec["field"]: value}, spec


def _u64(url: str) -> str:
    return base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _date_where(days: int) -> str:
    """The GAQL date filter for the last N days, ending yesterday.

    Google offers LAST_7_DAYS / LAST_14_DAYS / LAST_30_DAYS and nothing else, so any other
    window has to be spelled out. Yesterday is the end because today is a partial day, and
    a partial day quietly drags every rate in the report down.
    """
    days = max(1, min(int(days or 30), 365))
    if days in (7, 14, 30):
        return f"segments.date DURING LAST_{days}_DAYS"
    from datetime import date, timedelta
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    return f"segments.date BETWEEN '{start}' AND '{end}'"


def _n0(v) -> float:
    """A metric Google omitted is a zero. Distinct from _num, which returns None for a
    missing value on purpose - "no bid set" and "a bid of zero" are different facts, but a
    keyword with no impressions genuinely had none."""
    n = _num(v)
    return n if n is not None else 0.0


def _share_pct(v):
    """Impression-share fields arrive as fractions (0-1) or already missing."""
    n = _num(v)
    if n is None:
        return None
    # Google sometimes returns already-scaled percentages; keep 0-1 as %.
    if 0 <= n <= 1.5:
        return round(n * 100, 1)
    return round(n, 1)


class GoogleAdsApiService:

    def __init__(self):
        self._integrations = IntegrationRepository()
        self._customer_cache: dict[str, str] = {}

    def configured(self) -> bool:
        if not GOOGLE_ADS_DEVELOPER_TOKEN:
            return False
        try:
            from app.services.analytics.google_ads_oauth_service import GoogleAdsOAuthService
            if GoogleAdsOAuthService().configured():
                return True
        except Exception:
            pass
        return bool(PIPEDREAM_PROJECT_ID)

    # ── plumbing ──────────────────────────────────────────────────────────────

    def _account(self, company_id: str) -> tuple[str | None, str]:
        _, integ = resolve_connected_integration(self._integrations, company_id, "google_ads")
        if not integ:
            return None, company_id
        cfg = integ.get("config") or {}
        return integ.get("connection_id"), (cfg.get("pipedream_external_user_id") or company_id)

    async def _pd_token(self) -> str:
        from app.services.integrations.integration_action_service import IntegrationActionService
        return await IntegrationActionService().access_token()

    async def _call(self, company_id: str, method: str, path: str,
                    json_body: dict | None = None,
                    login_customer_id: str | None = None) -> tuple[int, dict]:
        if not GOOGLE_ADS_DEVELOPER_TOKEN:
            return 0, {"error": "GOOGLE_ADS_DEVELOPER_TOKEN not set"}

        # Preferred path: our own OAuth client, whose Cloud project matches the developer
        # token. Falls back to the Connect Proxy only when direct OAuth isn't set up -
        # that path reaches Google but is refused with DEVELOPER_TOKEN_PROHIBITED.
        direct = await self._direct_token(company_id)
        if direct:
            return await self._call_direct(direct, method, path, json_body, login_customer_id)

        account_id, eu = self._account(company_id)
        if not account_id:
            return 0, {"error": "google_ads not connected"}
        if not GOOGLE_ADS_DEVELOPER_TOKEN:
            return 0, {"error": "GOOGLE_ADS_DEVELOPER_TOKEN not set"}

        target = f"{_ADS}/{GOOGLE_ADS_API_VERSION}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {await self._pd_token()}",
            "x-pd-environment": PIPEDREAM_ENVIRONMENT,
            # Only x-pd-proxy-* headers are forwarded to the target.
            "x-pd-proxy-developer-token": GOOGLE_ADS_DEVELOPER_TOKEN,
        }
        if login_customer_id:
            headers["x-pd-proxy-login-customer-id"] = login_customer_id

        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.request(
                method,
                f"{_PD}/connect/{PIPEDREAM_PROJECT_ID}/proxy/{_u64(target)}",
                params={"external_user_id": eu, "account_id": account_id},
                headers=headers,
                json=json_body,
            )
        try:
            body = r.json() if r.content else {}
        except Exception:
            body = {"_raw": r.text[:400]}
        return r.status_code, (body if isinstance(body, dict) else {"_list": body})

    async def _direct_token(self, company_id: str) -> str | None:
        try:
            from app.services.analytics.google_ads_oauth_service import GoogleAdsOAuthService
            oauth = getattr(self, "_oauth", None) or GoogleAdsOAuthService()
            self._oauth = oauth
            return await oauth.access_token(company_id) if oauth.configured() else None
        except Exception as e:
            log.warning(f"google ads direct oauth unavailable: {e}")
            return None

    async def _call_direct(self, access_token: str, method: str, path: str,
                           json_body: dict | None, login_customer_id: str | None
                           ) -> tuple[int, dict]:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "developer-token": GOOGLE_ADS_DEVELOPER_TOKEN,
            "Content-Type": "application/json",
        }
        if login_customer_id:
            headers["login-customer-id"] = login_customer_id
        url = f"{_ADS}/{GOOGLE_ADS_API_VERSION}/{path.lstrip('/')}"
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.request(method, url, headers=headers, json=json_body)
        try:
            body = r.json() if r.content else {}
        except Exception:
            body = {"_raw": r.text[:400]}
        return r.status_code, (body if isinstance(body, dict) else {"_list": body})

    @staticmethod
    def _error_of(body: dict) -> str:
        """Google Ads buries the useful part several levels down - and searchStream
        wraps the whole response in an array, so the error hides one level deeper
        again. Digging it out is what separates a real diagnosis (CUSTOMER_NOT_ENABLED)
        from a useless 'unknown error'."""
        candidates = [body]
        if isinstance(body.get("_list"), list):
            candidates = [c for c in body["_list"] if isinstance(c, dict)] or candidates
        for cand in candidates:
            err = cand.get("error") or {}
            if isinstance(err, str):
                return err
            if not isinstance(err, dict):
                continue
            try:
                for d in (err.get("details") or []):
                    for e in (d.get("errors") or []):
                        code = e.get("errorCode") or {}
                        label = next(iter(code.values()), "") if isinstance(code, dict) else ""
                        msg = str(e.get("message", "") or "")
                        extra = GoogleAdsApiService._policy_detail(e)
                        # Google's own sentence here is "A policy was violated. See
                        # PolicyViolationDetails for more detail." Once we HAVE those
                        # details, repeating the pointer to them is noise in front of the
                        # answer, so the detail replaces it rather than trailing it.
                        if extra and "PolicyViolationDetails" in msg:
                            msg = ""
                        return " ".join(x for x in (f"{label}:", msg, extra) if x).strip(": ")
            except Exception:
                pass
            if err.get("message"):
                return str(err["message"])
        return "unknown error"

    @staticmethod
    def _policy_detail(e: dict) -> str:
        """The part of a policy refusal a person can actually act on.

        "A policy was violated. See PolicyViolationDetails" is what the founder used to be
        shown, and there is nothing to do with it - it does not say which words, which ad,
        or which rule. Google already sent all three one level down: the violating text,
        the policy's public name, and any topic (CAPITALIZATION, and so on) that got the ad
        disapproved. Rewriting one headline is a two-minute fix once you know WHICH one.
        """
        d = e.get("details") or {}
        out = []
        pv = d.get("policyViolationDetails") or {}
        if pv:
            text = ((pv.get("key") or {}).get("violatingText") or "").strip()
            name = (pv.get("externalPolicyName")
                    or (pv.get("key") or {}).get("policyName") or "").strip()
            desc = (pv.get("externalPolicyDescription") or "").strip()
            if text:
                out.append(f'the text "{text}" breaks' + (f" {name}" if name else " a policy"))
            elif name:
                out.append(f"breaks {name}")
            if desc:
                out.append(desc)
            if pv.get("isExemptible"):
                out.append("(exemption can be requested in Google Ads)")
        pf = d.get("policyFindingDetails") or {}
        topics = [t for t in (pf.get("policyTopicEntries") or []) if t.get("topic")]
        if topics:
            out.append("flagged: " + ", ".join(
                f"{t['topic']} ({str(t.get('type') or '').lower()})".strip() for t in topics))
        return " - ".join(out)

    async def customer_id(self, company_id: str) -> str | None:
        """The ad account we act on. Cached - it does not change between calls."""
        if company_id in self._customer_cache:
            return self._customer_cache[company_id]
        # Prefer an explicitly chosen customer id on the integration config.
        _, integ = resolve_connected_integration(self._integrations, company_id, "google_ads")
        cfg = (integ or {}).get("config") or {}
        pinned = str(cfg.get("google_ads_customer_id") or cfg.get("customer_id") or "").strip()
        if pinned.isdigit():
            self._customer_cache[company_id] = pinned
            return pinned
        st, body = await self._call(company_id, "GET", "customers:listAccessibleCustomers")
        if st != 200:
            log.warning(f"google_ads listAccessibleCustomers failed ({st}): {self._error_of(body)}")
            return None
        names = body.get("resourceNames") or []
        if not names:
            return None
        cid = names[0].split("/")[-1]          # "customers/1234567890"
        self._customer_cache[company_id] = cid
        return cid

    # ── reporting ─────────────────────────────────────────────────────────────

    async def campaign_metrics(self, company_id: str, campaign_name: str = "") -> dict | None:
        """Today's spend/conversions/CPA/ROAS. None if we could not read them."""
        cid = await self.customer_id(company_id)
        if not cid:
            return None

        where = ""
        if campaign_name:
            safe = campaign_name.replace("'", "")
            where = f" AND campaign.name LIKE '%{safe}%'"
        gaql = (
            "SELECT campaign.id, campaign.name, campaign.status, "
            "metrics.cost_micros, metrics.conversions, metrics.conversions_value, "
            "metrics.clicks, metrics.impressions, metrics.ctr "
            "FROM campaign WHERE segments.date DURING TODAY"
            f"{where}"
        )
        st, body = await self._call(company_id, "POST", f"customers/{cid}/googleAds:searchStream",
                                    {"query": gaql}, login_customer_id=cid)
        if st != 200:
            log.warning(f"google_ads searchStream failed ({st}): {self._error_of(body)}")
            return None

        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        if not rows:
            return {}

        spend = conv = conv_value = clicks = impressions = 0.0
        for r in rows:
            m = r.get("metrics") or {}
            spend += (_num(m.get("costMicros")) or 0) / 1_000_000
            conv += _num(m.get("conversions")) or 0
            conv_value += _num(m.get("conversionsValue")) or 0
            clicks += _num(m.get("clicks")) or 0
            impressions += _num(m.get("impressions")) or 0

        return {
            "spend_today": round(spend, 2),
            "conversions": round(conv, 2),
            "cpa": round(spend / conv, 2) if conv else None,
            "roas": round(conv_value / spend, 2) if spend else None,
            "ctr": round(clicks / impressions * 100, 2) if impressions else None,
            "clicks": int(clicks),
            "impressions": int(impressions),
            "platform": "google_ads",
            "source_action": "googleAds:searchStream",
        }

    # ── the safety net ────────────────────────────────────────────────────────

    async def pause_campaign(self, company_id: str, campaign_name: str) -> dict:
        """Stop the spend. This is the call the Guardian depends on."""
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        safe = (campaign_name or "").replace("'", "")
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT campaign.id, campaign.name FROM campaign "
                      f"WHERE campaign.name LIKE '%{safe}%' AND campaign.status = 'ENABLED'"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        ids = [(r.get("campaign") or {}).get("id") for r in rows]
        ids = [i for i in ids if i]
        if not ids:
            return {"success": False, "error": f"no enabled campaign matching '{campaign_name}'"}

        operations = [
            {"update": {"resourceName": f"customers/{cid}/campaigns/{i}", "status": "PAUSED"},
             "updateMask": "status"}
            for i in ids
        ]
        st, body = await self._call(company_id, "POST", f"customers/{cid}/campaigns:mutate",
                                    {"operations": operations}, login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}
        # Read every one of them back. Pausing is the safety primitive the guardian rules
        # will lean on, so "it says it paused" is not good enough - it has to BE paused.
        still_on = []
        for i in ids:
            got = await self._verify_campaign(company_id, cid, i)
            if got.get("status") != "PAUSED":
                still_on.append(str(i))
        out = {"success": True, "paused": len(ids),
               "campaigns": [str(i) for i in ids], "customer_id": cid,
               "verified": not still_on}
        if still_on:
            out["problem"] = ("Google accepted the pause but these are still not PAUSED: "
                              + ", ".join(still_on) + " - say so rather than reporting "
                              "them stopped, and check them in Google Ads")
        return out

    async def list_campaigns(self, company_id: str) -> dict:
        """Every campaign in the account, with its status and what it is set to spend.

        The founder could not previously be told what they HAVE. Metrics came back as one
        aggregate, so "how are my campaigns doing" was answerable and "which campaigns do I
        have" was not - and an account is where the answer to the second one lives.

        Read-only, and returns what is there rather than what should be: a paused campaign
        with a budget is a real thing to know about, and it is exactly what an aggregate of
        zero spend hides.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT campaign.id, campaign.name, campaign.status, "
                      "campaign.advertising_channel_type, campaign_budget.amount_micros "
                      "FROM campaign WHERE campaign.status != 'REMOVED' "
                      "ORDER BY campaign.name"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        out = []
        for r in rows:
            c = r.get("campaign") or {}
            micros = _num((r.get("campaignBudget") or {}).get("amountMicros"))
            out.append({
                "id": str(c.get("id") or ""),
                "name": c.get("name"),
                "status": c.get("status"),
                "type": c.get("advertisingChannelType"),
                "daily_budget": round(micros / 1_000_000, 2) if micros else None,
            })
        live = [c for c in out if c["status"] == "ENABLED"]
        return {"success": True, "customer_id": cid, "campaigns": out,
                "total": len(out), "enabled": len(live),
                "instruction": (
                    "These are the REAL campaigns in the account. Say how many are live and "
                    "how many are paused, and name them. A PAUSED campaign spends nothing "
                    "even though it has a budget - if one is paused that the founder thinks "
                    "is running, that is the most useful thing on this list."
                    if out else
                    "The account has no campaigns yet. Say so plainly.")}

    async def campaign_period_metrics(self, company_id: str, days: int = 7,
                                      campaign_name: str = "") -> dict:
        """Per-campaign spend / clicks / conversions for a reporting window.

        `campaign_metrics` is today's snapshot for live ops. Reports need a closed window
        (LAST_7_DAYS etc.) with every campaign's row so top/worst and budget utilization
        can be computed without inventing figures.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        days = max(1, min(int(days or 7), 365))
        where = [_date_where(days), "campaign.status != 'REMOVED'"]
        if (campaign_name or "").strip():
            where.append(
                f"campaign.name LIKE '%{campaign_name.replace(chr(39), '')}%'")
        rows = await self._rows(
            company_id, cid,
            "SELECT campaign.id, campaign.name, campaign.status, "
            "campaign.advertising_channel_type, campaign_budget.amount_micros, "
            "metrics.cost_micros, metrics.impressions, metrics.clicks, metrics.ctr, "
            "metrics.average_cpc, metrics.conversions, metrics.conversions_value, "
            "metrics.search_impression_share, "
            "metrics.search_budget_lost_impression_share, "
            "metrics.search_rank_lost_impression_share "
            "FROM campaign WHERE " + " AND ".join(where) +
            " ORDER BY metrics.cost_micros DESC")
        campaigns = []
        for r in rows:
            c = r.get("campaign") or {}
            m = r.get("metrics") or {}
            cost = _n0(m.get("costMicros")) / 1_000_000
            clicks = int(_n0(m.get("clicks")))
            conv = float(m.get("conversions") or 0)
            value = float(m.get("conversionsValue") or 0)
            budget_m = _num((r.get("campaignBudget") or {}).get("amountMicros"))
            daily = round(budget_m / 1_000_000, 2) if budget_m else None
            period_budget = round(daily * days, 2) if daily is not None else None
            util = (round(cost / period_budget * 100, 1)
                    if period_budget and period_budget > 0 else None)
            campaigns.append({
                "id": str(c.get("id") or ""),
                "name": c.get("name"),
                "status": c.get("status"),
                "type": c.get("advertisingChannelType"),
                "daily_budget": daily,
                "period_budget": period_budget,
                "spend": round(cost, 2),
                "impressions": int(_n0(m.get("impressions"))),
                "clicks": clicks,
                "ctr": round(float(m.get("ctr") or 0) * 100, 2),
                "avg_cpc": round(_n0(m.get("averageCpc")) / 1_000_000, 2),
                "conversions": round(conv, 2),
                "cpa": round(cost / conv, 2) if conv else None,
                "conversion_rate": round(conv / clicks * 100, 2) if clicks else None,
                "conversion_value": round(value, 2),
                "roas": round(value / cost, 2) if cost else None,
                "budget_utilization_pct": util,
                "search_is": _share_pct(m.get("searchImpressionShare")),
                "lost_is_budget": _share_pct(m.get("searchBudgetLostImpressionShare")),
                "lost_is_rank": _share_pct(m.get("searchRankLostImpressionShare")),
            })
        spend = round(sum(c["spend"] for c in campaigns), 2)
        convs = round(sum(c["conversions"] for c in campaigns), 2)
        clicks = sum(c["clicks"] for c in campaigns)
        imps = sum(c["impressions"] for c in campaigns)
        value = round(sum(c["conversion_value"] for c in campaigns), 2)
        return {
            "success": True, "customer_id": cid, "days": days,
            "campaigns": campaigns,
            "totals": {
                "spend": spend,
                "impressions": imps,
                "clicks": clicks,
                "ctr": round(clicks / imps * 100, 2) if imps else None,
                "avg_cpc": round(spend / clicks, 2) if clicks else None,
                "conversions": convs,
                "conversion_rate": round(convs / clicks * 100, 2) if clicks else None,
                "cpa": round(spend / convs, 2) if convs else None,
                "conversion_value": value,
                "roas": round(value / spend, 2) if spend else None,
            },
        }

    async def change_history(self, company_id: str, days: int = 14,
                             limit: int = 100) -> dict:
        """Every change made to this account, by whom, and through what.

        The account is touched by agents on the founder's behalf, and until now the only
        record of that lived in our own logs - which is the wrong place for it, because
        the question "what did it actually do in my account" must be answerable from
        Google's side or it is not an answer, it is a claim.

        `client_type` identifies the channel, not the application. GOOGLE_ADS_API
        may be OrgOS or another integration; it cannot prove which agent acted.

        Google keeps change history for 30 days and requires a LIMIT on the query.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        days = max(1, min(int(days or 14), 30))
        from datetime import date, timedelta
        # Custom LAST_N_DAYS names are not GAQL literals. Include the complete
        # final day for this datetime field, just as metric reports do for dates.
        end = date.today()
        start = end - timedelta(days=days)
        result = await self._report_rows(company_id, cid, (
            "SELECT change_event.change_date_time, change_event.change_resource_type, "
            "change_event.resource_change_operation, change_event.user_email, "
            "change_event.client_type, change_event.changed_fields, campaign.name "
            "FROM change_event "
            f"WHERE change_event.change_date_time >= '{start}' "
            f"AND change_event.change_date_time < '{end}' "
            f"ORDER BY change_event.change_date_time DESC LIMIT {max(1, min(limit, 500))}"))
        if not result["success"]:
            return result
        rows = result["rows"]
        events = []
        for r in rows:
            e = r.get("changeEvent") or {}
            events.append({
                "at": str(e.get("changeDateTime") or "")[:19],
                "what": e.get("changeResourceType") or "",
                "operation": e.get("resourceChangeOperation") or "",
                "by": e.get("userEmail") or "",
                "via": e.get("clientType") or "",
                "fields": e.get("changedFields") or "",
                "campaign": (r.get("campaign") or {}).get("name") or "",
            })
        by_api = sum(e["via"] == "GOOGLE_ADS_API" for e in events)
        return {
            "success": True, "customer_id": cid, "days": days,
            "events": events, "total": len(events),
            "by_api": by_api, "by_other": len(events) - by_api,
            "possibly_truncated": len(events) >= max(1, min(limit, 500)),
            "instruction": (
                "This is Google's record of changes through supported clients. GOOGLE_ADS_API "
                "identifies API activity, not OrgOS specifically; other integrations also use "
                "the API. Other client types may include manual or automated activity. "
                "Counts cover returned events only and the query has a row limit. "
                "Do not attribute changes to an OrgOS agent without matching execution evidence."
                if events else
                "Google returned no change events in this window. This is not proof that "
                "the account was untouched: not every change/client is covered.")}

    async def asset_groups(self, company_id: str, days: int = 30) -> dict:
        """Performance Max asset groups - the thing a PMax campaign actually runs on.

        A Performance Max campaign has no keywords, no search-term report of its own and no
        responsive search ads, so three of the eight reports in this suite are structurally
        empty for it and always will be. What it does have is asset groups, and nothing
        here could show one - on an account whose only campaign is PMax, that left the
        founder with a report suite that could not describe their campaign at all.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        days = max(1, min(int(days or 30), 365))
        result = await self._report_rows(company_id, cid, (
            "SELECT asset_group.name, asset_group.status, asset_group.final_urls, "
            "campaign.name, campaign.status, metrics.clicks, metrics.impressions, "
            "metrics.cost_micros, metrics.conversions, metrics.conversions_value "
            f"FROM asset_group WHERE {_date_where(days)}"))
        if not result["success"]:
            return result
        rows = result["rows"]
        groups = []
        for r in rows:
            g = r.get("assetGroup") or {}
            c = r.get("campaign") or {}
            m = r.get("metrics") or {}
            urls = g.get("finalUrls") or []
            groups.append({
                "name": g.get("name") or "",
                "status": g.get("status") or "",
                "campaign": c.get("name") or "",
                "campaign_status": c.get("status") or "",
                "final_url": urls[0] if urls else "",
                "clicks": _n0(m.get("clicks")),
                "impressions": _n0(m.get("impressions")),
                "cost": round(_n0(m.get("costMicros")) / 1_000_000, 2),
                "conversions": _n0(m.get("conversions")),
                "conversions_value": round(_n0(m.get("conversionsValue")), 2),
            })
        return {
            "success": True, "customer_id": cid, "days": days,
            "asset_groups": groups, "total": len(groups),
            "currency": await self.account_currency(company_id),
            "instruction": (
                "Performance Max runs on these, not on keywords or search ads. Report what "
                "each asset group earned. If a final URL is not the site the founder expects "
                "- a preview or staging domain, say - that is the finding, because every "
                "click is being sent there."
                if groups else
                "No asset groups. Either there is no Performance Max campaign, or it was "
                "created without one - say which rather than reporting an empty table.")}

    async def search_terms(self, company_id: str, campaign_name: str = "",
                           days: int = 30, limit: int = 200) -> dict:
        """What people ACTUALLY typed to reach these ads, with what it cost.

        The audit that consumes this was written to refuse inventing terms - given none, it
        produces a pre-launch negatives plan with no numeric columns at all, which is the
        honest thing to do with no data. But the data existed the whole time: the account
        knows every query, and nobody was asking. So the founder was pasting search terms
        out of the Google Ads UI to get an audit of an account we can read directly.

        Cost comes back in real currency, not micros, because every consumer of this wants
        to say a number out loud.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        where = [f"segments.date DURING LAST_{30 if days > 14 else 14}_DAYS"]
        if (campaign_name or "").strip():
            where.append(f"campaign.name LIKE '%{campaign_name.replace(chr(39), '')}%'")
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT search_term_view.search_term, campaign.name, "
                      "metrics.clicks, metrics.impressions, metrics.cost_micros, "
                      "metrics.conversions FROM search_term_view "
                      f"WHERE {' AND '.join(where)} "
                      f"ORDER BY metrics.cost_micros DESC LIMIT {max(1, min(limit, 500))}"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        terms = []
        for r in rows:
            m = r.get("metrics") or {}
            cost = _num(m.get("costMicros")) / 1_000_000
            terms.append({
                "term": ((r.get("searchTermView") or {}).get("searchTerm") or "").strip(),
                "campaign": (r.get("campaign") or {}).get("name"),
                "clicks": int(_num(m.get("clicks"))),
                "impressions": int(_num(m.get("impressions"))),
                "cost": round(cost, 2),
                "conversions": round(_num(m.get("conversions")), 2),
            })
        spend = round(sum(t["cost"] for t in terms), 2)
        wasted = [t for t in terms if t["clicks"] > 0 and t["conversions"] == 0]
        return {"success": True, "customer_id": cid, "days": days,
                "terms": terms, "total": len(terms), "spend": spend,
                # Carried so whoever prints these costs can label them with the currency
                # they were billed in, instead of assuming one.
                "currency": await self.account_currency(company_id),
                "clicks_without_conversion": len(wasted),
                "instruction": (
                    "These are REAL queries with REAL cost from the account - state the "
                    "figures as given and never round them into a story. A term with clicks "
                    "and no conversions is the candidate for a negative keyword, but say "
                    "what it cost rather than calling it waste on its own: a few clicks "
                    "proves nothing yet."
                    if terms else
                    "No search terms in this window. That means the campaigns have not "
                    "served, not that nothing was searched - say which.")}

    @staticmethod
    def _rsa_op(ad_group_rn: str, headlines: list[str], descriptions: list[str],
                url: str, status: str = "ENABLED") -> dict:
        """The one place an RSA is described. Shared so the check and the create cannot
        drift into validating one ad and building a different one."""
        return {"adGroupAdOperation": {"create": {
            "adGroup": ad_group_rn, "status": status,
            "ad": {"responsiveSearchAd": {
                "headlines": [{"text": h} for h in headlines[:15]],
                "descriptions": [{"text": d} for d in descriptions[:4]]},
                "finalUrls": [url]}}}}

    @staticmethod
    def _copy_problems(headlines: list[str], descriptions: list[str]) -> list[str]:
        """What Google will refuse before it is even asked - length and count."""
        problems = []
        uniq_h = [h for h in dict.fromkeys(" ".join(str(h).split()) for h in (headlines or []))
                  if h]
        uniq_d = [d for d in dict.fromkeys(" ".join(str(d).split()) for d in (descriptions or []))
                  if d]
        if len(uniq_h) < 3:
            problems.append(f"an RSA needs 3 distinct headlines - there are {len(uniq_h)}")
        if len(uniq_d) < 2:
            problems.append(f"an RSA needs 2 descriptions - there are {len(uniq_d)}")
        for h in uniq_h:
            if len(h) > 30:
                problems.append(f'headline "{h}" is {len(h)} characters - the limit is 30')
        for d in uniq_d:
            if len(d) > 90:
                problems.append(f'description "{d[:40]}..." is {len(d)} characters - '
                                "the limit is 90")
        return problems

    @staticmethod
    def _which_field(text: str, headlines: list[str], descriptions: list[str]) -> str | None:
        """The headline or description a piece of offending text came from."""
        t = str(text or "").strip().lower()
        if not t:
            return None
        for i, h in enumerate(headlines or [], 1):
            if t in str(h).lower():
                return f"headline_{i}"
        for i, d in enumerate(descriptions or [], 1):
            if t in str(d).lower():
                return f"description_{i}"
        return None

    def _policy_issues(self, body: dict, headlines: list[str],
                       descriptions: list[str]) -> list[dict]:
        """Google's policy findings, turned into per-field notes.

        THE POINT OF NOT GUESSING. An LLM asked to rate ad copy for policy risk produces a
        confident opinion with nothing behind it - "potential unsupported claim" is not a
        finding, it is a feeling, and rewriting real copy to satisfy it changes the ad on
        the strength of an invention. Google publishes the actual rules and applies them
        itself, and a validate-only request asks exactly the system that will judge the ad
        later. So this asks the authority rather than impersonating it.

        Google answers in two shapes, seen in its own responses: a policyViolationDetails
        with the violating text named outright, and a policyFindingDetails carrying topics
        (SYMBOLS, CAPITALIZATION) where the offending fragment arrives as evidence instead.
        Both are matched back to the headline or description they came from, so the answer
        is "headline_2", not "somewhere in the ad" - the difference between a note somebody
        can fix and a note they have to investigate.

        A topic with no evidence is a judgement about the whole ad, and is reported with no
        field rather than being attached to a guess at one.
        """
        issues: list[dict] = []

        def add(field, reason):
            item = {"field": field, "reason": reason}
            if reason and item not in issues:
                issues.append(item)

        for d in ((body.get("error") or {}).get("details") or []):
            for e in (d.get("errors") or []):
                det = e.get("details") or {}
                pv = det.get("policyViolationDetails") or {}
                if pv:
                    text = ((pv.get("key") or {}).get("violatingText") or "").strip()
                    add(self._which_field(text, headlines, descriptions),
                        self._policy_detail(e) or str(e.get("message") or ""))
                    continue

                pf = det.get("policyFindingDetails") or {}
                entries = pf.get("policyTopicEntries") or []
                if entries:
                    for t in entries:
                        topic = t.get("topic") or "a policy"
                        kind = str(t.get("type") or "").lower()
                        fragments = [x for ev in (t.get("evidences") or [])
                                     for x in ((ev.get("textList") or {}).get("texts") or [])]
                        if not fragments:
                            add(None, f"{topic} ({kind}) - Google flagged this about the ad "
                                      "as a whole, not one line of it")
                            continue
                        for frag in fragments:
                            field = self._which_field(frag, headlines, descriptions)
                            add(field, f'{topic} ({kind}) - the text "{frag}"'
                                       + (f" in {field}" if field else ""))
                    continue

                add(".".join(f.get("fieldName", "") for f in
                             ((e.get("location") or {}).get("fieldPathElements") or [])) or None,
                    self._policy_detail(e) or str(e.get("message") or ""))
        return issues

    async def _dry_run(self, company_id: str, cid: str, ops: list,
                       headlines: list[str] | None = None,
                       descriptions: list[str] | None = None) -> dict | None:
        """Send the whole campaign to Google with validate_only, and refuse on what it says.

        `check_ad_copy` could only ever check an ad going into a campaign that already
        exists - it needs an ad group to attach to - so the three CREATE paths were the one
        place ad copy reached Google without anyone having asked whether it was allowed. A
        new campaign is exactly where that matters most: it carries the first ad, and an ad
        disapproved on arrival is a campaign that is switched on and cannot serve.

        The same operations, the same policy engine, nothing written. Cheap enough to run
        every time, and it turns "Google rejected it" into "headline 2 breaks this rule".
        """
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:mutate",
            {"mutateOperations": ops, "validateOnly": True}, login_customer_id=cid)
        if st == 200:
            return None
        issues = self._policy_issues(body, headlines or [], descriptions or [])
        err = self._error_of(body)
        if issues:
            return {"success": False, "policy_refused": True, "issues": issues,
                    "error": "; ".join(str(i.get("reason")) for i in issues),
                    "instruction": (
                        "NOTHING WAS CREATED - Google refused this copy before it was "
                        "built. Every reason here came from Google, so quote it rather "
                        "than softening it, rewrite the named field, and try again.")}
        return {"success": False, "error": err,
                "instruction": ("Nothing was created - Google refused the campaign as "
                                "described. Say what it objected to.")}

    async def check_ad_copy(self, company_id: str, campaign_name: str = "",
                            headlines: list[str] | None = None,
                            descriptions: list[str] | None = None,
                            final_url: str = "") -> dict:
        """Ask GOOGLE whether this ad copy is allowed - before it is ever created.

        Google accepts a mutate with validate_only set: same request, same rules, same
        policy engine, nothing written. That makes a real pre-check possible instead of a
        guess about one, and it is the same mechanism that would reject the ad an hour
        later anyway. Cheap enough to run on every draft.

        A clean result means Google raised nothing NOW. It is not a promise: ads are also
        reviewed after they are created, and a landing page can fail a policy the copy
        never touched. Reported as "nothing was raised" rather than "approved" for that
        reason.
        """
        headlines = headlines or []
        descriptions = descriptions or []
        problems = self._copy_problems(headlines, descriptions)
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        # WHICH AD GROUP TO ASK ABOUT. Google judges an ad only inside one, but a founder
        # checking a draft usually has no campaign in mind - and often no campaign at all
        # yet, which is when checking is most useful. So a name is used when given, and any
        # Search ad group otherwise: the verdict is about the WORDS and does not change
        # with the ad group they are attached to.
        camp: dict = {}
        if (campaign_name or "").strip():
            row, refusal = await self._one_campaign(company_id, cid, campaign_name)
            if refusal:
                return refusal
            camp = row.get("campaign") or {}
            ag_id, refusal = await self._ad_group_of(company_id, cid, camp.get("id"))
            if refusal:
                return refusal
        else:
            found = await self._rows(
                company_id, cid,
                "SELECT ad_group.id, campaign.name FROM ad_group "
                "WHERE campaign.advertising_channel_type = 'SEARCH' "
                "AND ad_group.status != 'REMOVED' AND campaign.status != 'REMOVED' "
                "LIMIT 1")
            if not found:
                # NOT A VERDICT, AND MUST NOT BE READ AS ONE. Length and count are still
                # answered because they are ours to answer; the policy question is simply
                # unavailable, and saying so is the only honest reply. Measured: asked to
                # check copy on an account with no Search campaign, the agent invented
                # "violates Google's Unfair Claims policy" - plausible, confident, and not
                # something Google had said.
                return {"success": False, "policy_check_unavailable": True,
                        "errors": problems,
                        "error": "there is no Search campaign in this account yet, and "
                                 "Google will only judge ad copy inside an ad group",
                        "instruction": (
                            "SAY THE POLICY CHECK COULD NOT RUN, and why: there is no "
                            "Search campaign for Google to judge this copy against. DO NOT "
                            "give your own opinion on whether it breaks a policy - an "
                            "invented verdict reads exactly like Google's and the founder "
                            "cannot tell them apart. Report only the length and count "
                            "problems listed here, which are certain, and offer to run the "
                            "real check once a Search campaign exists.")}
            ag_id = (found[0].get("adGroup") or {}).get("id")
            camp = found[0].get("campaign") or {}

        url = (final_url or "").strip()
        if not url:
            ads = await self._rows(
                company_id, cid,
                "SELECT ad_group_ad.ad.final_urls FROM ad_group_ad "
                f"WHERE ad_group.id = {ag_id} AND ad_group_ad.status != 'REMOVED'")
            for a in ads:
                urls = ((a.get("adGroupAd") or {}).get("ad") or {}).get("finalUrls") or []
                if urls:
                    url = urls[0]
                    break
        if not url.startswith(("http://", "https://")):
            problems.append("no landing page - an RSA cannot be checked without the URL it "
                            "would send people to")
        if problems:
            # Length and count are refused here rather than sent to Google, because Google
            # answers them with a generic error while this can name the exact headline.
            return {"success": False, "allowed": False, "errors": problems,
                    "instruction": ("These are fixable in the copy itself. Say which "
                                    "headline or description, and offer a rewrite. They are "
                                    "length and count rules only - do NOT add a policy "
                                    "verdict of your own on top, because Google was never "
                                    "asked.")}

        clean_h = [h for h in dict.fromkeys(" ".join(str(h).split()) for h in headlines) if h]
        clean_d = [d for d in dict.fromkeys(" ".join(str(d).split()) for d in descriptions) if d]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:mutate",
            {"mutateOperations": [self._rsa_op(f"customers/{cid}/adGroups/{ag_id}",
                                               clean_h, clean_d, url)],
             "validateOnly": True},
            login_customer_id=cid)
        if st == 200:
            return {"success": True, "allowed": True, "issues": [],
                    "campaign": camp.get("name"), "final_url": url,
                    "instruction": ("Google raised nothing against this copy. Say exactly "
                                    "that - not that it is approved. Ads are reviewed again "
                                    "after they go live, and the landing page is judged "
                                    "separately from the words.")}
        issues = self._policy_issues(body, clean_h, clean_d)
        return {"success": True, "allowed": False,
                "issues": issues or [{"field": None, "reason": self._error_of(body)}],
                "campaign": camp.get("name"), "final_url": url,
                "instruction": ("Google refused this copy. Every reason here came from "
                                "Google, so quote it rather than paraphrasing it into "
                                "something softer, then offer a rewrite of the named field "
                                "and check again.")}

    async def create_rsa(self, company_id: str, campaign_name: str,
                         headlines: list[str], descriptions: list[str],
                         final_url: str = "", status: str = "ENABLED") -> dict:
        """Add a responsive search ad to a live campaign.

        The half of ad management that makes pausing one useful: without this, the answer
        to a weak ad is to switch it off and leave the ad group thinner than it was. The
        replacement is a separate deliberate step rather than an automatic one, because
        "pause and replace" is two decisions and only the first is reversible in a click.

        Nothing is invented. Copy that was not supplied is refused for the same reason the
        create path refuses it - ad copy written for a business nobody has described is
        somebody else's business, and it runs on this founder's money.
        """
        clean_h = [h for h in dict.fromkeys(" ".join(str(h).split()) for h in (headlines or []))
                   if h]
        clean_d = [d for d in dict.fromkeys(" ".join(str(d).split()) for d in (descriptions or []))
                   if d]
        want = (status or "ENABLED").strip().upper()
        if want not in ("ENABLED", "PAUSED"):
            want = "ENABLED"

        # Asks Google first. A policy refusal found here costs nothing; found after the
        # create it is a disapproved ad sitting in the account until somebody notices.
        check = await self.check_ad_copy(company_id, campaign_name, clean_h, clean_d,
                                         final_url)
        if not check.get("success"):
            return check
        if not check.get("allowed"):
            return {"success": False, "policy_refused": True,
                    "issues": check.get("issues"),
                    "error": "; ".join(str(i.get("reason")) for i in check.get("issues") or []),
                    "instruction": check.get("instruction")}

        cid = await self.customer_id(company_id)
        row, refusal = await self._one_campaign(company_id, cid, campaign_name)
        if refusal:
            return refusal
        camp = row.get("campaign") or {}
        ag_id, refusal = await self._ad_group_of(company_id, cid, camp.get("id"))
        if refusal:
            return refusal
        url = check.get("final_url")

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:mutate",
            {"mutateOperations": [self._rsa_op(f"customers/{cid}/adGroups/{ag_id}",
                                               clean_h, clean_d, url, want)]},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}
        rn = ""
        for r in (body.get("mutateOperationResponses") or []):
            rn = (r.get("adGroupAdResult") or {}).get("resourceName") or rn
        ad_id = rn.split("~")[-1] if "~" in rn else None

        after = await self._rows(
            company_id, cid,
            "SELECT ad_group_ad.status, ad_group_ad.policy_summary.approval_status "
            f"FROM ad_group_ad WHERE ad_group_ad.ad.id = {ad_id}") if ad_id else []
        got = (after[0].get("adGroupAd") or {}) if after else {}
        approval = (got.get("policySummary") or {}).get("approvalStatus")
        live = (camp.get("status") == "ENABLED") and want == "ENABLED"
        log.info(f"google_ads created RSA {ad_id} on '{camp.get('name')}' status={want}")
        out = {"success": True, "ad_id": ad_id, "campaign": camp.get("name"),
               "status": got.get("status") or want, "approval": approval,
               "headlines": clean_h, "descriptions": clean_d, "final_url": url,
               "verified": {"verified": bool(after)},
               "instruction": (
                   ("This ad is LIVE and can start showing today."
                    if live else
                    f"This ad is {want} on a {camp.get('status')} campaign, so it is not "
                    "showing yet.")
                   + " Google reviews new ads after creation, so approval can still change.")}
        if not after:
            out["verified"] = {"verified": False}
            out["problem"] = ("Google accepted the ad but it cannot be read back yet - do "
                              "not report it as live until it appears")
        if approval in ("DISAPPROVED", "AREA_OF_INTEREST_ONLY"):
            out["problem"] = (f"The ad was created but Google marked it {approval} - it "
                              "exists and cannot serve. Say that plainly.")
        return out

    async def replace_ad(self, company_id: str, campaign_name: str, ad_id: str,
                         headlines: list[str], descriptions: list[str],
                         final_url: str = "") -> dict:
        """Swap a weak ad for a new one, IN THAT ORDER.

        Not a convenience wrapper around two calls - the order is the whole point. Pausing
        first and creating second leaves a window where the ad group has no enabled ad, and
        if the new copy is then refused on policy that window does not close: the campaign
        stays ENABLED, the budget stays set, and it quietly serves nothing until somebody
        looks. Creating first means the worst case is two ads running instead of none.

        The old ad is only paused once the new one is confirmed present. If anything goes
        wrong before that, the account is left exactly as it was found, and this says so
        rather than reporting half a job as done.
        """
        made = await self.create_rsa(company_id, campaign_name, headlines, descriptions,
                                     final_url, status="ENABLED")
        if not made.get("success"):
            # NOTHING WAS TOUCHED. Said explicitly, because "replace failed" reads like the
            # old ad might already be off.
            made["old_ad_untouched"] = True
            made["instruction"] = ((made.get("instruction") or "")
                                   + " The existing ad was NOT paused - the account is "
                                     "unchanged. Fix the copy and try the swap again.")
            return made

        paused = await self.set_ad_status(company_id, ad_id, "PAUSED",
                                          campaign_name=campaign_name)
        out = {"success": True, "new_ad_id": made.get("ad_id"), "old_ad_id": str(ad_id),
               "campaign": made.get("campaign"), "headlines": made.get("headlines"),
               "descriptions": made.get("descriptions"),
               "new_ad_approval": made.get("approval"),
               "old_ad_paused": bool(paused.get("success")) and paused.get("status") == "PAUSED",
               "verified": made.get("verified")}
        if not out["old_ad_paused"]:
            out["problem"] = (f"The new ad is live but the old one ({ad_id}) could not be "
                              f"paused: {paused.get('error') or paused.get('status')}. BOTH "
                              "are now running - say so, because the budget is being split "
                              "between them.")
            out["instruction"] = out["problem"]
        else:
            out["instruction"] = (
                "Say the new ad is live and the old one is paused, and quote the new "
                "headlines - the founder is agreeing to what their ad now says. Google "
                "reviews new ads after creation, so approval can still change, and there "
                "is no performance comparison yet: the new ad has served nothing.")
        return out

    @staticmethod
    def _landing_check(url: str) -> tuple[str | None, str | None]:
        """Is this page fit to pay for clicks to? Returns (blocker, note).

        Shared by preflight and the guardian because they were asking the same question
        and only one of them knew the hard part of the answer. The guardian read the status
        code alone and passed a page that answers 200 while serving a sign-in form - which
        is the exact failure measured on this site, where a URL that does not exist
        redirects to /login instead of 404ing. Two copies of a check means the weaker copy
        is the one that runs somewhere.

        A blocker is a page nobody should be buying clicks to. A note is worth saying and
        not worth stopping for, including the case where the check itself failed: one
        timeout from one machine is not evidence a site is down.
        """
        u = (url or "").strip()
        if not u.startswith(("http://", "https://")):
            return "not a full http(s) URL", None
        try:
            r = get_client().get(u, timeout=12, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0"})
        except Exception as e:
            return None, f"could not be loaded from here ({str(e)[:60]}) - not proof it is down"
        if r.status_code >= 400:
            return f"returns {r.status_code}", None
        # A CANONICAL REDIRECT IS NOT A REDIRECT WORTH MENTIONING. Nearly every site
        # sends http to https and the bare domain to www, so treating those as findings
        # would put a note on almost every healthy campaign - and a warning that fires on
        # everything is one nobody reads. Compared on what actually differs.
        def _same(a: str) -> str:
            a = a.split("#")[0].rstrip("/").lower()
            for pre in ("https://", "http://"):
                if a.startswith(pre):
                    a = a[len(pre):]
            return a[4:] if a.startswith("www.") else a

        landed = str(r.url)
        if _same(landed) != _same(u):
            if any(seg in landed.lower()
                   for seg in ("/login", "/signin", "/sign-in", "/auth")):
                return (f"ends at a sign-in wall ({landed}) - visitors never see the offer, "
                        "and this usually means the URL does not exist"), None
            return None, f"redirects to {landed} - make sure that is what the ad promises"
        return None, None

    async def create_campaign_experiment(
        self, company_id: str, campaign_name: str, name: str = "",
        days: int = 30, traffic_split: int = 50, start_in_days: int = 1,
    ) -> dict:
        """Set up an A/B test against a live campaign. Nothing runs until it is scheduled.

        The honest answer to "did that change help". Every other tool here changes a
        campaign and then compares the weeks either side of it, which attributes to the
        change whatever else moved that week - a competitor's budget, a holiday, a bad run
        of weather for a business that depends on it. An experiment splits the SAME traffic
        over the SAME days, so the two halves differ only by the thing being tested.

        Created in SETUP, which spends nothing and shows nothing: Google copies the campaign
        into a treatment arm and waits. That copy is the thing to modify - a different bid,
        different copy, a different landing page - and its id comes back here for exactly
        that reason. An experiment whose treatment is identical to its control runs for a
        month and proves nothing, which is the most expensive way to learn nothing.

        Search only. Performance Max decides its own mix across channels, so a split test
        of it would not be measuring what anybody thinks it is, and Google does not offer
        this shape of experiment for it.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        row, problem = await self._one_campaign(company_id, cid, campaign_name)
        if problem:
            return problem
        camp = row.get("campaign") or {}
        camp_id = camp.get("id")

        detail = await self._rows(
            company_id, cid,
            "SELECT campaign.advertising_channel_type, campaign.name FROM campaign "
            f"WHERE campaign.id = {camp_id}")
        channel = ((detail[0].get("campaign") or {}) if detail else {}).get(
            "advertisingChannelType")
        if channel != "SEARCH":
            return {"success": False,
                    "error": f"'{camp.get('name')}' is a {channel} campaign, and this kind "
                             "of experiment only works on Search",
                    "instruction": "Say which campaign type it is and why. For Performance "
                                   "Max there is nothing to split - it decides its own mix "
                                   "across channels, so an A/B of it would not measure what "
                                   "it appears to."}

        split = max(1, min(int(traffic_split or 50), 99))
        span = max(7, min(int(days or 30), 90))
        from datetime import date, timedelta
        start = date.today() + timedelta(days=max(1, int(start_in_days or 1)))
        end = start + timedelta(days=span - 1)
        exp_name = self._clip((name or "").strip()
                              or f"{camp.get('name')} test {start:%d %b}", 120)

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/experiments:mutate",
            {"operations": [{"create": {
                "name": exp_name, "type": "SEARCH_CUSTOM", "suffix": " [exp]",
                "status": "SETUP", "startDate": str(start), "endDate": str(end)}}]},
            login_customer_id=cid)
        if st != 200:
            err = self._error_of(body)
            overlap = self._overlap_refusal(err, camp.get("name"))
            return overlap or {"success": False, "error": err}
        exp_rn = ((body.get("results") or [{}])[0]).get("resourceName")
        if not exp_rn:
            return {"success": False, "error": "Google created no experiment to attach to"}

        # The arms need the experiment to EXIST - a temporary id from the same request is
        # not resolvable, measured against the live API. So this is a second call, and if
        # it fails the half-made experiment is cleaned up rather than left in the account.
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/experimentArms:mutate",
            {"operations": [
                {"create": {"experiment": exp_rn, "name": "control", "control": True,
                            "trafficSplit": 100 - split,
                            "campaigns": [f"customers/{cid}/campaigns/{camp_id}"]}},
                {"create": {"experiment": exp_rn, "name": "treatment", "control": False,
                            "trafficSplit": split}},
            ]}, login_customer_id=cid)
        if st != 200:
            err = self._error_of(body)
            # The half-built experiment goes either way - it is the arms that carry the
            # campaign, so an experiment without them is an empty shell in the account.
            await self._call(company_id, "POST", f"customers/{cid}/experiments:mutate",
                             {"operations": [{"remove": exp_rn}]}, login_customer_id=cid)
            # THIS is where the overlap actually surfaces. Google accepts the experiment
            # and refuses the ARM that names the campaign, because until then nothing had
            # said which campaign was involved - measured live, and the reason the check
            # sits in both places rather than only at the obvious one.
            overlap = self._overlap_refusal(err, camp.get("name"))
            if overlap:
                return overlap
            return {"success": False, "error": err,
                    "instruction": "The experiment could not be given its two halves, so it "
                                   "was removed rather than left half-built in the account. "
                                   "Say that nothing was created."}

        arms = await self._rows(
            company_id, cid,
            "SELECT experiment_arm.resource_name, experiment_arm.name, "
            "experiment_arm.control, experiment_arm.traffic_split, "
            "experiment_arm.in_design_campaigns, experiment_arm.campaigns "
            f"FROM experiment_arm WHERE experiment_arm.experiment = '{exp_rn}'")
        treatment_campaign = None
        out_arms = []
        for a in arms:
            arm = a.get("experimentArm") or {}
            camps = (arm.get("inDesignCampaigns") or []) + (arm.get("campaigns") or [])
            if not arm.get("control") and camps:
                treatment_campaign = camps[0].split("/")[-1]
            out_arms.append({"name": arm.get("name"), "control": bool(arm.get("control")),
                             "traffic_split": arm.get("trafficSplit"),
                             "campaigns": [c.split("/")[-1] for c in camps]})

        log.info(f"google_ads experiment '{exp_name}' created on '{camp.get('name')}' "
                 f"({split}% treatment)")
        return {
            "success": True, "experiment": exp_name,
            "experiment_id": exp_rn.split("/")[-1], "resource_name": exp_rn,
            "base_campaign": camp.get("name"), "base_campaign_id": str(camp_id),
            "treatment_campaign_id": treatment_campaign,
            "arms": out_arms, "traffic_split": split,
            "starts": str(start), "ends": str(end), "status": "SETUP",
            "instruction": (
                "SAY THIS: the experiment is set up but NOT running - it spends nothing and "
                "shows nothing until it is scheduled. Before scheduling it, the treatment "
                f"campaign (id {treatment_campaign}) has to be changed into whatever is "
                "being tested: a different bid, different ad copy, a different landing "
                "page. If it stays identical to the control the test runs for "
                f"{span} days and proves nothing. Then ask the founder before scheduling - "
                f"{split}% of that campaign's real traffic will see the treatment."),
        }

    @staticmethod
    def _overlap_refusal(err: str, campaign_name) -> dict | None:
        """Google's OVERLAPPING_MEMBERS_AND_DATE_RANGE, in words somebody can act on."""
        if "OVERLAPPING_MEMBERS_AND_DATE_RANGE" not in (err or ""):
            return None
        return {"success": False, "overlaps_existing": True, "error": err,
                "instruction": (
                    f"'{campaign_name}' is already in an experiment covering these dates. A "
                    "campaign can only be in one at a time, and that is not an arbitrary "
                    "limit: two overlapping tests would each be measuring the other's "
                    "changes as well as their own, so neither result would mean anything. "
                    "Offer to wait until the current one ends, or to end it first.")}

    async def schedule_experiment(self, company_id: str, experiment_name: str) -> dict:
        """Start a set-up experiment. REAL TRAFFIC BEGINS SPLITTING.

        Separated from creation on purpose. Creating one is free and reversible; starting it
        means a share of a live campaign's traffic goes to the variant from that moment, and
        that is a decision about the founder's money rather than a step in a build.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        exp, problem = await self._one_experiment(company_id, cid, experiment_name)
        if problem:
            return problem
        if exp.get("status") not in ("SETUP", "INITIATED"):
            return {"success": False,
                    "error": f"'{exp.get('name')}' is {exp.get('status')}, not waiting to "
                             "start",
                    "instruction": "Say what state it is actually in rather than reporting "
                                   "it started."}

        st, body = await self._call(
            company_id, "POST", f"{exp['resourceName']}:scheduleExperiment", {},
            login_customer_id=cid)
        if st not in (200, 204):
            return {"success": False, "error": self._error_of(body)}
        after, _ = await self._one_experiment(company_id, cid, experiment_name)
        log.info(f"google_ads scheduled experiment '{exp.get('name')}'")
        return {"success": True, "experiment": exp.get("name"),
                "status": (after or {}).get("status"),
                "starts": exp.get("startDate"), "ends": exp.get("endDate"),
                "verified": {"verified": (after or {}).get("status") != "SETUP"},
                "instruction": ("The split is live from the start date - a share of that "
                                "campaign's real traffic now goes to the variant. Say the "
                                "dates, and say that no result should be read before the "
                                "end: half a test is not a small answer, it is a wrong one.")}

    async def _one_experiment(self, company_id: str, cid: str,
                              name: str) -> tuple[dict | None, dict | None]:
        """Exactly one experiment matching this name, or the reason there isn't one."""
        safe = (name or "").replace("'", "").strip()
        if not safe:
            return None, {"success": False, "error": "name the experiment"}
        rows = await self._rows(
            company_id, cid,
            "SELECT experiment.resource_name, experiment.name, experiment.status, "
            "experiment.start_date, experiment.end_date FROM experiment "
            f"WHERE experiment.name LIKE '%{safe}%'")
        found = [r.get("experiment") or {} for r in rows]
        found = [e for e in found if e.get("status") != "REMOVED"]
        if not found:
            return None, {"success": False, "error": f"no experiment matching '{name}'"}
        if len(found) > 1:
            return None, {"success": False, "ambiguous": True,
                          "matches": [e.get("name") for e in found],
                          "error": f"{len(found)} experiments match '{name}' - ask which"}
        return found[0], None

    async def experiment_results(self, company_id: str, experiment_name: str) -> dict:
        """What the two halves actually did, side by side.

        Reports both arms and refuses to crown a winner. The arithmetic of "which number is
        bigger" is easy and almost always premature: a fortnight of a few dozen clicks can
        show a 40% difference that is pure noise, and an agent that announces a winner from
        it will have a founder rebuild a campaign around a coin flip. So the figures come
        back with the volume they rest on, and the judgement stays with a person.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        exp, problem = await self._one_experiment(company_id, cid, experiment_name)
        if problem:
            return problem

        arms = await self._rows(
            company_id, cid,
            "SELECT experiment_arm.name, experiment_arm.control, "
            "experiment_arm.traffic_split, experiment_arm.campaigns, "
            "experiment_arm.in_design_campaigns FROM experiment_arm "
            f"WHERE experiment_arm.experiment = '{exp['resourceName']}'")
        out = []
        for a in arms:
            arm = a.get("experimentArm") or {}
            ids = [c.split("/")[-1] for c in
                   ((arm.get("campaigns") or []) + (arm.get("inDesignCampaigns") or []))]
            totals = {"impressions": 0.0, "clicks": 0.0, "cost": 0.0, "conversions": 0.0}
            for camp_id in ids:
                rows = await self._rows(
                    company_id, cid,
                    "SELECT metrics.impressions, metrics.clicks, metrics.cost_micros, "
                    f"metrics.conversions FROM campaign WHERE campaign.id = {camp_id} "
                    f"AND segments.date BETWEEN '{exp.get('startDate')}' "
                    f"AND '{exp.get('endDate')}'")
                for r in rows:
                    m = r.get("metrics") or {}
                    totals["impressions"] += _n0(m.get("impressions"))
                    totals["clicks"] += _n0(m.get("clicks"))
                    totals["cost"] += _n0(m.get("costMicros")) / 1_000_000
                    totals["conversions"] += _n0(m.get("conversions"))
            clicks, conv, cost = totals["clicks"], totals["conversions"], totals["cost"]
            out.append({
                "arm": arm.get("name"), "control": bool(arm.get("control")),
                "traffic_split": arm.get("trafficSplit"), "campaign_ids": ids,
                "impressions": totals["impressions"], "clicks": clicks,
                "cost": round(cost, 2), "conversions": round(conv, 2),
                "ctr": round(clicks / totals["impressions"] * 100, 2)
                if totals["impressions"] else None,
                "cpa": round(cost / conv, 2) if conv else None,
                "conversion_rate": round(conv / clicks * 100, 2) if clicks else None,
            })

        thin = [a for a in out if a["clicks"] < 100 or a["conversions"] < 15]
        result = {"success": True, "experiment": exp.get("name"),
                  "status": exp.get("status"), "starts": exp.get("startDate"),
                  "ends": exp.get("endDate"), "arms": out}
        if exp.get("status") in ("SETUP", "INITIATED"):
            result["instruction"] = ("This experiment has not run yet, so there is nothing "
                                     "to compare. Say that plainly.")
        elif thin:
            result["too_early"] = True
            result["instruction"] = (
                "Show both arms, and say clearly that there is NOT enough data to call a "
                "winner: "
                + "; ".join(f"{a['arm']} has {a['clicks']:g} clicks and "
                            f"{a['conversions']:g} conversions" for a in thin)
                + ". A difference on numbers this small is usually noise, and rebuilding a "
                  "campaign around it is worse than doing nothing. Say what it would take "
                  "to know - more time, or more traffic.")
        else:
            result["instruction"] = (
                "Show both arms side by side with the figures. You may say which performed "
                "better on which measure, but do NOT declare a winner as if it were "
                "settled - name the difference and its size, say the volume it rests on, "
                "and leave the decision with the founder. If the two are close, close is "
                "the finding.")
        return result

    async def campaign_guardian(self, company_id: str, campaign_name: str = "",
                                days: int = 7, target_cpa=None,
                                alert_after_spend=None) -> dict:
        """Watch the money and say what is going wrong. It does not act.

        Every rule here ends in a recommendation, never a mutation, and that is a decision
        rather than a missing feature. An agent that can pause campaigns on a threshold can
        also pause a campaign that was working - a week of thin data, a tracking outage
        that zeroes the conversion count, a landing page that answers slowly from one
        machine - and the founder finds out when the leads stop. Detection is cheap to be
        wrong about; acting is not. So this produces findings and the founder decides,
        which is also the order the whole approval flow already works in.

        The thresholds it cannot know are not invented. A target CPA is a fact about a
        business, not something derivable from the account, so with none supplied that rule
        is skipped and the reply says it was skipped - a guardian that quietly measured
        against a made-up target would be worse than one that stayed silent.

        Only real spend is judged. A campaign with almost no clicks is reported as untested
        rather than failing, because the difference between "this is not working" and "this
        has not run yet" is the whole question.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        from app.utils.money import parse_usd
        target = parse_usd(target_cpa) if target_cpa not in (None, "") else None
        floor = parse_usd(alert_after_spend) if alert_after_spend not in (None, "") else None

        where = [_date_where(days), "campaign.status != 'REMOVED'"]
        if (campaign_name or "").strip():
            row, problem = await self._one_campaign(company_id, cid, campaign_name)
            if problem:
                return problem
            where.append(f"campaign.id = {(row.get('campaign') or {}).get('id')}")
        rows = await self._rows(
            company_id, cid,
            "SELECT campaign.id, campaign.name, campaign.status, "
            "campaign_budget.amount_micros, metrics.cost_micros, metrics.clicks, "
            "metrics.conversions, metrics.search_budget_lost_impression_share "
            "FROM campaign WHERE " + " AND ".join(where))
        if not rows:
            return {"success": True, "customer_id": cid, "findings": [], "campaigns": 0,
                    "instruction": "No campaigns to watch. Say so rather than reporting "
                                   "that everything looks healthy."}

        # IS THE ZERO REAL? Asked ONCE, before any rule reads a conversion count. An
        # account whose tag is not firing reports zero conversions on every campaign in it,
        # and each of those zeros looks exactly like a campaign that does not work. Without
        # this the guardian would confidently recommend pausing an entire account over a
        # broken snippet - the most expensive mistake it could make, and the easiest one.
        health = await self.conversion_tracking_health(company_id, days=max(days, 30))
        blind = health.get("verdict") in ("nothing_enabled", "configured_but_silent")

        # What this account bills in, so every figure below is labelled with the
        # currency it was actually charged in rather than a "$" that was never true here.
        cur = await self.account_currency(company_id)

        def m(v, decimals=2):
            return money(v, cur, decimals=decimals)

        findings: list[dict] = []

        def flag(sev, rule, camp, detail, recommend):
            findings.append({"severity": sev, "rule": rule, "campaign": camp,
                             "detail": detail, "recommend": recommend})

        checked = 0
        for r in rows:
            c = r.get("campaign") or {}
            name = c.get("name")
            status = c.get("status")
            if status != "ENABLED":
                # A paused campaign spends nothing, so every rule below is noise on it.
                continue
            checked += 1
            m = r.get("metrics") or {}
            budget = _n0((r.get("campaignBudget") or {}).get("amountMicros")) / 1_000_000
            spend = _n0(m.get("costMicros")) / 1_000_000
            clicks = _n0(m.get("clicks"))
            conv = _n0(m.get("conversions"))
            per_day = spend / max(days, 1)
            lost_budget = _n0(m.get("searchBudgetLostImpressionShare"))

            if budget and per_day > budget * 1.2:
                flag("alert", "overspending", name,
                     f"averaging {m(per_day)}/day against a {m(budget)} budget "
                     f"({m(spend)} over {days} days)",
                     "Google can overdeliver on a day and settle over the month, so check "
                     "the monthly total before changing anything - but if this holds, the "
                     "budget is not what the founder thinks it is.")

            if target and conv and spend:
                cpa = spend / conv
                if cpa > target * 2:
                    flag("recommend_pause", "cpa_runaway", name,
                         f"CPA is ${cpa:.2f} against a ${target:.2f} target - more than "
                         f"double, on {m(spend)} of spend",
                         "Worth pausing or re-bidding. Check the search terms first: "
                         "double CPA is often one broad keyword, not the whole campaign.")

            if floor and spend >= floor and not conv:
                if blind:
                    # Not an alert about the campaign. The account cannot count, so this
                    # zero says nothing about whether the ads work.
                    flag("info", "cannot_be_judged", name,
                         f"{m(spend)} spent with no conversions recorded - but this "
                         "account is recording no conversions ANYWHERE",
                         "Fix the tracking before judging this campaign. The zero is a "
                         "measurement failure until proven otherwise, and pausing on it "
                         "could turn off something that is working.")
                else:
                    flag("alert", "spend_without_conversions", name,
                         f"{m(spend)} spent over {days} days with no conversions recorded",
                         "Other actions in this account ARE recording, so the tracking is "
                         "working and this zero is real. Worth pausing or reworking.")
            elif spend and not conv and clicks < 30:
                flag("info", "too_early", name,
                     f"{m(spend)} and {clicks:g} clicks so far, no conversions",
                     "Too little traffic to judge yet. Say that rather than treating it "
                     "as a failure.")

            if lost_budget > 0.4:
                flag("info", "budget_capped", name,
                     f"losing {lost_budget * 100:.0f}% of impressions to the budget",
                     "The budget, not the bids, is what is limiting this campaign. Raising "
                     "it buys more of the same performance - which is only good news if "
                     "the performance is good.")

            # ── ads that cannot serve ────────────────────────────────────────
            ads = await self._rows(
                company_id, cid,
                "SELECT ad_group_ad.ad.id, ad_group_ad.status, "
                "ad_group_ad.ad.final_urls, "
                "ad_group_ad.policy_summary.approval_status FROM ad_group_ad "
                f"WHERE campaign.id = {c.get('id')} AND ad_group_ad.status = 'ENABLED'")
            blocked = [a for a in ads
                       if (((a.get("adGroupAd") or {}).get("policySummary") or {})
                           .get("approvalStatus")) in ("DISAPPROVED", "AREA_OF_INTEREST_ONLY")]
            if blocked:
                flag("alert", "ads_disapproved", name,
                     f"{len(blocked)} of {len(ads)} enabled ad(s) are disapproved",
                     "This is a policy problem, not a performance one. Use check_ad_copy "
                     "on a rewrite - Google names what it objects to.")
            if ads and len(blocked) == len(ads):
                flag("recommend_pause", "no_serving_ads", name,
                     "every enabled ad in this campaign is disapproved",
                     "The campaign is on and can serve nothing. Fix the copy or pause it, "
                     "because the budget is committed to a campaign with no ad.")

            # ── the page the money buys clicks to ────────────────────────────
            urls = []
            for a in ads:
                for u in (((a.get("adGroupAd") or {}).get("ad") or {}).get("finalUrls") or []):
                    if u not in urls:
                        urls.append(u)
            for url in urls[:3]:
                blocker, note = self._landing_check(url)
                if blocker:
                    flag("recommend_pause", "landing_page_down", name,
                         f"{url} {blocker}",
                         "Every click is being charged for a page that cannot sell "
                         "anything. This is the one finding worth acting on immediately.")
                elif note:
                    # A FAILED CHECK IS NOT A DOWN PAGE, and a redirect is not a fault.
                    flag("info", "landing_page_note", name, f"{url} {note}",
                         "Worth opening the page before drawing any conclusion from this.")

        if blind and checked:
            findings.insert(0, {
                "severity": "alert", "rule": "tracking_not_recording", "campaign": None,
                "detail": (f"conversion tracking verdict: {health.get('verdict')} - "
                           f"{health.get('silent')} enabled action(s) have recorded nothing"),
                "recommend": ("This comes first. Every conversion, CPA and ROAS number "
                              "below is zero because nothing is being counted, not because "
                              "the ads failed - and any smart-bidding campaign here is "
                              "steering by a permanent zero.")})

        out = {
            "success": True, "customer_id": cid, "days": days,
            "campaigns_watched": checked, "findings": findings,
            "conversion_tracking": health.get("verdict"),
            "target_cpa": target,
            "instruction": (
                "Report only what is here. Nothing has been changed - every one of these is "
                "a recommendation for the founder, and anything marked recommend_pause "
                "still needs them to say yes. If the list is empty, say the campaigns look "
                "clean on these checks rather than that everything is fine: this watches "
                "spend, conversions, ads and landing pages, and not much else."),
        }
        if target is None:
            out["skipped"] = ["cpa_runaway - no target CPA was given, and a target is a "
                              "fact about the business that cannot be guessed from the "
                              "account"]
        if floor is None:
            out.setdefault("skipped", []).append(
                "spend_without_conversions - no spend threshold was given, so there is no "
                "line at which silence becomes a problem")
        if checked == 0:
            out["instruction"] = ("No ENABLED campaign is running, so nothing is spending "
                                  "and none of these checks applies. Say that.")
        return out

    async def list_ads(self, company_id: str, campaign_name: str = "",
                       days: int = 30) -> dict:
        """Every ad in the account (or one campaign), with its copy and what it earned.

        The level the optimisation loop was missing. Keywords could be added, re-bid and
        paused, but the ad itself - the thing a person actually reads - could only ever be
        created and never looked at again. A campaign where one RSA carries twice the CPA
        of another is a fixable problem that was invisible from here.

        The headlines and descriptions come back with the numbers rather than through a
        second lookup, because "ad 3 is expensive" is not something anybody can act on
        until they can see what ad 3 says. Approval status rides along too: a disapproved
        ad has no performance problem, it has a policy problem, and treating the first as
        the second wastes the time of whoever reads this.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        where = [_date_where(days), "ad_group_ad.status != 'REMOVED'",
                 "campaign.status != 'REMOVED'"]
        if (campaign_name or "").strip():
            row, problem = await self._one_campaign(company_id, cid, campaign_name)
            if problem:
                return problem
            where.append(f"campaign.id = {(row.get('campaign') or {}).get('id')}")

        rows = await self._rows(
            company_id, cid,
            "SELECT campaign.name, ad_group.id, ad_group.name, ad_group_ad.ad.id, "
            "ad_group_ad.ad.type, ad_group_ad.status, ad_group_ad.ad.final_urls, "
            "ad_group_ad.ad.responsive_search_ad.headlines, "
            "ad_group_ad.ad.responsive_search_ad.descriptions, "
            # A display ad keeps its copy under a different field, and reading only the
            # search one showed a Display ad with no headlines at all - which reads as an
            # empty ad rather than an ad this call cannot see.
            "ad_group_ad.ad.responsive_display_ad.headlines, "
            "ad_group_ad.ad.responsive_display_ad.descriptions, "
            "ad_group_ad.ad.responsive_display_ad.long_headline, "
            "ad_group_ad.policy_summary.approval_status, "
            "metrics.impressions, metrics.clicks, metrics.ctr, metrics.cost_micros, "
            "metrics.conversions FROM ad_group_ad WHERE " + " AND ".join(where) +
            " ORDER BY metrics.cost_micros DESC")
        if not rows:
            return {"success": True, "customer_id": cid, "days": days, "ads": [],
                    "instruction": "No ads came back. Say so plainly rather than describing "
                                   "ads that do not exist."}
        out = []
        for r in rows:
            a = r.get("adGroupAd") or {}
            ad = a.get("ad") or {}
            rsa = ad.get("responsiveSearchAd") or ad.get("responsiveDisplayAd") or {}
            m = r.get("metrics") or {}
            cost = _n0(m.get("costMicros")) / 1_000_000
            clicks = _n0(m.get("clicks"))
            conv = _n0(m.get("conversions"))
            out.append({
                "ad_id": str(ad.get("id")),
                "type": ad.get("type"),
                "status": a.get("status"),
                "approval": (a.get("policySummary") or {}).get("approvalStatus"),
                "campaign": (r.get("campaign") or {}).get("name"),
                "ad_group": (r.get("adGroup") or {}).get("name"),
                "ad_group_id": str((r.get("adGroup") or {}).get("id")),
                "final_url": (ad.get("finalUrls") or [None])[0],
                "headlines": [h.get("text") for h in (rsa.get("headlines") or [])],
                "descriptions": [d.get("text") for d in (rsa.get("descriptions") or [])],
                "long_headline": (rsa.get("longHeadline") or {}).get("text"),
                "impressions": _n0(m.get("impressions")),
                "clicks": clicks,
                "ctr": round(_n0(m.get("ctr")) * 100, 2),
                "cost": round(cost, 2),
                "conversions": round(conv, 2),
                "cpa": round(cost / conv, 2) if conv else None,
            })
        return {
            "success": True, "customer_id": cid, "days": days, "ads": out,
            "instruction": (
                "Compare ads inside the SAME ad group - across campaigns they are competing "
                "for different things and the comparison means nothing. An ad with few "
                "impressions has not been given a fair test yet, however bad its numbers "
                "look; say that instead of calling it a loser. Any ad whose approval is not "
                "APPROVED is a policy matter, not a performance one."),
        }

    async def set_ad_status(self, company_id: str, ad_id: str, status: str,
                            campaign_name: str = "") -> dict:
        """Pause or re-enable ONE ad, by the id `list_ads` returned.

        By id rather than by name because ads have no names - two RSAs in the same ad group
        can differ by a single headline, and the only thing that reliably tells them apart
        is the number Google gave them. Matching on copy would eventually pause the wrong
        one, and nothing in the result would reveal that it had.
        """
        want = (status or "").strip().upper()
        if want not in ("PAUSED", "ENABLED"):
            return {"success": False, "error": "status must be PAUSED or ENABLED"}
        ad_id = str(ad_id or "").strip()
        if not ad_id.isdigit():
            return {"success": False,
                    "error": "which ad? give the ad_id from list_ads - I will not guess "
                             "from the copy, since two ads can read almost the same"}
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        where = [f"ad_group_ad.ad.id = {ad_id}", "ad_group_ad.status != 'REMOVED'"]
        if (campaign_name or "").strip():
            safe = campaign_name.replace("'", "")
            where.append(f"campaign.name LIKE '%{safe}%'")
        rows = await self._rows(
            company_id, cid,
            "SELECT ad_group.id, ad_group_ad.status, campaign.name, campaign.id "
            "FROM ad_group_ad WHERE " + " AND ".join(where))
        if not rows:
            return {"success": False, "error": f"no ad with id {ad_id} in this account"}
        r = rows[0]
        ag_id = (r.get("adGroup") or {}).get("id")
        was = (r.get("adGroupAd") or {}).get("status")
        if was == want:
            return {"success": True, "unchanged": True, "ad_id": ad_id, "status": want,
                    "instruction": f"This ad was already {want}. Say so - nothing changed."}

        # An ad group whose last enabled ad is paused stops serving entirely. The campaign
        # stays ENABLED and the budget stays set, so nothing in the account's own reporting
        # announces that it went dark. Counted before the change, and said out loud after.
        siblings = await self._rows(
            company_id, cid,
            "SELECT ad_group_ad.ad.id FROM ad_group_ad "
            f"WHERE ad_group.id = {ag_id} AND ad_group_ad.status = 'ENABLED'")
        last_one = want == "PAUSED" and len(siblings) <= 1

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/adGroupAds:mutate",
            {"operations": [{"update": {
                "resourceName": f"customers/{cid}/adGroupAds/{ag_id}~{ad_id}",
                "status": want}, "updateMask": "status"}]},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        after = await self._rows(
            company_id, cid,
            f"SELECT ad_group_ad.status FROM ad_group_ad WHERE ad_group_ad.ad.id = {ad_id}")
        now = (after[0].get("adGroupAd") or {}).get("status") if after else None
        log.info(f"google_ads ad {ad_id} {was} -> {now}")
        out = {"success": True, "ad_id": ad_id, "was": was, "status": now,
               "campaign": (r.get("campaign") or {}).get("name"),
               "verified": {"verified": now == want}}
        if now != want:
            out["problem"] = (f"Google accepted the change but the ad is {now}, not {want} - "
                              "say that rather than reporting it done")
        if last_one and now == "PAUSED":
            out["ad_group_now_dark"] = True
            out["instruction"] = ("SAY THIS: that was the last enabled ad in its ad group, "
                                  "so the ad group has stopped serving even though the "
                                  "campaign is still on. A replacement ad has to go live "
                                  "before it can run again.")
        return out

    async def keyword_performance(self, company_id: str, campaign_name: str = "",
                                  days: int = 30, limit: int = 50) -> dict:
        """What each keyword actually did, and why Google rates it the way it does.

        `search_terms` answers a different question: what people TYPED. This answers what
        the account is BUYING - the keyword is the thing with a bid on it, and it is the
        only level where cost, CPA and Quality Score line up against a decision somebody
        can act on. Auditing search terms alone finds waste to block; this finds bids to
        change.

        Quality Score comes back in the same rows rather than through a second tool, which
        is not a saving but a correctness point: score and spend belong to the same
        keyword, and split across two calls they can be read against each other while
        describing different date ranges. The three components matter more than the number
        - a 4/10 caused by landing page experience is a website problem, and raising the
        bid on it just pays more for the same disappointment.

        Every figure is Google's. Nothing here is estimated, and a keyword with no
        impressions is returned as a keyword with no impressions rather than dropped, since
        "this never ran" is often the actual finding.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        days = max(1, min(int(days or 30), 365))
        where = [_date_where(days),
                 "ad_group_criterion.status != 'REMOVED'",
                 # A DELETED CAMPAIGN STILL REPORTS ITS KEYWORDS. Found live: two keywords
                 # came back from campaigns removed earlier the same day, with a clean
                 # status of their own - the criterion is only REMOVED if it was removed
                 # individually. Reported as-is they would invite a bid change on a
                 # campaign that no longer exists.
                 "campaign.status != 'REMOVED'",
                 "ad_group.status != 'REMOVED'",
                 "ad_group_criterion.negative = false"]
        if (campaign_name or "").strip():
            row, problem = await self._one_campaign(company_id, cid, campaign_name)
            if problem:
                return problem
            where.append(f"campaign.id = {(row.get('campaign') or {}).get('id')}")

        rows = await self._rows(
            company_id, cid,
            "SELECT campaign.name, ad_group.name, ad_group_criterion.keyword.text, "
            "ad_group_criterion.keyword.match_type, ad_group_criterion.status, "
            "ad_group_criterion.cpc_bid_micros, "
            "ad_group_criterion.quality_info.quality_score, "
            "ad_group_criterion.quality_info.creative_quality_score, "
            "ad_group_criterion.quality_info.search_predicted_ctr, "
            "ad_group_criterion.quality_info.post_click_quality_score, "
            "metrics.impressions, metrics.clicks, metrics.ctr, metrics.cost_micros, "
            "metrics.conversions, metrics.conversions_value, metrics.average_cpc "
            "FROM keyword_view WHERE " + " AND ".join(w for w in where if w) +
            " ORDER BY metrics.cost_micros DESC")
        if not rows:
            return {"success": True, "customer_id": cid, "days": days, "keywords": [],
                    "instruction": "No keyword data came back. Say that plainly - it means "
                                   "either nothing has run yet or this account has no "
                                   "keywords, and both are worth knowing. Do not fill the "
                                   "gap with example figures."}

        out = []
        for r in rows[:max(1, min(int(limit or 50), 200))]:
            c = r.get("adGroupCriterion") or {}
            q = c.get("qualityInfo") or {}
            m = r.get("metrics") or {}
            cost = _n0(m.get("costMicros")) / 1_000_000
            clicks = _n0(m.get("clicks"))
            conv = float(m.get("conversions") or 0)
            bid = _n0(c.get("cpcBidMicros"))
            out.append({
                "keyword": (c.get("keyword") or {}).get("text"),
                "match_type": (c.get("keyword") or {}).get("matchType"),
                "status": c.get("status"),
                "campaign": (r.get("campaign") or {}).get("name"),
                "ad_group": (r.get("adGroup") or {}).get("name"),
                "bid": round(bid / 1_000_000, 2) if bid else None,
                "impressions": _n0(m.get("impressions")),
                "clicks": clicks,
                "ctr": round(float(m.get("ctr") or 0) * 100, 2),
                "avg_cpc": round(_n0(m.get("averageCpc")) / 1_000_000, 2),
                "cost": round(cost, 2),
                "conversions": round(conv, 2),
                # DIVISION BY ZERO IS NOT A ZERO. A keyword with no conversions has NO CPA -
                # it has spent money for nothing, and writing 0.0 there would read as free.
                "cpa": round(cost / conv, 2) if conv else None,
                "conversion_rate": round(conv / clicks * 100, 2) if clicks else None,
                "value": round(float(m.get("conversionsValue") or 0), 2),
                "quality_score": q.get("qualityScore"),
                "expected_ctr": q.get("searchPredictedCtr"),
                "ad_relevance": q.get("creativeQualityScore"),
                "landing_page": q.get("postClickQualityScore"),
            })

        spend = round(sum(k["cost"] for k in out), 2)
        no_conv = [k for k in out if k["cost"] > 0 and not k["conversions"]]
        return {
            "success": True, "customer_id": cid, "days": days,
            "keywords": out, "total_spend": spend,
            "spend_without_conversions": round(sum(k["cost"] for k in no_conv), 2),
            "instruction": (
                "These are Google's own figures - quote them, do not round them into a "
                "story. Where quality_score is low, the component that caused it is the "
                "thing to talk about: ad_relevance is a copy problem, landing_page is a "
                "website problem, and expected_ctr is usually a match-type problem. A "
                "keyword that spent with no conversions is a candidate to pause or re-bid, "
                "but say what it cost and let the founder decide - and remember a low "
                "click count proves nothing either way yet."),
        }

    async def _one_campaign(self, company_id: str, cid: str, name: str,
                            *, status: str = "") -> tuple[dict | None, dict | None]:
        """Exactly one campaign matching this name, or an answer explaining why not.

        Shared because every write below has the same first problem and the same right
        response to it: a name that matches two campaigns is a QUESTION, not a list to act
        on. Picking one spends the founder's money on something they did not name, and the
        match itself says nothing about which they meant.
        """
        safe = (name or "").replace("'", "").strip()
        if not safe:
            # NOTHING TO GUESS WHEN THERE IS ONLY ONE. Refusing an unnamed campaign is the
            # right answer in an account with several - picking one would spend the
            # founder's money on something they did not name. In an account holding exactly
            # one, it is not a guess, it is the answer, and asking for it is asking them to
            # read back a fact the account already states.
            #
            # Measured, and it cost every change request in the harness: told to block a
            # search term, raise a bid, or replace the worst ad, the specialist planned the
            # right tool, called nothing, and replied "which campaign?" - on an account
            # with one campaign in it. Three different tasks, one wasted turn each.
            only = await self._rows(
                company_id, cid,
                "SELECT campaign.id, campaign.name, campaign.status, "
                "campaign_budget.resource_name, campaign_budget.amount_micros "
                "FROM campaign WHERE campaign.status != 'REMOVED'"
                + (f" AND campaign.status = '{status}'" if status else ""))
            if len(only) == 1:
                log.info("google_ads: no campaign named, and the account holds exactly one "
                         f"- using '{(only[0].get('campaign') or {}).get('name')}'")
                return only[0], None
            if not only:
                return None, {"success": False,
                              "error": "there are no campaigns in this account yet"}
            return None, {
                "success": False, "ambiguous": True,
                "matches": [(r.get("campaign") or {}).get("name") for r in only],
                "error": f"which campaign? this account has {len(only)}: "
                         + ", ".join((r.get("campaign") or {}).get("name") or "?"
                                     for r in only[:6]),
                "instruction": "Ask which one, and list them - naming them is the whole "
                               "help, and picking one for them spends money on a campaign "
                               "they did not choose."}
        where = f"campaign.name LIKE '%{safe}%'"
        if status:
            where += f" AND campaign.status = '{status}'"
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT campaign.id, campaign.name, campaign.status, "
                      f"campaign_budget.resource_name, campaign_budget.amount_micros "
                      f"FROM campaign WHERE {where} AND campaign.status != 'REMOVED'"},
            login_customer_id=cid)
        if st != 200:
            return None, {"success": False, "error": self._error_of(body)}
        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        if not rows:
            return None, {"success": False, "error": f"no campaign matching '{name}'"}
        if len(rows) > 1:
            return None, {"success": False, "ambiguous": True,
                          "matches": [(r.get("campaign") or {}).get("name") for r in rows],
                          "error": f"{len(rows)} campaigns match '{name}' - ask which one"}
        return rows[0], None

    async def set_campaign_budget(self, company_id: str, campaign_name: str,
                                  daily_budget) -> dict:
        """Change what a campaign is allowed to spend per day.

        Returns the OLD figure beside the new one, because "budget updated" is not a
        reportable sentence - the founder is changing a rate of spend and the size of the
        change is the whole point. Doubling it and halving it read identically otherwise.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        row, problem = await self._one_campaign(company_id, cid, campaign_name)
        if problem:
            return problem

        budget = row.get("campaignBudget") or {}
        resource = budget.get("resourceName")
        if not resource:
            return {"success": False, "error": "that campaign has no editable budget "
                                               "(it may share one with others)"}
        was = round(_num(budget.get("amountMicros")) / 1_000_000, 2)
        micros = self._budget_micros(daily_budget)
        now = round(micros / 1_000_000, 2)
        if micros == _num(budget.get("amountMicros")):
            return {"success": True, "unchanged": True, "campaign": (row.get("campaign") or {}).get("name"),
                    "daily_budget": now,
                    "instruction": "It is already set to that. Say so rather than reporting a change."}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/campaignBudgets:mutate",
            {"operations": [{"update": {"resourceName": resource, "amountMicros": micros},
                             "updateMask": "amount_micros"}]},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        name = (row.get("campaign") or {}).get("name")
        camp_id = (row.get("campaign") or {}).get("id")
        live = (row.get("campaign") or {}).get("status") == "ENABLED"
        log.info(f"google_ads budget '{name}' {was} -> {now}/day")
        check = await self._verify_campaign(company_id, cid, camp_id,
                                            expect={"daily_budget": now})
        return {"success": True, "campaign": name, "was": was, "daily_budget": now,
                "is_live": live, "customer_id": cid, "verified": check,
                "instruction": (
                    f"State BOTH numbers - it went from {was} to {now} a day. "
                    + ("This campaign is LIVE, so that is the new rate of spend from now."
                       if live else
                       "This campaign is PAUSED, so nothing is spent until it is enabled."))}

    async def add_negative_keywords(self, company_id: str, campaign_name: str,
                                    terms: list[str]) -> dict:
        """Stop a campaign matching queries it should never have matched.

        The one post-launch change that only ever REDUCES spend, which is why it is here
        before the ones that raise it. Added at campaign level so they apply to every ad
        group, which is what somebody means by "stop showing for that".
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        clean, seen = [], set()
        for t in (terms or []):
            t = " ".join(str(t).split()).strip().lower()
            if t and t not in seen:
                seen.add(t)
                clean.append(t)
        if not clean:
            return {"success": False, "error": "no terms given"}
        row, problem = await self._one_campaign(company_id, cid, campaign_name)
        if problem:
            return problem

        camp_id = (row.get("campaign") or {}).get("id")
        ops = [{"create": {"campaign": f"customers/{cid}/campaigns/{camp_id}",
                           "negative": True,
                           "keyword": {"text": t, "matchType": "PHRASE"}}}
               for t in clean]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/campaignCriteria:mutate",
            {"operations": ops}, login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        name = (row.get("campaign") or {}).get("name")
        log.info(f"google_ads +{len(clean)} negatives on '{name}'")
        check = await self._verify_keywords(company_id, cid, camp_id, clean, negative=True)
        return {"success": True, "campaign": name, "added": len(clean),
                "terms": clean, "customer_id": cid, "verified": check,
                "instruction": ("Say which terms were blocked, in their own words. These "
                                "are PHRASE negatives, so they also block queries that "
                                "contain them - worth saying, because it is wider than the "
                                "exact words they gave.")}

    async def add_keywords(self, company_id: str, campaign_name: str,
                           keywords: list[str], match_type: str = "PHRASE") -> dict:
        """Add keywords to a live campaign's ad group.

        The opposite direction from negatives, and treated more carefully for it: this
        WIDENS what the campaign will match, so it can only increase spend. Nothing here
        invents a keyword - an empty list is refused rather than filled in, for the same
        reason the create path refuses ad copy it was not given.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        clean, seen = [], set()
        for k in (keywords or []):
            k = " ".join(str(k).split()).strip().lower()
            if k and k not in seen:
                seen.add(k)
                clean.append(k)
        if not clean:
            return {"success": False, "error": "no keywords given - I will not invent them"}
        mt = (match_type or "PHRASE").upper()
        if mt not in ("EXACT", "PHRASE", "BROAD"):
            mt = "PHRASE"

        row, problem = await self._one_campaign(company_id, cid, campaign_name)
        if problem:
            return problem
        camp_id = (row.get("campaign") or {}).get("id")

        # Shared with the bid tools - see _ad_group_of. This was written out here
        # first and the second copy would have been the moment they drifted.
        ag_id, problem = await self._ad_group_of(company_id, cid, camp_id)
        if problem:
            return problem
        ops = [{"create": {"adGroup": f"customers/{cid}/adGroups/{ag_id}",
                           "status": "ENABLED",
                           "keyword": {"text": k, "matchType": mt}}}
               for k in clean]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/adGroupCriteria:mutate",
            {"operations": ops}, login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        name = (row.get("campaign") or {}).get("name")
        live = (row.get("campaign") or {}).get("status") == "ENABLED"
        log.info(f"google_ads +{len(clean)} {mt} keywords on '{name}'")
        check = await self._verify_keywords(company_id, cid, camp_id, clean)
        return {"success": True, "campaign": name, "added": len(clean),
                "keywords": clean, "match_type": mt, "is_live": live, "customer_id": cid,
                "verified": check,
                "instruction": (
                    f"Say which keywords were added and that they are {mt} match. "
                    + ("This campaign is LIVE, so it can start matching these today - that "
                       "widens what it spends on."
                       if live else
                       "This campaign is PAUSED, so nothing changes until it is enabled."))}

    async def _report_rows(self, company_id: str, cid: str, query: str) -> dict:
        """Reports must distinguish a failed read from a successful empty account."""
        try:
            status, body = await self._call(
                company_id, "POST", f"customers/{cid}/googleAds:searchStream",
                {"query": query}, login_customer_id=cid)
        except httpx.HTTPError:
            return {"success": False, "error": "Could not reach Google Ads. Please retry."}
        if status != 200:
            return {"success": False, "error": self._error_of(body)}
        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        return {"success": True, "rows": rows}

    async def _rows(self, company_id: str, cid: str, query: str) -> list:
        """One GAQL query, flattened. searchStream answers in chunks; nothing here cares."""
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": query}, login_customer_id=cid)
        if st != 200:
            return []
        out = []
        for chunk in (body.get("_list") or [body]):
            out.extend(chunk.get("results") or [])
        return out

    async def _verify_keywords(self, company_id: str, cid: str, camp_id,
                               texts: list[str], *, negative: bool = False) -> dict:
        """Which of these keywords Google actually holds now, and in what state.

        Counting rows would answer "how many" when the question is "did MINE land". A
        keyword can be rejected on its own while the mutate succeeds, and a bid can be
        rounded to the billable unit - both are invisible to a count and both change what
        the founder is being told.
        """
        want = {" ".join(str(t).split()).lower() for t in (texts or []) if str(t).strip()}
        if not want:
            return {}
        rows = await self._rows(
            company_id, cid,
            "SELECT ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type, "
            "ad_group_criterion.status, ad_group_criterion.negative, "
            "ad_group_criterion.cpc_bid_micros FROM ad_group_criterion "
            f"WHERE campaign.id = {camp_id} AND ad_group_criterion.type = 'KEYWORD' "
            "AND ad_group_criterion.status != 'REMOVED'")
        live = {}
        for r in rows:
            c = r.get("adGroupCriterion") or {}
            if bool(c.get("negative")) is not negative:
                continue
            text = ((c.get("keyword") or {}).get("text") or "").lower()
            bid = _num(c.get("cpcBidMicros"))
            live[text] = {"status": c.get("status"),
                          "match_type": (c.get("keyword") or {}).get("matchType"),
                          "bid": round(bid / 1_000_000, 2) if bid else None}
        found = {t: live[t] for t in want if t in live}
        out = {"verified": True, "present": len(found), "of": len(want)}
        missing = sorted(want - set(found))
        if missing:
            # Named, not counted. "3 of 5 landed" leaves the founder unable to act; the two
            # that did not are the whole content of the message.
            out["missing"] = missing
            out["problem"] = ("Google accepted the change but these are not in the account: "
                              + ", ".join(missing))
        else:
            out["state"] = found
        return out

    async def _verify_campaign(self, company_id: str, cid: str, camp_id,
                               expect: dict | None = None) -> dict:
        """Read the campaign back FROM GOOGLE after changing it, and say what is really there.

        An http 200 on a mutate means Google accepted the request. It does not mean the
        account now looks the way the caller thinks. A budget can be rounded, a campaign can
        come back from Google's own review in a different state, an ad can be created and
        immediately disapproved, and a keyword add can land in an ad group nobody meant. In
        every one of those cases the mutate succeeded and the account is not what was just
        reported to the founder.

        So the answer to "did it work" comes from Google, never from what we sent - the same
        rule `list_campaigns` already follows. The founder is told what IS, not what was
        asked for, and when the two differ that difference is the most important thing on
        the screen. A verification that quietly agreed with the request would be worse than
        none: it would look like proof.
        """
        out: dict = {}
        rows = await self._rows(
            company_id, cid,
            "SELECT campaign.id, campaign.name, campaign.status, "
            "campaign.advertising_channel_type, campaign_budget.amount_micros "
            f"FROM campaign WHERE campaign.id = {camp_id}")
        if not rows:
            # THE CAMPAIGN IS NOT THERE. Never silently pass: a mutate that returned 200
            # against a campaign that cannot be read back is exactly the case this exists for.
            return {"verified": False,
                    "problem": "Google accepted the change but the campaign cannot be read "
                               "back - do not report this as done until it appears"}
        c = rows[0].get("campaign") or {}
        micros = _num((rows[0].get("campaignBudget") or {}).get("amountMicros"))
        out.update({
            "verified": True,
            "status": c.get("status"),
            "type": c.get("advertisingChannelType"),
            "daily_budget": round(micros / 1_000_000, 2) if micros else None,
        })

        crit = await self._rows(
            company_id, cid,
            "SELECT ad_group_criterion.criterion_id, ad_group_criterion.negative, "
            "ad_group_criterion.status FROM ad_group_criterion "
            f"WHERE campaign.id = {camp_id} AND ad_group_criterion.type = 'KEYWORD' "
            "AND ad_group_criterion.status != 'REMOVED'")
        out["keywords"] = sum(
            1 for r in crit if not (r.get("adGroupCriterion") or {}).get("negative"))
        out["negatives"] = sum(
            1 for r in crit if (r.get("adGroupCriterion") or {}).get("negative"))

        ads = await self._rows(
            company_id, cid,
            "SELECT ad_group_ad.ad.id, ad_group_ad.status, "
            "ad_group_ad.policy_summary.approval_status FROM ad_group_ad "
            f"WHERE campaign.id = {camp_id} AND ad_group_ad.status != 'REMOVED'")
        out["ads"] = len(ads)
        # Disapproval is not a failure of the mutate - the ad exists. It IS the difference
        # between a campaign that can serve and one that cannot, so it is never dropped.
        bad = [((r.get("adGroupAd") or {}).get("policySummary") or {}).get("approvalStatus")
               for r in ads]
        blocked = [b for b in bad if b in ("DISAPPROVED", "AREA_OF_INTEREST_ONLY")]
        if blocked:
            out["ads_not_serving"] = len(blocked)

        # WHERE IT RUNS, read back from the account. Campaigns once shipped worldwide
        # because targeting was dropped between the approval card and the mutate, and
        # nothing in the result would have shown it - "campaign created" is true either
        # way. Now the answer to "is it targeted" comes from Google.
        geo = await self._rows(
            company_id, cid,
            "SELECT campaign_criterion.location.geo_target_constant FROM campaign_criterion "
            f"WHERE campaign.id = {camp_id} AND campaign_criterion.type = 'LOCATION' "
            "AND campaign_criterion.negative = false")
        out["locations_targeted"] = len(geo)
        if not geo:
            out["serves_worldwide"] = True

        if (out.get("type") or "") == "PERFORMANCE_MAX":
            out["asset_groups"] = len(await self._rows(
                company_id, cid,
                f"SELECT asset_group.id FROM asset_group WHERE campaign.id = {camp_id} "
                "AND asset_group.status != 'REMOVED'"))

        # WHERE REALITY DISAGREES WITH THE REQUEST. Reported as its own field rather than
        # folded into the numbers, because a caller that only reads `success` should still
        # be able to find this, and a founder reading the reply should see it named.
        differs = []
        for key, want in (expect or {}).items():
            got = out.get(key)
            if want is None or got is None:
                continue
            if isinstance(want, float) or isinstance(got, float):
                same = abs(float(want) - float(got)) < 0.01
            else:
                same = str(want).upper() == str(got).upper()
            if not same:
                differs.append(f"{key}: asked for {want}, Google has {got}")
        if differs:
            out["mismatch"] = differs
        return out

    async def _ad_group_of(self, company_id: str, cid: str, camp_id) -> tuple[str | None, dict | None]:
        """The one ad group in this campaign, or the reason there isn't one."""
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT ad_group.id, ad_group.name FROM ad_group "
                      f"WHERE campaign.id = {camp_id} AND ad_group.status != 'REMOVED'"},
            login_customer_id=cid)
        if st != 200:
            return None, {"success": False, "error": self._error_of(body)}
        groups = []
        for chunk in (body.get("_list") or [body]):
            groups.extend(chunk.get("results") or [])
        if not groups:
            # Says WHAT IS TRUE, not what one caller wanted. This resolver serves the
            # keyword-bid path and the ad-copy path alike, and its message was written for
            # the first: asked to check ad copy on a Performance Max campaign, the answer
            # came back about keyword bids, which reads as a non-sequitur and invites the
            # model to narrate something else instead.
            return None, {"success": False,
                          "error": ("that campaign has no ad group. Performance Max never "
                                    "has one - it runs on asset groups, which hold neither "
                                    "keywords nor responsive search ads; a Search campaign "
                                    "with none has had them all removed. Either way this "
                                    "cannot be done on that campaign."),
                          "instruction": ("Say which campaign it was and that its type does "
                                          "not support this. Do not substitute a different "
                                          "campaign or describe the work as done.")}
        if len(groups) > 1:
            return None, {"success": False, "ambiguous": True,
                          "matches": [(g.get("adGroup") or {}).get("name") for g in groups],
                          "error": f"that campaign has {len(groups)} ad groups - ask which"}
        return str((groups[0].get("adGroup") or {}).get("id")), None

    async def set_keyword_bid(self, company_id: str, campaign_name: str,
                              keyword: str, bid) -> dict:
        """Change what one keyword is willing to pay per click.

        The apply half of `propose_google_bid_adjust`, which could name a keyword and a new
        bid and then leave the founder to type it in themselves. A recommendation nobody
        applies is not a recommendation, it is homework - and the bid it names is stale by
        the time they get round to it.

        Reports the old bid beside the new one, for the same reason the budget change does:
        the direction and the size are the finding, not that something changed.
        """
        from app.utils.money import parse_money

        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        want, named_currency = parse_money(bid)
        if named_currency:
            currency = await self.account_currency(company_id)
            if not currency or currency != named_currency:
                return {"success": False, "error": "Restate the bid in the verified account currency"}
        if want is None or want <= 0:
            return {"success": False, "error": f"{bid!r} is not a bid I can set"}
        text = " ".join(str(keyword or "").split()).strip().lower()
        if not text:
            return {"success": False, "error": "name the keyword"}

        row, problem = await self._one_campaign(company_id, cid, campaign_name)
        if problem:
            return problem
        ag_id, problem = await self._ad_group_of(
            company_id, cid, (row.get("campaign") or {}).get("id"))
        if problem:
            return problem

        safe = text.replace("'", "")
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT ad_group_criterion.criterion_id, ad_group_criterion.keyword.text, "
                      "ad_group_criterion.cpc_bid_micros FROM ad_group_criterion "
                      f"WHERE ad_group.id = {ag_id} "
                      f"AND ad_group_criterion.keyword.text = '{safe}' "
                      "AND ad_group_criterion.status != 'REMOVED'"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}
        hits = []
        for chunk in (body.get("_list") or [body]):
            hits.extend(chunk.get("results") or [])
        if not hits:
            return {"success": False, "error": f"no keyword {text!r} in that campaign"}

        crit = hits[0].get("adGroupCriterion") or {}
        # A KEYWORD USUALLY HAS NO BID OF ITS OWN. It inherits the ad group default, and
        # Google then omits cpc_bid_micros entirely rather than sending the inherited
        # figure - which is every keyword this system creates, since the create path sets
        # no per-keyword bid. Reading it as a number crashed the tool on exactly the
        # keywords it exists to adjust. None here means inherited, not zero, and saying
        # "was: none" is the truthful answer: there was no keyword-level bid before this.
        prev = _num(crit.get("cpcBidMicros"))
        was = round(prev / 1_000_000, 2) if prev else None
        micros = _billable(want * 1_000_000)
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/adGroupCriteria:mutate",
            {"operations": [{"update": {
                "resourceName": f"customers/{cid}/adGroupCriteria/{ag_id}~{crit.get('criterionId')}",
                "cpcBidMicros": micros}, "updateMask": "cpc_bid_micros"}]},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        now = round(micros / 1_000_000, 2)
        live = (row.get("campaign") or {}).get("status") == "ENABLED"
        log.info(f"google_ads bid {text!r} {was} -> {now}")
        check = await self._verify_keywords(
            company_id, cid, (row.get("campaign") or {}).get("id"), [text])
        return {"success": True, "keyword": text, "was": was, "bid": now,
                "verified": check,
                "campaign": (row.get("campaign") or {}).get("name"), "is_live": live,
                "instruction": (
                    (f"State both numbers - {text!r} went from {was} to {now} per click. "
                     if was is not None else
                     f"{text!r} had no bid of its own before - it was using the ad group "
                     f"default - and now bids {now} per click. Say that, rather than "
                     "implying there was an old keyword bid to compare against. ")
                    + ("The campaign is LIVE, so it bids that from now."
                       if live else "The campaign is PAUSED, so nothing bids anything yet."))}

    async def pause_keywords(self, company_id: str, campaign_name: str,
                             keywords: list[str]) -> dict:
        """Stop bidding on keywords without deleting them.

        Paused rather than removed on purpose: removal loses the keyword's history, and a
        keyword turned off after a bad month is exactly the one somebody wants to look at
        again later. This is reversible; removing is not.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        wanted = [" ".join(str(k).split()).strip().lower() for k in (keywords or [])]
        wanted = [k for k in wanted if k]
        if not wanted:
            return {"success": False, "error": "no keywords given"}

        row, problem = await self._one_campaign(company_id, cid, campaign_name)
        if problem:
            return problem
        ag_id, problem = await self._ad_group_of(
            company_id, cid, (row.get("campaign") or {}).get("id"))
        if problem:
            return problem

        quoted = ", ".join("'" + k.replace("'", "") + "'" for k in wanted)
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT ad_group_criterion.criterion_id, ad_group_criterion.keyword.text "
                      f"FROM ad_group_criterion WHERE ad_group.id = {ag_id} "
                      f"AND ad_group_criterion.keyword.text IN ({quoted}) "
                      "AND ad_group_criterion.status = 'ENABLED'"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}
        hits = []
        for chunk in (body.get("_list") or [body]):
            hits.extend(chunk.get("results") or [])
        if not hits:
            return {"success": False,
                    "error": "none of those keywords are active in that campaign"}

        found = [((h.get("adGroupCriterion") or {}).get("criterionId"),
                  ((h.get("adGroupCriterion") or {}).get("keyword") or {}).get("text"))
                 for h in hits]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/adGroupCriteria:mutate",
            {"operations": [{"update": {
                "resourceName": f"customers/{cid}/adGroupCriteria/{ag_id}~{c}",
                "status": "PAUSED"}, "updateMask": "status"} for c, _ in found]},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        names = [n for _, n in found]
        missed = [k for k in wanted if k not in names]
        log.info(f"google_ads paused {len(names)} keyword(s)")
        check = await self._verify_keywords(
            company_id, cid, (row.get("campaign") or {}).get("id"), names)
        return {"success": True, "paused": names, "not_found": missed,
                "verified": check,
                "campaign": (row.get("campaign") or {}).get("name"),
                "instruction": ("Say which keywords stopped, and name any in `not_found` "
                                "that were already off or never there - silence about those "
                                "reads as if they were handled.")}

    async def resolve_locations(self, company_id: str, names: list[str],
                                country_hint: str = "") -> dict:
        """Turn the words a founder used into the places Google actually targets.

        THE AMBIGUITY IS THE WHOLE PROBLEM. "Delhi" is a Union Territory in India and also
        two towns in the United States, and Google will happily take either. Picking one
        silently is how a campaign aimed at India runs in Ohio on the founder's money, so a
        name that resolves to more than one country comes back as a QUESTION.

        A country-level match wins over a city of the same name, because that is what
        somebody naming a country means. Anything still ambiguous after that is returned
        for a person to settle.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        wanted = []
        for n in (names or []):
            n = " ".join(str(n).split()).strip()
            if n and n.lower() not in {w.lower() for w in wanted}:
                wanted.append(n)
        if not wanted:
            return {"success": True, "resolved": [], "ambiguous": [], "unknown": []}

        quoted = ", ".join("'" + n.replace("'", "") + "'" for n in wanted)
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:search",
            {"query": "SELECT geo_target_constant.id, geo_target_constant.name, "
                      "geo_target_constant.target_type, geo_target_constant.country_code "
                      "FROM geo_target_constant "
                      f"WHERE geo_target_constant.name IN ({quoted}) "
                      "AND geo_target_constant.status = 'ENABLED'"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        hits: dict[str, list[dict]] = {}
        for r in (body.get("results") or []):
            g = r.get("geoTargetConstant") or {}
            key = str(g.get("name") or "").lower()
            hits.setdefault(key, []).append({
                "id": str(g.get("id") or ""),
                "name": g.get("name"),
                "type": g.get("targetType"),
                "country": g.get("countryCode"),
            })

        resolved, ambiguous, unknown = [], [], []
        hint = (country_hint or "").upper()
        for n in wanted:
            found = hits.get(n.lower()) or []
            if not found:
                unknown.append(n)
                continue
            if len(found) > 1:
                # A country beats a same-named city - naming a country means the country.
                countries = [f for f in found if (f["type"] or "").lower() == "country"]
                narrowed = countries or ([f for f in found if f["country"] == hint] if hint else [])
                if len(narrowed) == 1:
                    resolved.append(narrowed[0])
                    continue
                ambiguous.append({"name": n, "options": found[:6]})
                continue
            resolved.append(found[0])

        return {"success": True, "customer_id": cid,
                "resolved": resolved, "ambiguous": ambiguous, "unknown": unknown,
                "instruction": (
                    "Some place names match more than one real location - list the options "
                    "with their country and ask which was meant. Do NOT pick one: a campaign "
                    "aimed at one country running in another spends the whole budget wrong."
                    if ambiguous else None)}

    async def resolve_language(self, company_id: str, code: str = "en") -> str | None:
        """The language constant id for a code, or None. Cheap and cached by Google."""
        cid = await self.customer_id(company_id)
        if not cid:
            return None
        safe = (code or "en").replace("'", "")[:8]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:search",
            {"query": "SELECT language_constant.id, language_constant.code "
                      f"FROM language_constant WHERE language_constant.code = '{safe}'"},
            login_customer_id=cid)
        if st != 200:
            return None
        for r in (body.get("results") or []):
            lid = ((r.get("languageConstant") or {}).get("id"))
            if lid:
                return str(lid)
        return None

    async def list_conversion_actions(self, company_id: str) -> dict:
        """What this account actually counts as a conversion.

        Reporting showed conversions, CPA and ROAS without anything able to say what a
        conversion IS - so "12 conversions" could have been twelve purchases or twelve
        newsletter signups, and no advice built on it meant anything. An account with none
        enabled is the sharper case: every campaign in it optimises toward a number that
        never moves, and nothing in the product said so.

        See `create_conversion_action` for the other half. Creating one used to be left out
        because an untagged action reports zero forever while looking configured - worse
        than an empty list, which at least tells the truth. That risk is real, but the
        answer to it is not to refuse: it is to hand back the tag that makes the action
        work, and to make "configured but never fired" something anybody can see, which
        `conversion_tracking_health` now does.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:search",
            {"query": "SELECT conversion_action.id, conversion_action.name, "
                      "conversion_action.status, conversion_action.type, "
                      "conversion_action.category, conversion_action.primary_for_goal, "
                      "conversion_action.counting_type FROM conversion_action"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        actions = []
        for r in (body.get("results") or []):
            c = r.get("conversionAction") or {}
            # Google keeps REMOVED actions in the list forever. They count nothing and
            # cannot be brought back, so carrying them makes an account look busier than
            # it is - and the whole point of this call is an honest picture of what counts.
            if c.get("status") == "REMOVED":
                continue
            actions.append({
                "id": str(c.get("id") or ""),
                "name": c.get("name"),
                "status": c.get("status"),
                "type": c.get("type"),
                "category": c.get("category"),
                "primary": bool(c.get("primaryForGoal")),
                "counting": c.get("countingType"),
            })
        live = [a for a in actions if a["status"] == "ENABLED"]
        primary = [a for a in live if a["primary"]]
        return {"success": True, "customer_id": cid, "actions": actions,
                "total": len(actions), "enabled": len(live),
                "primary": [a["name"] for a in primary],
                "instruction": (
                    "Name what this account counts as a conversion, and say which are "
                    "PRIMARY - those are what bidding optimises toward. Two very different "
                    "things can both be 'a conversion' (a purchase and a newsletter signup), "
                    "so a CPA figure means nothing until the founder knows which one it "
                    "counted."
                    if live else
                    "NOTHING is set up to count as a conversion in this account. Say that "
                    "plainly: every conversion, CPA and ROAS figure will read as zero no "
                    "matter how the ads perform, and no campaign can optimise toward an "
                    "outcome. It needs setting up in Google Ads with the site tagged - that "
                    "is not something to do from here.")}

    #: Conversion categories Google accepts, as the founder is likely to name them. The
    #: list is Google's, not an opinion about which outcomes matter.
    CONVERSION_CATEGORIES = (
        "PURCHASE", "SUBMIT_LEAD_FORM", "SIGNUP", "BOOK_APPOINTMENT", "REQUEST_QUOTE",
        "CONTACT", "PHONE_CALL_LEAD", "DOWNLOAD", "ADD_TO_CART", "BEGIN_CHECKOUT",
        "SUBSCRIBE_PAID", "PAGE_VIEW", "OUTBOUND_CLICK", "ENGAGEMENT", "DEFAULT",
    )

    async def create_conversion_action(self, company_id: str, name: str,
                                       category: str = "", value=None,
                                       counting: str = "ONE_PER_CLICK",
                                       primary: bool = True,
                                       action_type: str = "WEBPAGE") -> dict:
        """Create something for this account to count, and hand back the tag that counts it.

        The half that was missing, and the reason it was missing is worth keeping in view:
        a conversion action created in Google does nothing at all until the site fires it.
        Left there untagged it reports zero forever while looking perfectly configured, and
        every CPA and ROAS built on it reads as failure. So the tag snippets come back with
        the action rather than being left for somebody to go and find, and the reply says
        in plain words that nothing is being counted yet.

        A conversion VALUE is a fact about the business - what a lead or a sale is worth -
        and is never assumed. Without one the action counts events and leaves value at
        zero, which is honest; a made-up value would flow straight into ROAS and into every
        bidding decision made from it.

        Deliberately not created live-and-primary by accident: making an action primary
        changes what smart bidding optimises toward across the whole account, so it is
        stated explicitly here rather than defaulted quietly in the caller.
        """
        clean = " ".join(str(name or "").split())
        if not clean:
            return {"success": False,
                    "error": "name the conversion - what is it the founder wants counted?"}
        cat = (category or "").strip().upper().replace(" ", "_")
        if cat and cat not in self.CONVERSION_CATEGORIES:
            return {"success": False,
                    "error": f"'{category}' is not a Google conversion category - one of: "
                             + ", ".join(self.CONVERSION_CATEGORIES).lower(),
                    "instruction": "Ask which of these the outcome actually is rather than "
                                   "picking the closest-sounding one: the category changes "
                                   "how Google reports and bids on it."}
        if not cat:
            return {"success": False,
                    "error": "which kind of conversion is this? one of: "
                             + ", ".join(self.CONVERSION_CATEGORIES).lower(),
                    "instruction": "Do not guess the category. A signup counted as a "
                                   "purchase distorts every value figure built on it."}
        count = (counting or "ONE_PER_CLICK").strip().upper()
        if count not in ("ONE_PER_CLICK", "MANY_PER_CLICK"):
            count = "ONE_PER_CLICK"

        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        # GOOGLE RESERVES THE NAME FOREVER, including for actions that were removed -
        # measured: recreating a removed action fails with DUPLICATE_NAME. So this asks
        # for every status rather than reusing list_conversion_actions, which hides removed
        # rows on purpose. Without the wider query the caller sails past this guard and
        # gets Google's bare "DUPLICATE_NAME" instead of something they can act on.
        same = [r.get("conversionAction") or {} for r in await self._rows(
            company_id, cid,
            "SELECT conversion_action.id, conversion_action.name, conversion_action.status "
            f"FROM conversion_action WHERE conversion_action.name = '{clean.replace(chr(39), "")}'")]
        if same:
            live_one = next((a for a in same if a.get("status") != "REMOVED"), None)
            if live_one:
                # TWO ACTIONS WITH ONE NAME IS A COUNTING BUG, not a duplicate row. Both
                # fire, both report, and the account's conversion total silently doubles.
                return {"success": False, "already_exists": True,
                        "action": {"id": str(live_one.get("id")), "name": live_one.get("name"),
                                   "status": live_one.get("status")},
                        "error": f"'{clean}' already exists in this account "
                                 f"({live_one.get('status')})",
                        "instruction": "Do not create a second one - both would fire and "
                                       "the conversion count would double. Use the existing "
                                       "action, or rename this one if it is genuinely "
                                       "different."}
            return {"success": False, "name_taken": True,
                    "error": f"'{clean}' was used by a conversion action that has since "
                             "been removed, and Google keeps the name reserved",
                    "instruction": "The name cannot be reused - it is gone, not free. Pick "
                                   "a different one and say why, so the founder is not left "
                                   "wondering where their conversion went."}

        create = {
            "name": clean, "type": (action_type or "WEBPAGE").strip().upper(),
            "category": cat, "status": "ENABLED",
            "primaryForGoal": bool(primary), "countingType": count,
        }
        from app.utils.money import parse_usd
        worth = parse_usd(value) if value not in (None, "") else None
        if worth is not None:
            create["valueSettings"] = {"defaultValue": float(worth),
                                       "alwaysUseDefaultValue": True}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/conversionActions:mutate",
            {"operations": [{"create": create}]}, login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}
        rn = ((body.get("results") or [{}])[0]).get("resourceName") or ""
        action_id = rn.split("/")[-1] if rn else None

        # Read the tag back from Google. It is generated by them, per action, and it is the
        # only part of this that actually makes the counting happen.
        snippets = await self._rows(
            company_id, cid,
            "SELECT conversion_action.name, conversion_action.tag_snippets, "
            f"conversion_action.status FROM conversion_action "
            f"WHERE conversion_action.id = {action_id}") if action_id else []
        tags = []
        for t in (((snippets[0].get("conversionAction") or {}).get("tagSnippets") or [])
                  if snippets else []):
            tags.append({"type": t.get("type"), "format": t.get("pageFormat"),
                         "global_site_tag": t.get("globalSiteTag"),
                         "event_snippet": t.get("eventSnippet")})

        log.info(f"google_ads created conversion action '{clean}' ({action_id}) cat={cat}")
        return {
            "success": True, "action_id": action_id, "name": clean, "category": cat,
            "counting": count, "primary": bool(primary),
            "value": float(worth) if worth is not None else None,
            "customer_id": cid, "tag_snippets": tags,
            "counting_yet": False,
            "instruction": (
                "SAY THIS FIRST: the action exists in Google but is counting NOTHING yet. "
                "It only starts counting once the tag is installed on the site - the global "
                "site tag on every page, and the event snippet on the page or button that "
                "marks the conversion. Offer to hand the founder the snippets or to have "
                "someone install them. Until then every conversion, CPA and ROAS figure "
                "still reads zero, and smart bidding still has nothing to steer by."
                + (" No value was set, so this counts events without valuing them - which "
                   "is correct unless the founder says what one is worth."
                   if worth is None else
                   f" Each one is valued at {worth}, which the founder gave.")
                + ("" if primary else
                   " It is a SECONDARY action: it will be reported but smart bidding will "
                   "not steer by it. Say so, and say that making it the outcome the "
                   "account optimises toward is the founder's call - they can mark it "
                   "primary in Google Ads once it is tagged and actually recording.")),
        }

    async def conversion_tracking_health(self, company_id: str, days: int = 30) -> dict:
        """Is anything actually being counted - or does it only look that way?

        The failure this exists for is silent by design. A conversion action that was never
        tagged, or whose tag was removed in a site rebuild, keeps its ENABLED status and
        keeps appearing in every list. Nothing in Google says "this stopped working"; the
        number simply stays at zero, and zero is indistinguishable from ads that are not
        converting. Whole optimisation conversations have been had about the second problem
        when the first was the real one.

        So the question asked here is not "is tracking configured" but "has each of these
        recorded anything recently", which is the only version that can tell them apart.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        setting = await self._rows(
            company_id, cid,
            "SELECT customer.conversion_tracking_setting.conversion_tracking_status, "
            "customer.conversion_tracking_setting.conversion_tracking_id FROM customer")
        cs = (((setting[0].get("customer") or {}) if setting else {})
              .get("conversionTrackingSetting") or {})

        rows = await self._rows(
            company_id, cid,
            "SELECT conversion_action.id, conversion_action.name, "
            "conversion_action.status, conversion_action.category, "
            "conversion_action.primary_for_goal, metrics.all_conversions "
            f"FROM conversion_action WHERE {_date_where(days)}")
        seen: dict[str, dict] = {}
        for r in rows:
            c = r.get("conversionAction") or {}
            if c.get("status") == "REMOVED":
                continue
            key = str(c.get("id"))
            got = seen.setdefault(key, {
                "id": key, "name": c.get("name"), "status": c.get("status"),
                "category": c.get("category"), "primary": bool(c.get("primaryForGoal")),
                "conversions": 0.0})
            got["conversions"] += _n0((r.get("metrics") or {}).get("allConversions"))

        actions = sorted(seen.values(), key=lambda a: -a["conversions"])
        live = [a for a in actions if a["status"] == "ENABLED"]
        silent = [a for a in live if a["conversions"] <= 0]
        working = [a for a in live if a["conversions"] > 0]

        out = {"success": True, "customer_id": cid, "days": days,
               "tracking_status": cs.get("conversionTrackingStatus"),
               "tracking_id": cs.get("conversionTrackingId"),
               "actions": actions, "recording": len(working), "silent": len(silent)}
        if not live:
            out["verdict"] = "nothing_enabled"
            out["instruction"] = ("No conversion action is enabled, so this account counts "
                                  "nothing at all. Every CPA and ROAS figure it reports is "
                                  "zero by construction, and no campaign can bid toward an "
                                  "outcome. Say that before discussing performance.")
        elif not working:
            out["verdict"] = "configured_but_silent"
            out["instruction"] = (
                f"{len(silent)} conversion action(s) are ENABLED and NONE has recorded "
                f"anything in {days} days. That usually means the tag is not on the site, "
                "or stopped being on it - not that the ads are failing. Check the tag "
                "before drawing any conclusion about performance, and do not recommend "
                "pausing anything on the strength of a zero that may not be real.")
        elif silent:
            out["verdict"] = "partly_silent"
            out["instruction"] = (
                "Some actions are recording and some are not: "
                + ", ".join(f"{a['name']} (nothing)" for a in silent[:4])
                + ". A silent one is usually an untagged page rather than an outcome "
                  "nobody reaches, and it is worth naming which before trusting any total.")
        else:
            out["verdict"] = "recording"
            out["instruction"] = ("Every enabled action has recorded something, so the "
                                  "conversion figures can be trusted as far as they go. "
                                  "Name which actions are PRIMARY - those are what bidding "
                                  "steers by.")
        return out

    #: currency_code per company. An ad account's billing currency is set when the account
    #: is created and cannot be changed afterwards, so this is cached for the process:
    #: asking Google again on every form would spend a network round trip re-learning a
    #: fact that is true for the life of the account.
    _CURRENCY_CACHE: dict[str, str] = {}

    async def account_currency(self, company_id: str) -> str:
        """What this ad account actually bills in, e.g. 'INR'. Empty string if unknown.

        Its own small query rather than a corner of preflight, because the callers are
        different in kind: preflight is a full readiness check run before building a
        campaign, and this answers one question that a form label needs before the founder
        can even be asked. Measured: a Bangalore founder was shown "Monthly budget (USD)"
        for an account that bills in rupees - a question they would have answered, off by
        the exchange rate.
        """
        code = ""
        cache_key = ""
        try:
            cid = await self.customer_id(company_id)
            if cid:
                cache_key = f"{company_id}:{cid}"
                cached = self._CURRENCY_CACHE.get(cache_key)
                if cached:
                    return cached
                st, body = await self._call(
                    company_id, "POST", f"customers/{cid}/googleAds:search",
                    {"query": "SELECT customer.currency_code FROM customer"},
                    login_customer_id=cid)
                if st == 200:
                    row = (body.get("results") or [{}])[0].get("customer") or {}
                    code = str(row.get("currencyCode") or "").strip().upper()
        except Exception as e:
            log.debug(f"account_currency unavailable: {e}")
        if code:
            self._CURRENCY_CACHE[cache_key] = code
        return code

    async def preflight(self, company_id: str, *, name: str = "", daily_budget=None,
                        final_url: str = "", locations: list[str] | None = None,
                        targeting: str = "", headlines: list[str] | None = None,
                        descriptions: list[str] | None = None,
                        keywords: list[str] | None = None,
                        bidding_strategy: str = "",
                        campaign_type: str = "search",
                        long_headline: str = "",
                        business_name: str = "",
                        ad_groups: list[dict] | None = None,
                        sitelinks: list[dict] | None = None,
                        callouts: list[str] | None = None,
                        lead_form: dict | None = None,
                        site_images: dict | None = None,
                        budget_currency: str = "",
                        language: str = "en",
                        target_cpa=None) -> dict:
        """Everything that would stop this campaign, found BEFORE anyone approves it.

        The guards inside `create_search_campaign` already refuse a bad campaign, and that
        is the right place for a last line of defence - but by then the founder has already
        read a plan, agreed to it, and pressed approve. Being told at that point that the
        ad copy was short is being told too late: the approval was the moment they were
        deciding, and it showed them nothing that was wrong.

        Two lists, and the difference between them is what makes this useful. ERRORS stop
        the create outright, so they are things to fix now. WARNINGS let it through and
        change what it is worth - a campaign with no conversion tracking will run, spend,
        and report nothing about whether it worked. Rolling the two together would either
        block launches over advice or hide a real blocker among suggestions.

        Never invents a problem to look thorough: a clean campaign returns two empty lists.
        """
        errors: list[str] = []
        warnings: list[str] = []
        # Performance Max is a different machine wearing the same word. It has no keywords
        # and no ad groups; it runs on pictures and smart bidding. Checking it against
        # Search's requirements would report a missing keyword list as a blocker on a
        # campaign type that has never had one.
        kind = (campaign_type or "search").lower()
        if kind not in ("search", "display", "performance_max", "pmax", "performance max"):
            return {"ready": False, "errors": ["Unsupported campaign type"], "warnings": []}
        is_pmax = kind in ("pmax", "performance_max", "performance max")
        # Display shares PMax's needs - pictures, a long headline, a business name - and
        # shares Search's absence of keywords. It is its own case rather than either.
        is_display = kind == "display"
        needs_pictures = is_pmax or is_display

        # ── the account ──────────────────────────────────────────────────────
        cid = await self.customer_id(company_id)
        if not cid:
            return {"ready": False, "errors": ["Google Ads is not connected, or no account "
                                               "is reachable with this login"], "warnings": []}
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:search",
            {"query": "SELECT customer.currency_code, customer.time_zone, "
                      "customer.status, customer.test_account FROM customer"},
            login_customer_id=cid)
        account = {}
        if st == 200:
            account = (body.get("results") or [{}])[0].get("customer") or {}
            if account.get("status") not in (None, "ENABLED"):
                errors.append(f"The Google Ads account is {account.get('status')} - "
                              "it cannot run campaigns in that state")
            if account.get("testAccount"):
                warnings.append("This is a TEST account - campaigns here never actually serve")
            billed = str(account.get("currencyCode") or "").upper()
            if not billed:
                errors.append("Could not verify the account currency")
            if budget_currency and billed and budget_currency.upper() != billed:
                errors.append(f"The budget is written in {budget_currency.upper()} but this "
                              f"account bills in {billed} - restate it in {billed}; nothing "
                              "here converts currencies")
        else:
            errors.append(f"Could not read the account settings ({self._error_of(body)[:80]})")

        # ── what counts as success ───────────────────────────────────────────
        if bidding_strategy and bidding_strategy not in BID_STRATEGIES:
            errors.append("Unsupported bidding strategy; choose a strategy before approval")
        if bidding_strategy == "target_cpa":
            from app.utils.money import parse_money
            cpa, cpa_currency = parse_money(target_cpa)
            if cpa is None or cpa <= 0:
                errors.append("Target CPA bidding needs a positive target CPA")
            if cpa_currency and account.get("currencyCode") and cpa_currency != account["currencyCode"]:
                errors.append("Target CPA is written in a different currency from the account")
        conv = await self.list_conversion_actions(company_id)
        if conv.get("success"):
            if not conv.get("enabled"):
                warnings.append("No conversion tracking is set up - this campaign can run, "
                                "but every conversion, CPA and ROAS figure will read zero "
                                "whatever it achieves")
            elif not conv.get("primary"):
                warnings.append("Conversion actions exist but none is marked primary - "
                                "nothing tells Google which outcome matters")
            # The pairing that quietly breaks a campaign: a strategy that steers by
            # conversions on an account that counts none. Caught here so the founder is
            # never shown a card for a campaign that cannot work.
            _, _, spec = _bidding_config(
                bidding_strategy or ("maximize_conversions" if is_pmax else "manual_cpc"))
            if spec["needs_conversions"]:
                if not conv.get("enabled"):
                    errors.append(f"{spec['label']} steers by conversions, and this account "
                                  "counts none - it would bid against a permanent zero. Use "
                                  "manual_cpc or maximize_clicks until tracking is set up.")
                else:
                    # ENABLED IS NOT THE SAME AS RECORDING, and the difference is the whole
                    # failure. An action whose tag was never installed stays ENABLED
                    # forever and reports nothing, so this check passed happily on an
                    # account that has counted zero conversions for a month - which is
                    # exactly the account smart bidding cannot work on.
                    health = await self.conversion_tracking_health(company_id, days=30)
                    if health.get("verdict") == "configured_but_silent":
                        errors.append(
                            f"{spec['label']} steers by conversions, and although this "
                            f"account has {health.get('silent')} conversion action(s) "
                            "switched on, NONE has recorded anything in 30 days. Bidding "
                            "toward that is bidding toward zero. Check the tag is on the "
                            "site, or use manual_cpc or maximize_clicks meanwhile.")

        # ── the money ────────────────────────────────────────────────────────
        if daily_budget is None or str(daily_budget).strip() == "":
            errors.append("No budget - a campaign cannot be created without one")
        else:
            from app.utils.money import parse_money
            per_day, written_currency = parse_money(daily_budget)
            if per_day is None or per_day <= 0:
                errors.append("The daily budget must be a positive amount")
            if written_currency and account.get("currencyCode") and written_currency != account["currencyCode"]:
                errors.append("The daily budget is written in a different currency from the account")
            if per_day is not None and 0 < per_day <= 1.0:
                warnings.append(f"A budget of {per_day:.2f} a day is below what most auctions "
                                "need to serve consistently")

        # ── the ad ───────────────────────────────────────────────────────────
        if not (name or "").strip():
            errors.append("The campaign has no name")
        grouped = bool(ad_groups) and not needs_pictures
        if grouped:
            # Several ad groups: each is checked as Google will build it, own copy or shared.
            _, problem = self._ad_group_specs(ad_groups, keywords, headlines, descriptions,
                                              final_url or "https://placeholder.invalid",
                                              name or "campaign")
            if problem:
                errors.append(problem[0].upper() + problem[1:])
        else:
            uniq_h = {" ".join(str(h).split()).lower() for h in (headlines or []) if str(h).strip()}
            uniq_d = {" ".join(str(d).split()).lower() for d in (descriptions or []) if str(d).strip()}
            want_h, want_d = (1, 1) if is_display else (3, 2)
            if len(uniq_h) < want_h:
                errors.append(f"Google needs {want_h} distinct headline(s) here - "
                              f"there are {len(uniq_h)}")
            if len(uniq_d) < want_d:
                errors.append(f"Google needs {want_d} description(s) here - "
                              f"there are {len(uniq_d)}")
        every_h = list(headlines or []) + [h for g in (ad_groups or []) if isinstance(g, dict)
                                           for h in (g.get("headlines") or [])]
        every_d = list(descriptions or []) + [d for g in (ad_groups or []) if isinstance(g, dict)
                                              for d in (g.get("descriptions") or [])]
        long_h = [h for h in every_h if len(str(h)) > 30]
        long_d = [d for d in every_d if len(str(d)) > 90]
        if long_h:
            errors.append(f"{len(long_h)} headline(s) exceed 30 characters; shorten them before approval")
        if long_d:
            errors.append(f"{len(long_d)} description(s) exceed 90 characters; shorten them before approval")
        if needs_pictures:
            # What these ask for that Search does not, checked while the founder is still
            # deciding rather than at the moment they press approve.
            label = "Performance Max" if is_pmax else "A display ad"
            if not (long_headline or "").strip() or len(long_headline) > 90:
                errors.append(f"{label} needs a long headline - up to 90 characters")
            if not (business_name or "").strip():
                errors.append(f"{label} needs the business name")
            have = await self._account_images(company_id, cid)
            if site_images:
                import asyncio
                from app.services.analytics.site_reader import image_for_slot
                for slot, pic in site_images.items():
                    if slot not in ("landscape", "square", "logo"):
                        errors.append(f"Unknown image shape: {slot}")
                        continue
                    image_url = pic.get("url") if isinstance(pic, dict) else str(pic)
                    if not await asyncio.to_thread(image_for_slot, image_url, slot):
                        errors.append(f"The selected {slot} website image cannot be downloaded or cropped to fit")
            missing = [k for k in ("landscape", "square", "logo")
                       if not (have.get(k) or (k == "logo" and have.get("logo_wide")))]
            from_site = [k for k in missing if (site_images or {}).get(k)]
            unfilled = [k for k in missing if k not in from_site]
            if unfilled:
                errors.append(
                    f"{label} runs on pictures, and neither the account library nor the "
                    f"approved website pictures have a " + ", ".join(unfilled) + " image. "
                    "Pick them with read_website or upload them in Google Ads - a company's "
                    "own look is not something to invent.")
            elif from_site:
                warnings.append("The " + ", ".join(from_site) + " picture(s) come from the "
                                "website and upload to the account library on approval - "
                                "look at them on the card, they will represent the business")
        elif not grouped and not [k for k in (keywords or []) if str(k).strip()]:
            errors.append("No keywords - nothing would trigger these ads")

        # ── sitelinks, callouts and a lead form ──────────────────────────────
        links, problem = self._sitelink_specs(sitelinks)
        if problem:
            errors.append(problem[0].upper() + problem[1:])
        if is_display and (sitelinks or callouts or lead_form):
            errors.append("Remove sitelinks, callouts and lead forms from this Display draft; they are not supported here")
        if needs_pictures and ad_groups:
            errors.append("Search ad groups cannot be attached to Display or Performance Max")
        for link in links:
            blocker, _ = self._landing_check(link["final_url"])
            if blocker:
                errors.append(f"Sitelink '{link['text']}' points at a page that {blocker}")
        if len(links) == 1:
            warnings.append("Google rarely shows a single sitelink - two or more are needed "
                            "before they appear")
        _, problem = self._callout_specs(callouts)
        if problem:
            errors.append(problem[0].upper() + problem[1:])
        if lead_form:
            if kind != "search":
                errors.append("Lead forms are built for Search campaigns here")
            else:
                accepted = await self.lead_form_terms_accepted(company_id, cid)
                if accepted is not True:
                    errors.append("This Google Ads account has not accepted Google's lead form "
                                  "terms. The account owner accepts them once in Google Ads "
                                  "(the first time a lead form is added there), then this "
                                  "can go through.")
                body_lf, problem = self._lead_form_asset(
                    company_id, lead_form, final_url or "https://placeholder.invalid",
                    business_name, name or "campaign")
                if problem:
                    errors.append(problem[0].upper() + problem[1:])
                else:
                    blocker, _ = self._landing_check(body_lf["leadFormAsset"]["privacyPolicyUrl"])
                    if blocker:
                        errors.append(f"The lead form's privacy policy page {blocker}")
                    if not body_lf["leadFormAsset"].get("deliveryMethods"):
                        warnings.append("Leads from this form stay in Google Ads - OrgOS has no "
                                        "public https address to receive them, so download them "
                                        "there until one is set")

        # ── where it runs ────────────────────────────────────────────────────
        for group in (ad_groups or []):
            if isinstance(group, dict) and group.get("final_url"):
                blocker, _ = self._landing_check(group["final_url"])
                if blocker:
                    errors.append(f"Ad group '{group.get('name')}' landing page {blocker}")
        places = [p for p in (locations or []) if str(p).strip()]
        if not places and (targeting or "").strip():
            places = [p.strip() for p in re.split(r"[,;/]| and ", targeting) if p.strip()]
        if not places:
            # Not an error: a worldwide campaign is legal and occasionally intended. It is
            # almost never what somebody meant, and it is invisible until the money is gone.
            warnings.append("No location targeting - this campaign would run WORLDWIDE")
        else:
            geo = await self.resolve_locations(company_id, places)
            if geo.get("ambiguous"):
                for a in geo["ambiguous"]:
                    opts = ", ".join(f"{o['name']} ({o['type']}, {o['country']})"
                                     for o in a["options"][:4])
                    errors.append(f"'{a['name']}' matches more than one place - {opts}")
            for u in (geo.get("unknown") or []):
                errors.append(f"Google has no location called '{u}'")

        # ── the page the click lands on ──────────────────────────────────────
        url = (final_url or "").strip()
        if url.startswith("http://"):
            warnings.append("The landing page is http, not https")
        blocker, note = self._landing_check(url)
        if blocker:
            errors.append(f"The landing page {blocker} - paying for clicks to a page like "
                          "that is the most expensive mistake available here")
        if note:
            warnings.append(f"The landing page {note}")

        # ── Google's own verdict on the whole thing ──────────────────────────
        # Everything above is our reading of the rules. For Search the complete campaign -
        # every ad group, sitelink and callout - goes to Google with validate_only, so what
        # the founder approves is what Google has already accepted. Nothing is written.
        if not errors and kind == "search":
            verdict = await self.create_search_campaign(
                company_id, name=name, daily_budget=daily_budget, final_url=url,
                locations=locations, targeting=targeting, language=language,
                bidding_strategy=bidding_strategy, target_cpa=target_cpa,
                headlines=headlines, descriptions=descriptions, keywords=keywords,
                ad_groups=ad_groups, sitelinks=sitelinks, callouts=callouts,
                lead_form=lead_form, business_name=business_name, site_images=site_images, validate_only=True)
            if not verdict.get("success"):
                errors.append(f"Google refused this campaign as drafted: {verdict.get('error')}")

        ready = not errors
        return {"ready": ready, "errors": errors, "warnings": warnings,
                "account": {"currency": account.get("currencyCode"),
                            "timezone": account.get("timeZone")},
                "conversion_actions": conv.get("primary") if conv.get("success") else None,
                "instruction": (
                    ("Nothing blocks this campaign." if not warnings else
                     "Nothing BLOCKS this campaign, but say the warnings out loud before the "
                     "founder approves - each one changes what they are agreeing to.")
                    if ready else
                    "Do NOT queue this for approval. List the errors as the things to fix "
                    "first - an approval card for a campaign that cannot be created wastes "
                    "the founder's decision.")}

    async def _account_images(self, company_id: str, cid: str) -> dict:
        """The image assets already in the account, sorted into the shapes PMax needs.

        Linked rather than uploaded, because the pictures a business advertises with are
        THEIRS - a logo especially. Generating one would be inventing an identity, which is
        the same refusal the ad-copy path makes for the same reason.
        """
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:search",
            {"query": "SELECT asset.id, asset.name, "
                      "asset.image_asset.full_size.width_pixels, "
                      "asset.image_asset.full_size.height_pixels "
                      "FROM asset WHERE asset.type = 'IMAGE'"},
            login_customer_id=cid)
        if st != 200:
            return {"landscape": [], "square": [], "logo": [], "error": self._error_of(body)}
        imgs = []
        for r in (body.get("results") or []):
            a = r.get("asset") or {}
            f = (a.get("imageAsset") or {}).get("fullSize") or {}
            w, h = int(f.get("widthPixels") or 0), int(f.get("heightPixels") or 0)
            if not (w and h):
                continue
            imgs.append({"rn": f"customers/{cid}/assets/{a.get('id')}",
                         "name": a.get("name") or "", "w": w, "h": h, "ratio": round(w / h, 2)})
        square = [i for i in imgs if 0.95 <= i["ratio"] <= 1.05]
        return {
            "landscape": [i for i in imgs if 1.85 <= i["ratio"] <= 2.0],
            "square": square,
            # Display wants a 4:1 logo in `logoImages` and a 1:1 one in `squareLogoImages`,
            # and rejects the request outright if a square image is put in the wide slot -
            # measured against the live API. Kept as its own shape so the caller can fill
            # whichever slot the account can actually supply.
            "logo_wide": [i for i in imgs if 3.5 <= i["ratio"] <= 4.5],
            # A logo is square too, so the name is the only thing that tells them apart.
            # Falls back to any square image rather than refusing outright - a wrong-looking
            # logo is the founder's to fix; a campaign that cannot be created is not.
            "logo": [i for i in square if "logo" in i["name"].lower()] or square,
            "all": imgs,
        }

    async def create_display_campaign(
        self, company_id: str, *, name: str, daily_budget, final_url: str,
        headlines: list[str] | None = None, long_headline: str = "",
        descriptions: list[str] | None = None, business_name: str = "",
        locations: list[str] | None = None, targeting: str = "", language: str = "en",
        bidding_strategy: str = "maximize_clicks", target_cpa=None,
        site_images: dict | None = None,
        status: str = "PAUSED",
    ) -> dict:
        """Create a Display campaign with a responsive display ad.

        Display sits between the two campaign types already here. Like Performance Max it
        runs on pictures, and like Search it has an ad group with an ad in it that can be
        listed, paused and replaced by the tools that already exist - which is the practical
        reason to build it as a real Search-shaped campaign rather than another PMax.

        Two things about it are worth stating plainly to anyone approving one:

          - IT IS NOT SEARCH. Nobody typed anything. The ad appears beside content because
            the person matched an audience, so the intent that makes Search convert is
            simply absent, and a CPA judged against Search numbers will look like failure
            when it is normal. Display earns its place on reach and remarketing.
          - THE PICTURES ARE THE AD. They are linked from the account's own library, never
            generated, for the same reason PMax refuses to: a company's images are theirs.

        The logo slots are not interchangeable. `logoImages` takes 4:1 and
        `squareLogoImages` takes 1:1, and Google rejects the request rather than adapting -
        so whichever the account actually has is what gets used.
        """
        url = (final_url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"success": False, "error": "final_url must be an http(s) landing page"}
        camp_name = self._clip((name or "").strip(), 120)
        if not camp_name:
            return {"success": False, "error": "the campaign needs a name"}

        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        # ── bidding, and whether the account can support it ──────────────────
        bid_key, bid_field, bid_spec = _bidding_config(bidding_strategy, target_cpa)
        if bid_spec["needs_conversions"]:
            health = await self.conversion_tracking_health(company_id, days=30)
            if health.get("verdict") in ("nothing_enabled", "configured_but_silent"):
                return {"success": False, "needs_conversion_tracking": True,
                        "error": f"{bid_spec['label']} steers by conversions, and this "
                                 "account has recorded none in 30 days - the campaign would "
                                 "optimise toward a permanent zero. Use maximize_clicks or "
                                 "manual_cpc until the tracking is confirmed working."}

        # ── the copy, refused rather than invented ───────────────────────────
        heads, seen = [], set()
        for h in (headlines or []):
            h = self._clip(str(h), 30)
            if h and h.lower() not in seen:
                seen.add(h.lower())
                heads.append(h)
        descs, seen_d = [], set()
        for d in (descriptions or []):
            d = self._clip(str(d), 90)
            if d and d.lower() not in seen_d:
                seen_d.add(d.lower())
                descs.append(d)
        long_h = self._clip(long_headline or "", 90)
        biz = self._clip(business_name or "", 25)
        missing = []
        if not heads:
            missing.append("at least one headline (30 characters)")
        if not descs:
            missing.append("at least one description (90 characters)")
        if not long_h:
            missing.append("a long headline (up to 90 characters)")
        if not biz:
            missing.append("the business name")
        if missing:
            return {"success": False,
                    "error": "A responsive display ad needs " + "; ".join(missing) +
                             ". Nothing was created - write them for this business and "
                             "try again."}

        # ── the pictures ─────────────────────────────────────────────────────
        # The account's own library first; website pictures the founder approved on the card
        # fill any slot it lacks. Never generated - a company's images are theirs.
        imgs = await self._account_images(company_id, cid)
        lacking = [k for k in ("landscape", "square", "logo")
                   if not (imgs.get(k) or (k == "logo" and imgs.get("logo_wide")))
                   and not (site_images or {}).get(k)]
        if lacking:
            have = ", ".join(sorted({f"{i['w']}x{i['h']}" for i in imgs["all"]})) or "none"
            return {"success": False, "needs_images": True,
                    "error": "A display ad needs a landscape image (1.91:1), a square image "
                             f"and a logo. Missing: {', '.join(lacking)}. The account library "
                             f"has: {have}, and no approved website picture fills the gap. "
                             "Upload them in Google Ads or pick them from the website - a "
                             "company's own images are not something to generate."}

        # ── the places ───────────────────────────────────────────────────────
        want_places = [p for p in (locations or []) if str(p).strip()]
        if not want_places and (targeting or "").strip():
            want_places = [p.strip() for p in re.split(r"[,;/]| and ", targeting) if p.strip()]
        geo_ids: list[str] = []
        if want_places:
            places = await self.resolve_locations(company_id, want_places)
            if places.get("ambiguous"):
                return {"success": False, "ambiguous_locations": places["ambiguous"],
                        "error": "some locations match more than one real place - ask which "
                                 "before creating anything"}
            if places.get("unknown"):
                return {"success": False, "unknown_locations": places["unknown"],
                        "error": f"Google has no location called {', '.join(places['unknown'])}"}
            geo_ids = [r["id"] for r in (places.get("resolved") or [])]
        lang_id = await self.resolve_language(company_id, language)

        st_status = (status or "PAUSED").upper()
        if st_status not in ("PAUSED", "ENABLED"):
            st_status = "PAUSED"
        if (site_images or {}).get("logo") or not (imgs.get("logo") or imgs.get("logo_wide")):
            imgs, problem = await self._site_images(company_id, cid, site_images, imgs,
                                                    ("logo",), camp_name)
            if problem:
                return {"success": False, "error": problem}
        imgs, problem = await self._site_images(company_id, cid, site_images, imgs,
                                                ("landscape", "square"), camp_name)
        if problem:
            return {"success": False, "error": problem}
        logos = imgs["logo_wide"] or imgs["logo"]
        micros = self._budget_micros(daily_budget)
        b_rn = f"customers/{cid}/campaignBudgets/-1"
        c_rn = f"customers/{cid}/campaigns/-2"
        ag_rn = f"customers/{cid}/adGroups/-3"

        wide = bool(imgs["logo_wide"])
        rda = {
            "marketingImages": [{"asset": i["rn"]} for i in imgs["landscape"][:1]],
            "squareMarketingImages": [{"asset": i["rn"]} for i in imgs["square"][:1]],
            ("logoImages" if wide else "squareLogoImages"):
                [{"asset": i["rn"]} for i in logos[:1]],
            "headlines": [{"text": h} for h in heads[:5]],
            "longHeadline": {"text": long_h},
            "descriptions": [{"text": d} for d in descs[:5]],
            "businessName": biz,
        }

        ops: list[dict] = [
            {"campaignBudgetOperation": {"create": {
                "resourceName": b_rn, "name": self._clip(f"{camp_name} budget", 120),
                "amountMicros": micros, "deliveryMethod": "STANDARD",
                "explicitlyShared": False}}},
            {"campaignOperation": {"create": {
                "resourceName": c_rn, "name": camp_name, "status": st_status,
                "advertisingChannelType": "DISPLAY", "campaignBudget": b_rn,
                **bid_field,
                "containsEuPoliticalAdvertising":
                    "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"}}},
            {"adGroupOperation": {"create": {
                "resourceName": ag_rn, "name": self._clip(f"{camp_name} group", 120),
                "campaign": c_rn, "status": "ENABLED", "type": "DISPLAY_STANDARD"}}},
            {"adGroupAdOperation": {"create": {
                "adGroup": ag_rn, "status": "ENABLED",
                "ad": {"finalUrls": [url], "responsiveDisplayAd": rda}}}},
        ]
        # Targeting rides in the same atomic mutate, so a campaign is never created
        # without it - the bug that once shipped worldwide campaigns.
        for gid in geo_ids:
            ops.append({"campaignCriterionOperation": {"create": {
                "campaign": c_rn,
                "location": {"geoTargetConstant": f"geoTargetConstants/{gid}"}}}})
        if lang_id:
            ops.append({"campaignCriterionOperation": {"create": {
                "campaign": c_rn,
                "language": {"languageConstant": f"languageConstants/{lang_id}"}}}})

        refused = await self._dry_run(company_id, cid, ops, heads + [long_h], descs)
        if refused:
            log.info(f"google_ads create_display_campaign refused before creating: "
                     f"{str(refused.get('error'))[:120]}")
            return {**refused, "customer_id": cid}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:mutate",
            {"mutateOperations": ops}, login_customer_id=cid)
        if st != 200:
            err = self._error_of(body)
            log.warning(f"google_ads create_display_campaign failed ({st}): {err}")
            return {"success": False, "error": err, "customer_id": cid, "http_status": st}

        names = []
        for r in (body.get("mutateOperationResponses") or []):
            for key in ("campaignResult", "adGroupResult", "adGroupAdResult",
                        "campaignBudgetResult"):
                rn = (r.get(key) or {}).get("resourceName")
                if rn:
                    names.append(rn)
        camp_id = next((n.split("/")[-1] for n in names
                        if "/campaigns/" in n and "/campaignBudgets/" not in n), None)
        check = await self._verify_campaign(
            company_id, cid, camp_id,
            expect={"status": st_status, "daily_budget": round(micros / 1_000_000, 2)}) \
            if camp_id else {"verified": False,
                             "problem": "Google returned no campaign id - do not report "
                                        "this as created until it can be read back"}

        log.info(f"google_ads created Display '{camp_name}' customer={cid} "
                 f"status={st_status}")
        return {
            "success": True, "platform": "google_ads", "campaign_type": "display",
            "verified": check, "customer_id": cid, "campaign_name": camp_name,
            "campaign_id": camp_id, "status": st_status, "daily_budget_micros": micros,
            "bidding_strategy": bid_key, "final_url": url,
            "locations": want_places or None, "targeted_everywhere": not geo_ids,
            "images_used": [imgs["landscape"][0]["name"], imgs["square"][0]["name"],
                            logos[0]["name"]],
            "logo_slot": "logoImages (4:1)" if wide else "squareLogoImages (1:1)",
            "resource_names": names,
            "instruction": (
                "Say it was created and that it is "
                + ("PAUSED - nothing spends until it is enabled." if st_status == "PAUSED"
                   else "LIVE and spending from now.")
                + " Name the images it will run: on Display the picture IS the ad. And say "
                  "once that Display is not Search - nobody searched for anything, so its "
                  "CPA will read worse than a Search campaign's and that is normal rather "
                  "than a fault to fix."),
        }

    async def create_pmax_campaign(
        self, company_id: str, *, name: str, daily_budget, final_url: str,
        headlines: list[str] | None = None, long_headline: str = "",
        descriptions: list[str] | None = None, business_name: str = "",
        locations: list[str] | None = None, targeting: str = "", language: str = "en",
        bidding_strategy: str = "maximize_conversions", target_cpa=None,
        site_images: dict | None = None,
        sitelinks: list[dict] | None = None,
        callouts: list[str] | None = None,
        status: str = "PAUSED",
    ) -> dict:
        """Create a Performance Max campaign, assets and all.

        PMax is a different animal from Search and the differences are not cosmetic:

          - IT ONLY DOES SMART BIDDING. There is no manual CPC, so a PMax campaign on an
            account that counts no conversions steers by a permanent zero. That is refused
            here rather than created, because the failure is invisible - it runs beautifully
            and optimises toward nothing.
          - IT NEEDS PICTURES. Marketing image, square image, logo. Those belong to the
            business, so they are LINKED from the account's own library and never generated
            - inventing a company's logo is inventing its identity.
          - ITS ASSETS MUST EXIST BEFORE THE CAMPAIGN DOES. Google's validator cannot see
            assets created in the same request, so text assets are written first and the
            campaign references them. They cost nothing and spend nothing; they are rows in
            the asset library, reusable by anything.
          - BRAND ASSETS GO IN ONE OF TWO PLACES, and putting them in both fails. With
            Brand Guidelines on, business name and logo attach to the CAMPAIGN and must not
            be repeated on the asset group. With it off, the opposite. Measured against the
            live API both ways.
        """
        url = (final_url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"success": False, "error": "final_url must be an http(s) landing page"}
        camp_name = self._clip((name or "").strip(), 120)
        if not camp_name:
            return {"success": False, "error": "the campaign needs a name"}

        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        # ── smart bidding is not optional here ───────────────────────────────
        bid_key, bid_field, bid_spec = self._pmax_bidding(bidding_strategy, target_cpa)
        conv = await self.list_conversion_actions(company_id)
        if conv.get("success") and not conv.get("enabled"):
            return {"success": False, "needs_conversion_tracking": True,
                    "error": "Performance Max only runs on smart bidding, and this account "
                             "counts no conversions - the campaign would optimise toward a "
                             "number that is always zero. Set up conversion tracking in "
                             "Google Ads first, or use a Search campaign with maximize_clicks."}

        # ── the copy, refused rather than invented ───────────────────────────
        heads, seen = [], set()
        for h in (headlines or []):
            h = self._clip(str(h), 30)
            if h and h.lower() not in seen:
                seen.add(h.lower())
                heads.append(h)
        descs, seen_d = [], set()
        for d in (descriptions or []):
            d = self._clip(str(d), 90)
            if d and d.lower() not in seen_d:
                seen_d.add(d.lower())
                descs.append(d)
        long_h = self._clip(long_headline or "", 90)
        biz = self._clip(business_name or "", 25)
        missing = []
        if len(heads) < 3:
            missing.append(f"3 distinct headlines (got {len(heads)})")
        if len(descs) < 2:
            missing.append(f"2 descriptions (got {len(descs)})")
        if not long_h:
            missing.append("a long headline (up to 90 characters)")
        if not biz:
            missing.append("the business name")
        if missing:
            return {"success": False,
                    "error": "Performance Max needs " + "; ".join(missing) +
                             ". Nothing was created - write them for this business and try again."}

        # ── the pictures, linked from what they already have ─────────────────
        imgs = await self._account_images(company_id, cid)
        lacking = [k for k in ("landscape", "square", "logo")
                   if not imgs.get(k) and not (site_images or {}).get(k)]
        if lacking:
            have = ", ".join(sorted({f"{i['w']}x{i['h']}" for i in imgs["all"]})) or "none"
            return {"success": False, "needs_images": True,
                    "error": "Performance Max needs a landscape image (1.91:1), a square "
                             f"image and a logo. Missing: {', '.join(lacking)}. The account "
                             f"library has: {have}, and no approved website picture fills the "
                             "gap. Upload them in Google Ads or pick them from the website - "
                             "a company's own images are not something to generate."}
        links, problem = self._sitelink_specs(sitelinks)
        if problem:
            return {"success": False, "error": f"{problem}. Nothing was created."}
        notes, problem = self._callout_specs(callouts)
        if problem:
            return {"success": False, "error": f"{problem}. Nothing was created."}

        # ── the places ───────────────────────────────────────────────────────
        want_places = [p for p in (locations or []) if str(p).strip()]
        if not want_places and (targeting or "").strip():
            want_places = [p.strip() for p in re.split(r"[,;/]| and ", targeting) if p.strip()]
        geo_ids: list[str] = []
        if want_places:
            places = await self.resolve_locations(company_id, want_places)
            if places.get("ambiguous"):
                return {"success": False, "ambiguous_locations": places["ambiguous"],
                        "error": "some locations match more than one real place - ask which "
                                 "before creating anything"}
            if places.get("unknown"):
                return {"success": False, "unknown_locations": places["unknown"],
                        "error": f"Google has no location called {', '.join(places['unknown'])}"}
            geo_ids = [r["id"] for r in (places.get("resolved") or [])]
        lang_id = await self.resolve_language(company_id, language)

        # ── step 1: the assets have to exist first ───────────────────────────
        imgs, problem = await self._site_images(company_id, cid, site_images, imgs,
                                                ("landscape", "square", "logo"), camp_name)
        if problem:
            return {"success": False, "error": problem}
        texts = heads + [long_h] + descs + [biz]
        extra_ops = [{"create": {"finalUrls": [x["final_url"]], "sitelinkAsset": {
                         "linkText": x["text"],
                         **({"description1": x["description1"], "description2": x["description2"]}
                            if x["description1"] else {})}}} for x in links]
        extra_ops += [{"create": {"calloutAsset": {"calloutText": c}}} for c in notes]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/assets:mutate",
            {"operations": [{"create": {"textAsset": {"text": t}}} for t in texts] + extra_ops},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}
        rns = [r.get("resourceName") for r in (body.get("results") or [])]
        if len(rns) != len(texts) + len(extra_ops):
            return {"success": False, "error": "the ad text could not be stored"}
        head_rn = rns[:len(heads)]
        long_rn = rns[len(heads)]
        desc_rn = rns[len(heads) + 1:len(heads) + 1 + len(descs)]
        biz_rn = rns[len(texts) - 1]
        link_rn = rns[len(texts):len(texts) + len(links)]
        note_rn = rns[len(texts) + len(links):]

        # ── step 2: the campaign, referencing them ───────────────────────────
        st_status = (status or "PAUSED").upper()
        if st_status not in ("PAUSED", "ENABLED"):
            st_status = "PAUSED"
        micros = self._budget_micros(daily_budget)
        b_rn = f"customers/{cid}/campaignBudgets/-1"
        c_rn = f"customers/{cid}/campaigns/-2"
        ag_rn = f"customers/{cid}/assetGroups/-3"

        ops: list[dict] = [
            {"campaignBudgetOperation": {"create": {
                "resourceName": b_rn, "name": self._clip(f"{camp_name} budget", 120),
                "amountMicros": micros, "deliveryMethod": "STANDARD",
                "explicitlyShared": False}}},
            {"campaignOperation": {"create": {
                "resourceName": c_rn, "name": camp_name, "status": st_status,
                "advertisingChannelType": "PERFORMANCE_MAX", "campaignBudget": b_rn,
                **bid_field,
                "brandGuidelinesEnabled": True,
                "containsEuPoliticalAdvertising":
                    "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"}}},
            {"assetGroupOperation": {"create": {
                "resourceName": ag_rn, "name": self._clip(f"{camp_name} assets", 120),
                "campaign": c_rn, "finalUrls": [url], "status": "ENABLED"}}},
            # Brand assets on the CAMPAIGN, and deliberately not repeated below: linking
            # the logo in both places fails with BRAND_ASSETS_NOT_LINKED_AT_CAMPAIGN_LEVEL,
            # which is a confusing way for Google to say "you did it twice".
            {"campaignAssetOperation": {"create": {
                "campaign": c_rn, "asset": biz_rn, "fieldType": "BUSINESS_NAME"}}},
            {"campaignAssetOperation": {"create": {
                "campaign": c_rn, "asset": imgs["logo"][0]["rn"], "fieldType": "LOGO"}}},
        ]
        for rn in head_rn:
            ops.append({"assetGroupAssetOperation": {"create": {
                "assetGroup": ag_rn, "asset": rn, "fieldType": "HEADLINE"}}})
        ops.append({"assetGroupAssetOperation": {"create": {
            "assetGroup": ag_rn, "asset": long_rn, "fieldType": "LONG_HEADLINE"}}})
        for rn in desc_rn:
            ops.append({"assetGroupAssetOperation": {"create": {
                "assetGroup": ag_rn, "asset": rn, "fieldType": "DESCRIPTION"}}})
        ops.append({"assetGroupAssetOperation": {"create": {
            "assetGroup": ag_rn, "asset": imgs["landscape"][0]["rn"],
            "fieldType": "MARKETING_IMAGE"}}})
        ops.append({"assetGroupAssetOperation": {"create": {
            "assetGroup": ag_rn, "asset": imgs["square"][0]["rn"],
            "fieldType": "SQUARE_MARKETING_IMAGE"}}})
        for rn in link_rn:
            ops.append({"campaignAssetOperation": {"create": {
                "campaign": c_rn, "asset": rn, "fieldType": "SITELINK"}}})
        for rn in note_rn:
            ops.append({"campaignAssetOperation": {"create": {
                "campaign": c_rn, "asset": rn, "fieldType": "CALLOUT"}}})
        for gid in geo_ids:
            ops.append({"campaignCriterionOperation": {"create": {
                "campaign": c_rn,
                "location": {"geoTargetConstant": f"geoTargetConstants/{gid}"}}}})
        if lang_id:
            ops.append({"campaignCriterionOperation": {"create": {
                "campaign": c_rn,
                "language": {"languageConstant": f"languageConstants/{lang_id}"}}}})

        refused = await self._dry_run(company_id, cid, ops, heads + [long_h], descs)
        if refused:
            log.info(f"google_ads create_pmax_campaign refused before creating: "
                     f"{str(refused.get('error'))[:120]}")
            return {**refused, "customer_id": cid}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:mutate",
            {"mutateOperations": ops}, login_customer_id=cid)
        if st != 200:
            err = self._error_of(body)
            log.warning(f"google_ads create_pmax_campaign failed ({st}): {err}")
            return {"success": False, "error": err, "customer_id": cid, "http_status": st}

        names = []
        for r in (body.get("mutateOperationResponses") or []):
            for key in ("campaignResult", "assetGroupResult", "campaignBudgetResult"):
                rn = (r.get(key) or {}).get("resourceName")
                if rn:
                    names.append(rn)
        camp_id = next((n.split("/")[-1] for n in names if "/campaigns/" in n), None)
        log.info(f"google_ads created PMax '{camp_name}' customer={cid} status={st_status}")
        check = await self._verify_campaign(
            company_id, cid, camp_id,
            expect={"status": st_status, "daily_budget": round(micros / 1_000_000, 2)})             if camp_id else {"verified": False,
                             "problem": "Google returned no campaign id - do not report "
                                        "this as created until it can be read back"}
        return {
            "verified": check,
            "success": True, "platform": "google_ads", "campaign_type": "performance_max",
            "customer_id": cid, "campaign_name": camp_name, "campaign_id": camp_id,
            "status": st_status, "daily_budget_micros": micros,
            "bidding_strategy": bid_key, "final_url": url,
            "locations": want_places or None, "targeted_everywhere": not geo_ids,
            "images_used": [imgs["landscape"][0]["name"], imgs["square"][0]["name"],
                            imgs["logo"][0]["name"]],
            "resource_names": names,
            "instruction": (
                "Say it was created and that it is "
                + ("PAUSED - nothing spends until it is enabled." if st_status == "PAUSED"
                   else "LIVE and spending from now.")
                + " Name the images it used: Performance Max shows them across Search, "
                  "YouTube, Gmail and Display, so the founder should know which pictures "
                  "of theirs are about to represent the business."),
        }

    @staticmethod
    def _pmax_bidding(strategy: str, target_cpa=None) -> tuple[str, dict, dict]:
        """PMax bidding - smart only, so a manual request is corrected rather than obeyed."""
        key = (strategy or "").strip().lower().replace("-", "_").replace(" ", "_")
        if key not in ("maximize_conversions", "target_cpa", "maximize_conversion_value"):
            key = "maximize_conversions"
        return _bidding_config(key, target_cpa)

    async def enable_campaign(self, company_id: str, campaign_name: str) -> dict:
        """Turn a paused campaign ON. THIS STARTS SPENDING THE FOUNDER'S MONEY.

        The other half of `pause_campaign`, and the step the whole flow used to stop one
        short of: campaigns are created PAUSED on purpose, and with nothing able to enable
        them the founder had to finish the job by hand in the Google Ads UI. Approving a
        campaign and then being sent elsewhere to switch it on is not an approval, it is a
        reminder.

        The daily budget comes back with it, so whoever reports this can say what was
        actually committed rather than "done" - the founder is agreeing to a rate of spend,
        not to a status change.
        """
        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}

        safe = (campaign_name or "").replace("'", "")
        if not safe.strip():
            return {"success": False, "error": "which campaign? name it - I will not "
                                               "enable every paused campaign in the account"}
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:searchStream",
            {"query": "SELECT campaign.id, campaign.name, campaign_budget.amount_micros "
                      f"FROM campaign WHERE campaign.name LIKE '%{safe}%' "
                      "AND campaign.status = 'PAUSED'"},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        rows = []
        for chunk in (body.get("_list") or [body]):
            rows.extend(chunk.get("results") or [])
        found = [(str((r.get("campaign") or {}).get("id")),
                  (r.get("campaign") or {}).get("name"),
                  _num((r.get("campaignBudget") or {}).get("amountMicros")))
                 for r in rows if (r.get("campaign") or {}).get("id")]
        if not found:
            return {"success": False,
                    "error": f"no paused campaign matching '{campaign_name}'"}
        # AMBIGUITY IS NOT RESOLVED BY PICKING ONE. Two paused campaigns matching the same
        # words is a question, not a list to act on - enabling the wrong one spends real
        # money on the wrong thing, and nothing about a name match says which was meant.
        if len(found) > 1:
            return {"success": False, "ambiguous": True,
                    "matches": [{"name": n, "daily_budget": round(m / 1_000_000, 2) if m else None}
                                for _, n, m in found],
                    "error": f"{len(found)} paused campaigns match '{campaign_name}' - "
                             "ask which one before enabling either"}

        camp_id, name, micros = found[0]
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/campaigns:mutate",
            {"operations": [{"update": {"resourceName": f"customers/{cid}/campaigns/{camp_id}",
                                        "status": "ENABLED"},
                             "updateMask": "status"}]},
            login_customer_id=cid)
        if st != 200:
            return {"success": False, "error": self._error_of(body)}

        daily = round(micros / 1_000_000, 2) if micros else None
        log.info(f"google_ads enabled campaign '{name}' ({camp_id}) daily={daily}")
        check = await self._verify_campaign(company_id, cid, camp_id,
                                            expect={"status": "ENABLED"})
        return {"success": True, "campaign": name, "campaign_id": camp_id,
                "daily_budget": daily, "customer_id": cid, "verified": check,
                "instruction": (
                    "This campaign is now LIVE and will start spending. Say so plainly and "
                    "state the daily budget - the founder agreed to a rate of spend, not to "
                    "a status change, and that number is the part worth repeating back.")}

    # ── create (Search + RSA) ─────────────────────────────────────────────────

    @staticmethod
    def _clip(text: str, limit: int) -> str:
        t = " ".join((text or "").split())
        return t if len(t) <= limit else t[: max(limit - 1, 1)].rstrip() + "…"

    @staticmethod
    def _budget_micros(daily_budget) -> int:
        """A positive DAILY amount in the account's currency → micros.

        No guessing from the size of the number. This used to treat anything of 100 or more
        as a monthly total and divide by 30, so ₹2,000 a day on a rupee account became ₹66.
        The period is stated on the approval and converted by `daily_amount` before this.
        """
        from app.utils.money import parse_money
        amount, _ = parse_money(daily_budget)
        if amount is None or amount <= 0:
            raise ValueError("daily_budget must be a positive finite amount")
        return _billable(amount * 1_000_000)

    #: Google's own conversion: a monthly budget is spent over 30.4 days on average.
    DAYS_PER_MONTH = 30.4

    @classmethod
    def daily_amount(cls, amount: float, period: str | None) -> float:
        """What a stated budget costs per day - monthly figures spread the way Google does."""
        return amount / cls.DAYS_PER_MONTH if (period or "daily") == "monthly" else amount

    # ── the parts of a campaign beyond one ad ─────────────────────────────────

    @classmethod
    def _unique(cls, items, limit: int) -> list[str]:
        out: list[str] = []
        for x in (items or []):
            t = cls._clip(str(x), limit)
            if t and t.lower() not in {o.lower() for o in out}:
                out.append(t)
        return out

    @classmethod
    def _ad_group_specs(cls, ad_groups, keywords, headlines, descriptions,
                        final_url: str, camp_name: str) -> tuple[list[dict], str | None]:
        """Each ad group as {name, keywords, headlines, descriptions, final_url}, or an error.

        A group without its own copy uses the campaign's, so one set of ads can serve several
        keyword themes - but a group without keywords is refused: it would never show.
        """
        raw_groups = ad_groups or []
        if not isinstance(raw_groups, list) or any(not isinstance(g, dict) for g in raw_groups):
            return [], "ad_groups must be a list of groups"
        if len(raw_groups) > 20:
            return [], "a draft can contain at most 20 ad groups"
        for source in [{"headlines": headlines, "descriptions": descriptions}] + raw_groups:
            for field, max_count, max_length in (("headlines", 15, 30), ("descriptions", 4, 90)):
                values = source.get(field) or []
                if not isinstance(values, list) or len(values) > max_count:
                    return [], f"{field} must be a list of at most {max_count} lines"
                if any(not isinstance(s, str) or len(s) > max_length for s in values):
                    return [], f"each {field} line must be at most {max_length} characters; nothing will be truncated"
        shared_h = cls._unique(headlines, 30)
        shared_d = cls._unique(descriptions, 90)
        raw = [g for g in (ad_groups or []) if isinstance(g, dict)]
        if not raw:
            raw = [{"name": f"{camp_name} - core", "keywords": keywords}]
        specs, names = [], set()
        for i, g in enumerate(raw[:20]):
            name = cls._clip(str(g.get("name") or f"{camp_name} - group {i + 1}"), 120)
            if name.lower() in names:
                return [], f"two ad groups are both called '{name}' - Google needs distinct names"
            names.add(name.lower())
            kws: list[dict] = []
            if not isinstance(g.get("keywords") or [], list) or len(g.get("keywords") or []) > 20:
                return [], f"ad group '{name}' needs a list of at most 20 keywords"
            for k in (g.get("keywords") or []):
                text = str((k.get("text") or "") if isinstance(k, dict) else k).strip()
                match = str((k.get("match_type") if isinstance(k, dict) else "") or "phrase").upper()
                if match not in ("BROAD", "PHRASE", "EXACT"):
                    return [], f"ad group '{name}' has an unsupported keyword match type"
                if len(text) > 80:
                    return [], f"keyword '{text}' exceeds 80 characters"
                if text and text.lower() not in {x["text"].lower() for x in kws}:
                    kws.append({"text": cls._clip(text, 80), "match_type": match})
            h = cls._unique(g.get("headlines"), 30) or shared_h
            d = cls._unique(g.get("descriptions"), 90) or shared_d
            if not kws:
                return [], f"ad group '{name}' has no keywords - it would never show"
            if len(h) < 3 or len(d) < 2:
                return [], (f"ad group '{name}' is short of copy - Google needs 3 distinct "
                            f"headlines (got {len(h)}) and 2 descriptions (got {len(d)})")
            url = str(g.get("final_url") or final_url).strip()
            if not url.startswith(("http://", "https://")):
                return [], f"ad group '{name}' has no http(s) landing page"
            specs.append({"name": name, "keywords": kws[:20], "headlines": h[:15],
                          "descriptions": d[:4], "final_url": url})
        return specs, None

    @classmethod
    def _sitelink_specs(cls, sitelinks) -> tuple[list[dict], str | None]:
        out = []
        if not isinstance(sitelinks or [], list) or len(sitelinks or []) > 8:
            return [], "provide at most 8 sitelinks"
        for s in (sitelinks or [])[:8]:
            if not isinstance(s, dict):
                return [], "every sitelink must include its text and URL"
            text = " ".join(str(s.get("text") or s.get("link_text") or "").split())
            url = str(s.get("final_url") or s.get("url") or "").strip()
            d1 = " ".join(str(s.get("description1") or "").split())
            d2 = " ".join(str(s.get("description2") or "").split())
            if not text or not url.startswith(("http://", "https://")):
                return [], "every sitelink needs link text and a real http(s) page"
            if len(text) > 25 or len(d1) > 35 or len(d2) > 35:
                return [], (f"sitelink '{text}' is too long - link text is 25 characters, "
                            "each description line 35")
            if bool(d1) != bool(d2):
                return [], f"sitelink '{text}' has one description line - Google needs both or neither"
            out.append({"text": text, "final_url": url, "description1": d1, "description2": d2})
        return out, None

    @classmethod
    def _callout_specs(cls, callouts) -> tuple[list[str], str | None]:
        out = []
        if not isinstance(callouts or [], list) or len(callouts or []) > 10:
            return [], "provide at most 10 callouts"
        for c in (callouts or [])[:10]:
            t = " ".join(str(c).split())
            if not t:
                continue
            if len(t) > 25:
                return [], f"callout '{t}' is {len(t)} characters - 25 is the limit"
            if t.lower() not in {o.lower() for o in out}:
                out.append(t)
        return out, None

    #: Questions a Google lead form can ask, as the founder's plan names them.
    LEAD_FORM_FIELDS = ("FULL_NAME", "FIRST_NAME", "LAST_NAME", "EMAIL", "PHONE_NUMBER",
                        "POSTAL_CODE", "CITY", "REGION", "COUNTRY", "WORK_EMAIL",
                        "COMPANY_NAME", "WORK_PHONE", "JOB_TITLE")
    LEAD_FORM_CTAS = ("LEARN_MORE", "GET_QUOTE", "APPLY_NOW", "SIGN_UP", "CONTACT_US",
                      "SUBSCRIBE", "DOWNLOAD", "BOOK_NOW", "GET_OFFER", "REGISTER",
                      "GET_INFO", "REQUEST_DEMO", "JOIN_NOW", "GET_STARTED")

    @staticmethod
    def lead_form_secret(company_id: str) -> str:
        """The key Google sends with each lead, derived so nothing extra has to be stored."""
        import hashlib
        import hmac
        from app.core.config import JWT_SECRET
        return hmac.new(JWT_SECRET.encode(), f"google-lead-form:{company_id}".encode(),
                        hashlib.sha256).hexdigest()[:40]

    def _lead_form_asset(self, company_id: str, lead_form: dict, final_url: str,
                         business_name: str, campaign_name: str) -> tuple[dict | None, str | None]:
        """The LeadFormAsset body, or the reason it cannot be built."""
        from urllib.parse import quote
        from app.core.config import PUBLIC_BACKEND_URL
        lf = lead_form or {}
        headline = " ".join(str(lf.get("headline") or "").split())
        desc = " ".join(str(lf.get("description") or "").split())
        biz = " ".join(str(lf.get("business_name") or business_name or "").split())
        privacy = str(lf.get("privacy_policy_url") or "").strip()
        fields = []
        unsupported = []
        for f in (lf.get("fields") or lf.get("questions") or []):
            key = str(f).strip().upper().replace(" ", "_")
            if key in self.LEAD_FORM_FIELDS and key not in fields:
                fields.append(key)
            elif key not in self.LEAD_FORM_FIELDS:
                unsupported.append(key)
        cta = str(lf.get("call_to_action") or "LEARN_MORE").strip().upper().replace(" ", "_")
        problems = []
        if unsupported:
            problems.append("supported questions instead of " + ", ".join(unsupported))
        if not headline or len(headline) > 30:
            problems.append("a headline of up to 30 characters")
        if not desc or len(desc) > 200:
            problems.append("a description of up to 200 characters")
        if not biz or len(biz) > 25:
            problems.append("a business name of up to 25 characters")
        for key, limit in (("call_to_action_text", 30), ("thank_you_headline", 30), ("thank_you_description", 200)):
            if len(str(lf.get(key) or "")) > limit:
                problems.append(f"{key.replace('_', ' ')} of up to {limit} characters")
        if not privacy.startswith(("http://", "https://")):
            problems.append("the business's own privacy policy URL")
        if not fields:
            problems.append("at least one question (for example name and email)")
        if cta not in self.LEAD_FORM_CTAS:
            problems.append(f"a call to action Google offers ({', '.join(self.LEAD_FORM_CTAS)})")
        if problems:
            return None, "the lead form needs " + "; ".join(problems)
        body = {
            "name": self._clip(f"{campaign_name} lead form", 120),
            "finalUrls": [final_url],
            "leadFormAsset": {
                "businessName": biz, "headline": headline, "description": desc,
                "privacyPolicyUrl": privacy, "callToActionType": cta,
                "callToActionDescription": self._clip(str(lf.get("call_to_action_text") or headline), 30),
                "fields": [{"inputType": f} for f in fields],
                "postSubmitHeadline": self._clip(str(lf.get("thank_you_headline") or "Thank you"), 30),
                "postSubmitDescription": self._clip(
                    str(lf.get("thank_you_description") or "We'll be in touch soon."), 200),
                "postSubmitCallToActionType": "VISIT_SITE",
                "desiredIntent": "HIGH_INTENT",
            },
        }
        if PUBLIC_BACKEND_URL.startswith("https://"):
            # Leads land in OrgOS the moment someone submits, tagged with this campaign.
            body["leadFormAsset"]["deliveryMethods"] = [{"webhook": {
                "advertiserWebhookUrl": (f"{PUBLIC_BACKEND_URL}/api/v1/ads/google/lead-form/"
                                         f"{company_id}?campaign={quote(campaign_name)}"),
                "googleSecret": self.lead_form_secret(company_id),
                "payloadSchemaVersion": 3}}]
        return body, None

    async def lead_form_terms_accepted(self, company_id: str, cid: str) -> bool | None:
        """Has this account accepted Google's lead form terms? None if it could not be read."""
        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:search",
            {"query": "SELECT customer.customer_agreement_setting.accepted_lead_form_terms "
                      "FROM customer"}, login_customer_id=cid)
        if st != 200:
            return None
        row = (body.get("results") or [{}])[0].get("customer") or {}
        return bool((row.get("customerAgreementSetting") or {}).get("acceptedLeadFormTerms"))

    @staticmethod
    def _extras_ops(cid: str, campaign_rn: str, sitelinks: list[dict], callouts: list[str],
                    lead_form: dict | None, first_temp: int = -100) -> list[dict]:
        """Sitelinks, callouts and a lead form as new assets linked to the campaign.

        Temporary ids let them ride in the campaign's own atomic mutate - measured against the
        live API, Google validates these links under validateOnly, so the dry run covers them.
        """
        ops, tid = [], first_temp
        def link(asset_body: dict, field: str):
            nonlocal tid
            rn = f"customers/{cid}/assets/{tid}"
            tid -= 1
            ops.append({"assetOperation": {"create": {"resourceName": rn, **asset_body}}})
            ops.append({"campaignAssetOperation": {"create": {
                "campaign": campaign_rn, "asset": rn, "fieldType": field}}})
        for s in sitelinks:
            sl = {"linkText": s["text"]}
            if s["description1"]:
                sl.update(description1=s["description1"], description2=s["description2"])
            link({"finalUrls": [s["final_url"]], "sitelinkAsset": sl}, "SITELINK")
        for c in callouts:
            link({"calloutAsset": {"calloutText": c}}, "CALLOUT")
        if lead_form:
            link(lead_form, "LEAD_FORM")
        return ops

    async def _site_images(self, company_id: str, cid: str, site_images: dict | None,
                           have: dict, slots: tuple[str, ...], campaign_name: str) -> tuple[dict, str | None]:
        """Fill the picture slots the account's library cannot, from the approved site images.

        Runs only after approval. Each picture is cropped exactly as the card previewed it and
        uploaded to the account's library, where it is the company's own asset from then on.
        """
        from app.services.analytics.site_reader import image_for_slot
        wanted = {s: (site_images or {}).get(s) for s in slots
                  if (site_images or {}).get(s)}
        if not wanted:
            return have, None
        ops, order = [], []
        for slot, pic in wanted.items():
            url = pic.get("url") if isinstance(pic, dict) else str(pic)
            got = await asyncio.to_thread(image_for_slot, url, slot)
            if not got:
                return have, (f"the {slot} picture approved from the website ({url}) can no "
                              "longer be downloaded or cropped - nothing was created")
            data, w, h = got
            ops.append({"create": {"name": self._clip(f"{campaign_name} {slot}", 120),
                                   "type": "IMAGE",
                                   "imageAsset": {"data": base64.b64encode(data).decode()}}})
            order.append((slot, w, h))
        st, body = await self._call(company_id, "POST", f"customers/{cid}/assets:mutate",
                                    {"operations": ops}, login_customer_id=cid)
        if st != 200:
            return have, f"Google refused the website pictures: {self._error_of(body)}"
        if len(body.get("results") or []) != len(order) or any(not r.get("resourceName") for r in body.get("results") or []):
            return have, "Google did not return all selected website images; campaign creation stopped"
        have = {k: list(v) for k, v in have.items()}
        for (slot, w, h), res in zip(order, body.get("results") or []):
            item = {"rn": res.get("resourceName"), "name": f"{campaign_name} {slot}",
                    "w": w, "h": h, "ratio": round(w / h, 2)}
            have[slot] = [item] + list(have.get(slot) or [])
            if slot == "logo":
                have["logo_wide"] = []
        return have, None

    # THE DEFAULTS THAT USED TO LIVE HERE INVENTED A CUSTOMER'S ADVERTISING.
    #
    # `_default_rsa` returned Zavorik's own marketing copy - "AI teammates that finish real
    # work", "Built for founders", "Try it free" - whenever a caller supplied fewer than
    # three headlines. `_default_keywords` ended in a hardcoded ["ai employees",
    # "ai workforce", ...]. Both fired into whichever account was being built, so a dentist
    # whose plan arrived short of copy would have run OUR ads, on THEIR budget, for a
    # product they do not sell. "Try it free" from a business with no free trial is also a
    # misrepresentation under Google's own policy - the suspension would land on them.
    #
    # It could only ever be wrong. There is no default ad copy for a business you know
    # nothing about, so the honest move is to refuse and say what is missing. The plan is
    # written by the marketing agent, which does produce real headlines and keywords; if it
    # ever stops, this must surface, not paper over it with somebody else's business.

    async def create_search_campaign(
        self,
        company_id: str,
        *,
        name: str,
        daily_budget,
        final_url: str,
        objective: str = "",
        audience: str = "",
        creative_angle: str = "",
        targeting: str = "",
        locations: list[str] | None = None,
        language: str = "en",
        bidding_strategy: str = "",
        target_cpa=None,
        headlines: list[str] | None = None,
        descriptions: list[str] | None = None,
        keywords: list | None = None,
        ad_groups: list[dict] | None = None,
        sitelinks: list[dict] | None = None,
        callouts: list[str] | None = None,
        lead_form: dict | None = None,
        site_images: dict | None = None,
        business_name: str = "",
        status: str = "PAUSED",
        validate_only: bool = False,
    ) -> dict:
        """Create a Search campaign - its ad groups, keywords, ads, sitelinks, callouts and lead
        form - in one atomic mutate.

        Returns success with resource names, or an honest error. Never claims live when
        Google refused the create. Default status is PAUSED so spend cannot start until
        a human enables it. With validate_only, Google checks the whole campaign and nothing
        is written - which is how preflight gets Google's own verdict before the card.
        """
        url = (final_url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"success": False, "error": "final_url must be an http(s) landing page"}

        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id — "
                    "reconnect Google Ads or check the account is accessible"}

        base_name = (name or objective or "").strip()
        if not base_name:
            return {"success": False, "error": "campaign needs a name or an objective - "
                    "not naming it after our own product"}
        camp_name = self._clip(base_name, 120)
        budget_name = self._clip(f"{camp_name} budget", 120)
        micros = self._budget_micros(daily_budget)
        st_status = (status or "PAUSED").upper()
        if st_status not in ("PAUSED", "ENABLED"):
            st_status = "PAUSED"

        # Deduped before counting: Google requires three DISTINCT headlines, and three
        # copies of one line passes a len() check while failing the mutate. A campaign with
        # no ad_groups is one group built from the flat fields, exactly as before.
        groups, problem = self._ad_group_specs(ad_groups, keywords, headlines, descriptions,
                                               url, camp_name)
        if problem:
            return {"success": False, "error": f"{problem}. Nothing was created."}
        links, problem = self._sitelink_specs(sitelinks)
        if problem:
            return {"success": False, "error": f"{problem}. Nothing was created."}
        notes, problem = self._callout_specs(callouts)
        if problem:
            return {"success": False, "error": f"{problem}. Nothing was created."}
        form_body = None
        if lead_form:
            if not await self.lead_form_terms_accepted(company_id, cid):
                return {"success": False, "needs_lead_form_terms": True,
                        "error": "this Google Ads account has not accepted Google's lead form "
                                 "terms, so a lead form cannot be added. The account owner "
                                 "accepts them once in Google Ads (the first time a lead form "
                                 "is added there). Nothing was created."}
            form_body, problem = self._lead_form_asset(company_id, lead_form, url,
                                                       business_name, camp_name)
            if problem:
                return {"success": False, "error": f"{problem}. Nothing was created."}

        # WHERE THE ADS ACTUALLY RUN. `targeting` was accepted, carried through the
        # approval payload, and then dropped on the floor - the campaign object had no
        # location criteria at all, which to Google means EVERYWHERE. A founder who said
        # "target India" got a campaign serving worldwide and paid for every click of it.
        #
        # Resolved rather than guessed, and refused rather than resolved wrongly: "Delhi"
        # is a Union Territory in India, a city in India, and three towns in the US and
        # Canada. Picking one silently is the same bug in a smaller disguise.
        want_places = [p for p in (locations or []) if str(p).strip()]
        if not want_places and (targeting or "").strip():
            want_places = [p.strip() for p in re.split(r"[,;/]| and ", targeting) if p.strip()]
        geo_ids: list[str] = []
        if want_places:
            places = await self.resolve_locations(company_id, want_places)
            if places.get("ambiguous"):
                return {"success": False, "ambiguous_locations": places["ambiguous"],
                        "error": "some locations match more than one real place - ask which "
                                 "before creating anything",
                        "instruction": places.get("instruction")}
            geo_ids = [r["id"] for r in (places.get("resolved") or [])]
            if places.get("unknown"):
                return {"success": False, "unknown_locations": places["unknown"],
                        "error": f"Google has no location called "
                                 f"{', '.join(places['unknown'])} - check the spelling"}
        lang_id = await self.resolve_language(company_id, language) if geo_ids or language else None

        # A STRATEGY THE ACCOUNT CANNOT FEED IS NOT A STRATEGY. Smart bidding steers by
        # conversions; with none counted it steers by zero forever, spending the whole
        # budget while looking like the modern choice. Checked here rather than left to the
        # planner, because this is a fact about the account, not a judgement about the plan.
        bid_key, bid_field, bid_spec = _bidding_config(
            bidding_strategy or "manual_cpc", target_cpa)
        if bid_spec["needs_conversions"]:
            conv = await self.list_conversion_actions(company_id)
            if conv.get("success") and not conv.get("enabled"):
                return {"success": False, "needs_conversion_tracking": True,
                        "error": f"{bid_spec['label']} optimises toward conversions, and this "
                                 "account counts none - it would bid against a number that "
                                 "is always zero. Either set up conversion tracking in "
                                 "Google Ads first, or use manual_cpc / maximize_clicks."}

        budget_rn = f"customers/{cid}/campaignBudgets/-1"
        campaign_rn = f"customers/{cid}/campaigns/-2"

        ops: list[dict] = [
            {"campaignBudgetOperation": {"create": {
                "resourceName": budget_rn,
                "name": budget_name,
                "amountMicros": micros,
                "deliveryMethod": "STANDARD",
                "explicitlyShared": False,
            }}},
            {"campaignOperation": {"create": {
                "resourceName": campaign_rn,
                "name": camp_name,
                "status": st_status,
                "advertisingChannelType": "SEARCH",
                "campaignBudget": budget_rn,
                **bid_field,
                # Required since Sep 2025 EU political ads enforcement.
                "containsEuPoliticalAdvertising":
                    "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
                "networkSettings": {
                    "targetGoogleSearch": True,
                    "targetSearchNetwork": True,
                    "targetContentNetwork": False,
                    "targetPartnerSearchNetwork": False,
                },
            }}},
        ]
        all_h, all_d = [], []
        for i, g in enumerate(groups):
            adgroup_rn = f"customers/{cid}/adGroups/-{3 + i}"
            ops.append({"adGroupOperation": {"create": {
                "resourceName": adgroup_rn,
                "name": g["name"],
                "campaign": campaign_rn,
                "status": "ENABLED",
                "type": "SEARCH_STANDARD",
                "cpcBidMicros": _billable(max(micros / 50, 100_000)),
            }}})
            for kw in g["keywords"]:
                ops.append({"adGroupCriterionOperation": {"create": {
                    "adGroup": adgroup_rn,
                    "status": "ENABLED",
                    "keyword": {"text": kw["text"], "matchType": kw["match_type"]},
                }}})
            ops.append({"adGroupAdOperation": {"create": {
                "adGroup": adgroup_rn,
                "status": "ENABLED",
                "ad": {
                    "responsiveSearchAd": {
                        "headlines": [{"text": h} for h in g["headlines"]],
                        "descriptions": [{"text": d} for d in g["descriptions"]],
                    },
                    "finalUrls": [g["final_url"]],
                },
            }}})
            all_h += g["headlines"]
            all_d += g["descriptions"]

        # The criteria that decide WHO sees this. They ride in the same atomic mutate as
        # everything else, so a campaign is never created without its targeting - the two
        # halves cannot come apart and leave a worldwide campaign behind.
        for gid in geo_ids:
            ops.append({"campaignCriterionOperation": {"create": {
                "campaign": campaign_rn,
                "location": {"geoTargetConstant": f"geoTargetConstants/{gid}"},
            }}})
        if lang_id:
            ops.append({"campaignCriterionOperation": {"create": {
                "campaign": campaign_rn,
                "language": {"languageConstant": f"languageConstants/{lang_id}"},
            }}})
        ops += self._extras_ops(cid, campaign_rn, links, notes, form_body,
                                first_temp=-(10 + len(groups)))

        # Search images are campaign assets. Include the actual image data in the
        # same validate-only/atomic request, never upload while drafting.
        if site_images:
            import asyncio
            import base64
            from app.services.analytics.site_reader import image_for_slot
            for i, (slot, pic) in enumerate(site_images.items()):
                if slot not in ("landscape", "square", "logo"):
                    return {"success": False, "error": f"unknown website image shape: {slot}"}
                image_url = pic.get("url") if isinstance(pic, dict) else str(pic)
                image = await asyncio.to_thread(image_for_slot, image_url, slot)
                if not image:
                    return {"success": False, "error": f"the selected {slot} website image cannot be downloaded or cropped"}
                resource = f"customers/{cid}/assets/-{1000 + i}"
                ops.append({"assetOperation": {"create": {
                    "resourceName": resource, "name": self._clip(f"{camp_name} {slot}", 120),
                    "type": "IMAGE", "imageAsset": {"data": base64.b64encode(image[0]).decode()}}}})
                ops.append({"campaignAssetOperation": {"create": {
                    "campaign": campaign_rn, "asset": resource,
                    "fieldType": "BUSINESS_LOGO" if slot == "logo" else "AD_IMAGE"}}})

        refused = await self._dry_run(company_id, cid, ops, all_h, all_d)
        if refused:
            log.info(f"google_ads create_search_campaign refused before creating: "
                     f"{str(refused.get('error'))[:120]}")
            return {**refused, "customer_id": cid}
        if validate_only:
            return {"success": True, "validated": True, "customer_id": cid,
                    "ad_groups": len(groups), "sitelinks": len(links), "callouts": len(notes),
                    "lead_form": bool(form_body),
                    "message": "Google checked the whole campaign and raised nothing. "
                               "Nothing was created."}

        st, body = await self._call(
            company_id, "POST", f"customers/{cid}/googleAds:mutate",
            {"mutateOperations": ops}, login_customer_id=cid)
        if st != 200:
            err = self._error_of(body)
            log.warning(f"google_ads create_search_campaign failed ({st}): {err}")
            return {"success": False, "error": err, "customer_id": cid, "http_status": st}

        results = body.get("mutateOperationResponses") or body.get("results") or []
        resource_names = []
        for r in results:
            if not isinstance(r, dict):
                continue
            for key in ("campaignBudgetResult", "campaignResult", "adGroupResult",
                        "adGroupCriterionResult", "adGroupAdResult", "assetResult",
                        "campaignAssetResult"):
                chunk = r.get(key) or {}
                rn = chunk.get("resourceName")
                if rn:
                    resource_names.append(rn)

        campaign_id = None
        for rn in resource_names:
            if "/campaigns/" in rn and "/campaignBudgets/" not in rn:
                campaign_id = rn.split("/")[-1]
                break

        log.info(f"google_ads created Search campaign '{camp_name}' "
                 f"customer={cid} status={st_status} budget_micros={micros} "
                 f"groups={len(groups)} sitelinks={len(links)} callouts={len(notes)} "
                 f"lead_form={bool(form_body)}")
        check = await self._verify_campaign(
            company_id, cid, campaign_id,
            expect={"status": st_status, "daily_budget": round(micros / 1_000_000, 2)}) \
            if campaign_id else {"verified": False,
                                 "problem": "Google returned no campaign id - do not report "
                                            "this as created until it can be read back"}
        return {
            "success": True,
            "verified": check,
            "platform": "google_ads",
            "customer_id": cid,
            "campaign_name": camp_name,
            "campaign_id": campaign_id,
            "status": st_status,
            "daily_budget_micros": micros,
            "final_url": url,
            # Reported back because "campaign created" without saying WHERE it runs is the
            # sentence that hid this bug for as long as it existed.
            "locations": [r for r in want_places] if want_places else None,
            "targeted_everywhere": not geo_ids,
            "bidding_strategy": bid_key,
            "ad_groups": [{"name": g["name"], "keywords": [k["text"] for k in g["keywords"]]}
                          for g in groups],
            "keywords": [k["text"] for g in groups for k in g["keywords"]],
            "sitelinks": [s["text"] for s in links],
            "images_used": list((site_images or {}).keys()),
            "callouts": notes,
            "lead_form": bool(form_body),
            "lead_form_delivers_to_orgos": bool(
                form_body and form_body["leadFormAsset"].get("deliveryMethods")),
            "resource_names": resource_names,
            "message": (
                f"Search campaign '{camp_name}' created in Google Ads "
                f"({st_status}). "
                + ("Enable it in Google Ads when ready to spend."
                   if st_status == "PAUSED" else "It is ENABLED — spend can start.")
            ),
        }
