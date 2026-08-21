"""Is the Google Ads developer token allowed to touch real accounts yet?

Run after applying for Basic access - it answers the one question the Google Ads UI
answers slowly, and it asks GOOGLE rather than trusting our config:

    python scripts/check_google_ads_access.py

`listAccessibleCustomers` succeeds even on a test-only token, which is what makes this
confusing to check by hand - the connection looks healthy right up until the first real
call. So this does both: lists the accounts, then actually reads one, which is the call
that a test-only token is refused for.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import GOOGLE_ADS_DEVELOPER_TOKEN  # noqa: E402
from app.repositories.company_repository import CompanyRepository  # noqa: E402
from app.services.analytics.google_ads_api_service import GoogleAdsApiService  # noqa: E402


async def main() -> int:
    svc = GoogleAdsApiService()
    tok = (GOOGLE_ADS_DEVELOPER_TOKEN or "").strip()
    print(f"developer token : {tok[:4] + '...' + tok[-3:] if tok else 'NOT SET'}")
    if not tok:
        print("\nNo developer token in .env - nothing to check.")
        return 1

    rows = CompanyRepository()._db.table("companies").select("id,name").limit(1).execute().data or []
    if not rows:
        print("\nNo company found.")
        return 1
    company_id, company_name = rows[0]["id"], rows[0].get("name")
    print(f"company         : {company_name}")

    status, body = await svc._call(company_id, "GET", "customers:listAccessibleCustomers")
    if status != 200:
        print(f"\nCannot even list accounts (http {status}): {svc._error_of(body)}")
        print("That is an auth problem, not an access-level one - reconnect Google Ads.")
        return 1

    accounts = [r.split("/")[-1] for r in (body.get("resourceNames") or [])]
    pretty = ", ".join(f"{a[:3]}-{a[3:6]}-{a[6:]}" for a in accounts)
    print(f"accounts visible: {pretty or '(none)'}")
    if not accounts:
        return 1

    # The real test. A test-only token is refused HERE, not above.
    target = accounts[0]
    status, body = await svc._call(
        company_id, "POST", f"customers/{target}/googleAds:search",
        {"query": "SELECT customer.id, customer.descriptive_name FROM customer"},
        login_customer_id=target,
    )
    if status == 200:
        name = ((body.get("results") or [{}])[0].get("customer") or {}).get("descriptiveName")
        print(f"\nAPPROVED - read a real account ok ({name or target}).")
        print("Campaign creation will work.")
        return 0

    err = svc._error_of(body)
    print(f"\nNOT APPROVED YET (http {status})")
    print(f"  {err}")
    if "NOT_APPROVED" in err:
        print("\nThe token is still test-account only. Apply for Basic access in the")
        print("manager account that owns it: Tools & Settings > Setup > API Center.")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
