"""
Fire ONE Pipedream action and print exactly what comes back.

Why this exists: we're about to build fetch tools (Search Console, GA4) that parse a
response shape. Guessing that shape is how you ship a bug that looks like it works -
the same mistake that turned "write content for this site" into a competitor takedown.
So: make the real call, look at the real JSON, then write the parser against it.

    # 1. Prove the connection works and see the simplest shape (no props needed)
    python scripts/test_integration_action.py --company-id <uuid> --preset gsc-sites

    # 2. The one we actually want: impressions / clicks / CTR / position
    python scripts/test_integration_action.py --company-id <uuid> --preset gsc-analytics \
        --props '{"siteUrl": "https://www.ncaexcavating.com/"}'

    # 3. GA4
    python scripts/test_integration_action.py --company-id <uuid> --preset ga-report \
        --props '{"propertyId": "123456789"}'

    # anything else
    python scripts/test_integration_action.py --company-id <uuid> \
        --provider google_analytics --action google_analytics-list-accounts

The prop NAMES below are a starting guess - Pipedream decides the real ones. If a call
fails on a missing/unknown prop, the error tells you the correct name; pass it with
--props and go again. That loop is the point: discover, don't assume.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, timedelta

from dotenv import load_dotenv

load_dotenv()

# Check the env BEFORE importing the app - app.db.client builds a Supabase client at
# import time, so a missing key surfaces as an unrelated stack trace three modules deep.
_REQUIRED = (
    "SUPABASE_URL", "SUPABASE_KEY",
    "PIPEDREAM_CLIENT_ID", "PIPEDREAM_CLIENT_SECRET", "PIPEDREAM_PROJECT_ID",
)
_missing = [k for k in _REQUIRED if not __import__("os").getenv(k)]
if _missing:
    print("Missing env vars:", ", ".join(_missing))
    print("\nCopy them from Render: your service -> Environment tab -> into Orgos-backend/.env")
    print("(PIPEDREAM_ENVIRONMENT is optional - defaults to 'development'.)")
    print("Nothing else from the live .env is needed: no LLM keys, no Slack, no Tavily.")
    raise SystemExit(2)

from app.services.integrations.integration_action_service import IntegrationActionService  # noqa: E402

_TODAY = date.today()
_28D_AGO = _TODAY - timedelta(days=28)

PRESETS = {
    "gsc-sites": ("google_search_console", "google_search_console-list-sites", {}),
    "gsc-analytics": ("google_search_console", "google_search_console-query-search-analytics", {
        "startDate": _28D_AGO.isoformat(),
        "endDate": _TODAY.isoformat(),
        "dimensions": ["query"],
        "rowLimit": 25,
    }),
    "gsc-inspect": ("google_search_console", "google_search_console-inspect-url", {}),
    "ga-accounts": ("google_analytics", "google_analytics-list-accounts", {}),
    "ga-report": ("google_analytics", "google_analytics-run-report", {
        "startDate": _28D_AGO.isoformat(),
        "endDate": _TODAY.isoformat(),
        "metrics": ["activeUsers", "sessions"],
        "dimensions": ["pagePath"],
    }),
    "ga-realtime": ("google_analytics", "google_analytics-get-realtime-report", {}),
}


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--company-id", required=True, help="company whose integration to use")
    ap.add_argument("--preset", choices=sorted(PRESETS), help="a known action to try")
    ap.add_argument("--provider", help="e.g. google_analytics (if not using --preset)")
    ap.add_argument("--action", help="e.g. google_analytics-run-report")
    ap.add_argument("--props", default="{}", help="JSON props, merged over the preset's")
    args = ap.parse_args()

    if args.preset:
        provider, action, props = PRESETS[args.preset]
        props = {**props, **json.loads(args.props)}
    elif args.provider and args.action:
        provider, action, props = args.provider, args.action, json.loads(args.props)
    else:
        print("Give --preset, or both --provider and --action.")
        return 2

    print(f"provider : {provider}")
    print(f"action   : {action}")
    print(f"props    : {json.dumps(props)}\n")

    res = await IntegrationActionService().execute(args.company_id, provider, action, props)

    ok = res.get("success")
    print(f"success  : {ok}")
    if not ok:
        print(f"error    : {res.get('error')}")
        if res.get("needs_reconnect"):
            print("\n-> Not connected for this company. Connect it in OrgOS -> Integrations first.")
        else:
            print("\n-> If this names a missing/unknown property, that IS the answer: pass the")
            print("   correct prop via --props and run again. Pipedream's error is the doc.")
        return 2

    if res.get("summary"):
        print(f"summary  : {res['summary']}")

    data = res.get("data")
    print("\n=== RAW DATA - this is the shape the fetch tool must parse ===")
    print(json.dumps(data, indent=2, default=str)[:6000])

    # The parser needs to know where the rows live and what a row looks like.
    print("\n=== shape notes ===")
    if isinstance(data, dict):
        print(f"  top-level keys : {list(data)}")
        for k, v in data.items():
            if isinstance(v, list) and v:
                print(f"  '{k}' is a list of {len(v)} - first item keys: "
                      f"{list(v[0]) if isinstance(v[0], dict) else type(v[0]).__name__}")
    elif isinstance(data, list):
        print(f"  a list of {len(data)} - first item: "
              f"{list(data[0]) if data and isinstance(data[0], dict) else type(data[0]).__name__ if data else 'empty'}")
    else:
        print(f"  {type(data).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
