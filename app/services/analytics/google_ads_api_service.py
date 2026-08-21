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

import base64

import httpx

from app.core.config import (
    GOOGLE_ADS_DEVELOPER_TOKEN, GOOGLE_ADS_API_VERSION,
    PIPEDREAM_PROJECT_ID, PIPEDREAM_ENVIRONMENT,
)
from app.core.logger import get_logger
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


def _u64(url: str) -> str:
    return base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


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
        return {"success": True, "paused": len(ids),
                "campaigns": [str(i) for i in ids], "customer_id": cid}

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
            return None, {"success": False,
                          "error": "name the campaign - I will not guess which one"}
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
        live = (row.get("campaign") or {}).get("status") == "ENABLED"
        log.info(f"google_ads budget '{name}' {was} -> {now}/day")
        return {"success": True, "campaign": name, "was": was, "daily_budget": now,
                "is_live": live, "customer_id": cid,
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
        return {"success": True, "campaign": name, "added": len(clean),
                "terms": clean, "customer_id": cid,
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
        return {"success": True, "campaign": name, "added": len(clean),
                "keywords": clean, "match_type": mt, "is_live": live, "customer_id": cid,
                "instruction": (
                    f"Say which keywords were added and that they are {mt} match. "
                    + ("This campaign is LIVE, so it can start matching these today - that "
                       "widens what it spends on."
                       if live else
                       "This campaign is PAUSED, so nothing changes until it is enabled."))}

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
            return None, {"success": False,
                          "error": "that campaign has no ad group (Performance Max uses "
                                   "asset groups, which have no keyword bids)"}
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
        from app.utils.money import parse_usd

        cid = await self.customer_id(company_id)
        if not cid:
            return {"success": False, "error": "could not resolve Google Ads customer id"}
        want = parse_usd(bid)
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
        was = round(_num(crit.get("cpcBidMicros")) / 1_000_000, 2)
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
        return {"success": True, "keyword": text, "was": was, "bid": now,
                "campaign": (row.get("campaign") or {}).get("name"), "is_live": live,
                "instruction": (
                    f"State both numbers - {text!r} went from {was} to {now} per click. "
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
        return {"success": True, "paused": names, "not_found": missed,
                "campaign": (row.get("campaign") or {}).get("name"),
                "instruction": ("Say which keywords stopped, and name any in `not_found` "
                                "that were already off or never there - silence about those "
                                "reads as if they were handled.")}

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
        return {"success": True, "campaign": name, "campaign_id": camp_id,
                "daily_budget": daily, "customer_id": cid,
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
        """Daily budget in account currency (USD) → micros. Floor at $1."""
        from app.utils.money import parse_usd
        amount = parse_usd(daily_budget)
        if amount is None:
            amount = 0.0
        # Approval budgets are often monthly totals — if large, treat as monthly / 30.
        if amount >= 100:
            amount = amount / 30.0
        amount = max(amount, 1.0)
        return _billable(amount * 1_000_000)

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
        headlines: list[str] | None = None,
        descriptions: list[str] | None = None,
        keywords: list[str] | None = None,
        status: str = "PAUSED",
    ) -> dict:
        """Create a Search campaign + ad group + keywords + RSA in one atomic mutate.

        Returns success with resource names, or an honest error. Never claims live when
        Google refused the create. Default status is PAUSED so spend cannot start until
        a human enables it in Google Ads (or a later enable call) — approval already
        gated the plan; this builds the account objects.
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
        # copies of one line passes a len() check while failing the mutate.
        h_in, d_in = [], []
        for h in (headlines or []):
            h = self._clip(str(h), 30)
            if h and h.lower() not in {x.lower() for x in h_in}:
                h_in.append(h)
        for d in (descriptions or []):
            d = self._clip(str(d), 90)
            if d and d.lower() not in {x.lower() for x in d_in}:
                d_in.append(d)
        if len(h_in) < 3 or len(d_in) < 2:
            return {"success": False, "error": (
                f"ad copy is short - Google needs 3 distinct headlines (got {len(h_in)}) "
                f"and 2 descriptions (got {len(d_in)}). Nothing was created. Write the copy "
                "for this business and try again.")}
        h_in, d_in = h_in[:15], d_in[:4]

        kws = []
        for k in (keywords or []):
            k = str(k).strip()
            if k and k.lower() not in {x.lower() for x in kws}:
                kws.append(k)
        if not kws:
            return {"success": False,
                    "error": "no keywords for this campaign - nothing was created"}

        budget_rn = f"customers/{cid}/campaignBudgets/-1"
        campaign_rn = f"customers/{cid}/campaigns/-2"
        adgroup_rn = f"customers/{cid}/adGroups/-3"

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
                "manualCpc": {"enhancedCpcEnabled": False},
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
            {"adGroupOperation": {"create": {
                "resourceName": adgroup_rn,
                "name": self._clip(f"{camp_name} — core", 120),
                "campaign": campaign_rn,
                "status": "ENABLED",
                "type": "SEARCH_STANDARD",
                "cpcBidMicros": _billable(max(micros / 50, 100_000)),
            }}},
        ]
        for i, kw in enumerate(kws[:15]):
            ops.append({"adGroupCriterionOperation": {"create": {
                "adGroup": adgroup_rn,
                "status": "ENABLED",
                "keyword": {
                    "text": self._clip(kw, 80),
                    "matchType": "BROAD" if i == 0 else "PHRASE",
                },
            }}})
        ops.append({"adGroupAdOperation": {"create": {
            "adGroup": adgroup_rn,
            "status": "ENABLED",
            "ad": {
                "responsiveSearchAd": {
                    "headlines": [{"text": h} for h in h_in[:15]],
                    "descriptions": [{"text": d} for d in d_in[:4]],
                },
                "finalUrls": [url],
            },
        }}})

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
                        "adGroupCriterionResult", "adGroupAdResult"):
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
                 f"customer={cid} status={st_status} budget_micros={micros}")
        return {
            "success": True,
            "platform": "google_ads",
            "customer_id": cid,
            "campaign_name": camp_name,
            "campaign_id": campaign_id,
            "status": st_status,
            "daily_budget_micros": micros,
            "final_url": url,
            "keywords": kws[:15],
            "resource_names": resource_names,
            "message": (
                f"Search campaign '{camp_name}' created in Google Ads "
                f"({st_status}). "
                + ("Enable it in Google Ads when ready to spend."
                   if st_status == "PAUSED" else "It is ENABLED — spend can start.")
            ),
        }
