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
            from app.services.google_ads_oauth_service import GoogleAdsOAuthService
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
        from app.services.integration_action_service import IntegrationActionService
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
            from app.services.google_ads_oauth_service import GoogleAdsOAuthService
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
                        return f"{label}: {e.get('message', '')}".strip(": ")
            except Exception:
                pass
            if err.get("message"):
                return str(err["message"])
        return "unknown error"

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
        return int(round(amount * 1_000_000))

    def _default_rsa(self, *, name: str, objective: str, angle: str) -> tuple[list[str], list[str]]:
        seed = (angle or objective or name or "Grow with us").strip()
        headlines = [
            self._clip(seed, 30),
            self._clip(f"{seed} — start today", 30),
            self._clip("Results that ship", 30),
            self._clip("Built for founders", 30),
            self._clip("Try it free", 30),
        ]
        descriptions = [
            self._clip(
                f"{seed}. AI teammates that finish real work — not another chatbot demo.",
                90),
            self._clip(
                "Draft, approve, publish. See why teams switch from chat tools to outcomes.",
                90),
        ]
        # RSA needs ≥3 unique headlines and ≥2 descriptions.
        seen: set[str] = set()
        uniq_h = []
        for h in headlines:
            if h and h.lower() not in seen:
                seen.add(h.lower())
                uniq_h.append(h)
        while len(uniq_h) < 3:
            uniq_h.append(self._clip(f"Option {len(uniq_h)+1}", 30))
        return uniq_h[:15], descriptions[:4]

    def _default_keywords(self, *, objective: str, targeting: str) -> list[str]:
        raw = []
        for blob in (targeting, objective):
            for part in (blob or "").replace(",", " ").split():
                w = part.strip().lower()
                if len(w) >= 3 and w.isalpha():
                    raw.append(w)
        # Prefer phrase-ish seeds from the objective.
        seeds = []
        if (objective or "").strip():
            seeds.append(self._clip(objective.strip(), 80))
        for w in raw:
            if w not in seeds:
                seeds.append(w)
            if len(seeds) >= 8:
                break
        return seeds[:8] or ["ai employees", "ai workforce", "ai marketing team"]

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

        camp_name = self._clip((name or objective or "Zavorik Search").strip(), 120)
        budget_name = self._clip(f"{camp_name} budget", 120)
        micros = self._budget_micros(daily_budget)
        st_status = (status or "PAUSED").upper()
        if st_status not in ("PAUSED", "ENABLED"):
            st_status = "PAUSED"

        h_in = [self._clip(str(h), 30) for h in (headlines or []) if str(h).strip()]
        d_in = [self._clip(str(d), 90) for d in (descriptions or []) if str(d).strip()]
        if len(h_in) < 3 or len(d_in) < 2:
            dh, dd = self._default_rsa(
                name=camp_name, objective=objective or camp_name,
                angle=creative_angle or audience or "")
            h_in = (h_in + [h for h in dh if h not in h_in])[:15]
            d_in = (d_in + [d for d in dd if d not in d_in])[:4]
        while len(h_in) < 3:
            h_in.append(self._clip(f"{camp_name} {len(h_in)+1}", 30))
        while len(d_in) < 2:
            d_in.append(self._clip(f"Learn more about {camp_name}.", 90))

        kws = [k.strip() for k in (keywords or []) if str(k).strip()]
        if not kws:
            kws = self._default_keywords(objective=objective or camp_name,
                                         targeting=targeting or audience or "")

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
                "cpcBidMicros": max(int(micros / 50), 100_000),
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
