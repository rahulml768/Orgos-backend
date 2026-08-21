"""Live probe: Google Ads wired? Can we resolve customer + hit API?

Creates nothing unless --create is passed (then PAUSED Search only).
Never prints tokens or secrets.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from dotenv import load_dotenv

load_dotenv()


async def main(create: bool) -> int:
    from app.core.config import (
        GOOGLE_ADS_DEVELOPER_TOKEN, GOOGLE_ADS_CLIENT_ID, GOOGLE_ADS_API_VERSION,
    )
    from app.db.client import supabase
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService
    from app.services.analytics.google_ads_oauth_service import GoogleAdsOAuthService
    from app.utils.provider_utils import is_provider_connected
    from app.repositories.integration_repository import IntegrationRepository

    print("=== config ===")
    print("dev_token:", "yes" if GOOGLE_ADS_DEVELOPER_TOKEN else "NO")
    print("oauth_client:", "yes" if GOOGLE_ADS_CLIENT_ID else "NO")
    print("api_version:", GOOGLE_ADS_API_VERSION)
    print("api.configured:", GoogleAdsApiService().configured())
    print("oauth.configured:", GoogleAdsOAuthService().configured())

    rows = (
        supabase.table("integrations")
        .select("company_id, provider, status, config")
        .eq("provider", "google_ads")
        .execute()
        .data
    ) or []
    print("\n=== integrations ===")
    print("google_ads rows:", len(rows))
    if not rows:
        print("FAIL: no google_ads integration row — connect Google Ads in app first")
        return 2

    repo = IntegrationRepository()
    picked = None
    for r in rows:
        cid = r["company_id"]
        cfg = r.get("config") or {}
        connected = is_provider_connected(repo, cid, "google_ads")
        has_refresh = bool(cfg.get("google_refresh_token"))
        print(
            f"- company={cid[:8]}… status={r.get('status')} "
            f"connected={connected} has_refresh={has_refresh} "
            f"auth_mode={cfg.get('auth_mode')}"
        )
        if has_refresh and picked is None:
            picked = cid

    if not picked:
        print("FAIL: no company has google_refresh_token — reconnect Google Ads (direct OAuth)")
        return 3

    company_id = picked
    print("\n=== live API (company", company_id[:8] + "…) ===")

    oauth = GoogleAdsOAuthService()
    token = await oauth.access_token(company_id)
    print("access_token_ok:", bool(token))
    if not token:
        print("FAIL: could not refresh access token (OAuth broken / revoked)")
        return 4

    api = GoogleAdsApiService()
    cid = await api.customer_id(company_id)
    print("customer_id_resolved:", bool(cid), f"digits={len(cid) if cid else 0}")
    if not cid:
        print("FAIL: could not listAccessibleCustomers / resolve customer id")
        # One raw call for error shape (no secrets).
        st, body = await api._call(company_id, "GET", "customers:listAccessibleCustomers")
        err = api._error_of(body) if hasattr(api, "_error_of") else body
        print("listAccessibleCustomers status:", st, "error:", str(err)[:400])
        return 5

    # Lightweight read: searchStream campaigns (limit via GAQL).
    gaql = (
        "SELECT campaign.id, campaign.name, campaign.status "
        "FROM campaign ORDER BY campaign.id LIMIT 3"
    )
    st, body = await api._call(
        company_id, "POST", f"customers/{cid}/googleAds:searchStream",
        {"query": gaql}, login_customer_id=cid,
    )
    print("searchStream status:", st)
    if st != 200:
        print("FAIL searchStream:", api._error_of(body)[:400])
        return 6
    print("searchStream OK — Google Ads API is live")

    if not create:
        print("\n(skip create — pass --create to build a PAUSED Search campaign)")
        return 0

    co = (
        supabase.table("companies")
        .select("website,name")
        .eq("id", company_id)
        .limit(1)
        .execute()
        .data
        or [{}]
    )[0]
    url = (co.get("website") or "").strip()
    if url and not url.startswith("http"):
        url = "https://" + url
    if not url:
        print("FAIL create: company has no website for landing_url")
        return 7

    print("\n=== create PAUSED Search ===")
    print("landing_url:", url)
    res = await api.create_search_campaign(
        company_id,
        name="Zavorik Live Probe Search",
        daily_budget=50,  # USD monthly-ish → ~$1.67/day, PAUSED
        final_url=url,
        objective="Live probe — do not enable",
        keywords=["zavorik probe"],
        headlines=["Zavorik probe", "Do not enable", "Test campaign"],
        descriptions=["Paused probe campaign. Safe to delete.",
                      "Created by OrgOS live wiring check."],
        status="PAUSED",
    )
    print("success:", res.get("success"))
    if not res.get("success"):
        print("FAIL create:", (res.get("error") or "")[:500])
        return 8
    print("campaign_id:", res.get("campaign_id"))
    print("status:", res.get("status"))
    print("message:", res.get("message"))
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--create", action="store_true",
                   help="Also create a PAUSED Search campaign")
    args = p.parse_args()
    try:
        code = asyncio.run(main(args.create))
    except Exception as e:
        print("EXCEPTION:", type(e).__name__, str(e)[:400])
        code = 99
    sys.exit(code)
