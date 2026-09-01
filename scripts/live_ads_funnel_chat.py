"""Live: Ads→Revenue funnel chat — routing, leads join, real reply.

Shows:
  1) how a lead gets UTM (capture contract)
  2) what leads exist for the company + which match Ads campaigns
  3) IntentRouter → Logan
  4) CeoAgent turn: tools + reply

Usage:
  py scripts/live_ads_funnel_chat.py
"""
from __future__ import annotations

import logging
import sys

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
logging.disable(logging.WARNING)

from app.agents.base import EmployeeAgent
from app.agents.ceo.agent import CeoAgent
from app.agents.intent_router import IntentRouter, _is_our_paid_google_ads_ask
from app.repositories.company_repository import CompanyRepository
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.lead_repository import LeadRepository
from app.services.analytics.ads_funnel_attribution import (
    campaign_key_for_lead,
    is_google_ads_touch,
    normalize_campaign_key,
    normalize_utm,
)
from app.services.analytics.ads_platform_service import _run_async
from app.services.analytics.google_ads_api_service import GoogleAdsApiService

CID = "1a3ec55b-5064-4c76-9464-ce8670059736"

CHAT_MSGS = [
    "ads se kitna revenue aaya last 30 days",
    "Google Ads ka CPL aur cost per meeting batao",
    "ads spend se leads meetings deals tak funnel dikhao",
]


def _connected() -> list[str]:
    out = []
    for row in IntegrationRepository().get_by_company(CID) or []:
        name = (row.get("provider") or "").strip()
        if name and (row.get("status") or "connected") != "disconnected":
            out.append(name)
    return out


def _print_lead_pipeline() -> list[dict]:
    print("\n========== HOW LEADS ENTER + JOIN ADS ==========", flush=True)
    print(
        """
Capture path (already live):
  Landing page form
    → POST /api/v1/leads/public/{company_id}
    → leads row with utm jsonb
    → landing JS stores: utm.source / medium / campaign / term / content
       from ?utm_source=&utm_medium=&utm_campaign=

Ads join (soft):
  normalize(utm.campaign) == normalize(Google Ads campaign.name)
  Then meetings.lead_id + deals.lead_id → revenue
""".strip(),
        flush=True,
    )

    ads = _run_async(GoogleAdsApiService().campaign_period_metrics(CID, days=30)) or {}
    camps = ads.get("campaigns") or []
    print(f"\nAds campaigns (30d): {len(camps)}", flush=True)
    for c in camps[:8]:
        print(
            f"  - {c.get('name')!r}  status={c.get('status')}  "
            f"spend=${c.get('spend')}  key={normalize_campaign_key(c.get('name'))!r}",
            flush=True,
        )
    camp_keys = {normalize_campaign_key(c.get("name")) for c in camps}

    leads = LeadRepository().list_for_company(CID, limit=50)
    print(f"\nLeads in OrgOS: {len(leads)}", flush=True)
    matched = unmatched_g = other = 0
    for lead in leads[:20]:
        utm = normalize_utm(lead.get("utm"))
        google = is_google_ads_touch(
            utm,
            source=str(lead.get("source") or ""),
            source_detail=str(lead.get("source_detail") or ""),
        )
        key = campaign_key_for_lead(lead)
        tag = "other"
        if google and key and key in camp_keys:
            tag = "MATCH→Ads campaign"
            matched += 1
        elif google:
            tag = "Google touch, no campaign match"
            unmatched_g += 1
        else:
            other += 1
        print(
            f"  [{tag}] {lead.get('email') or lead.get('name') or lead.get('id')}  "
            f"status={lead.get('status')}  utm={dict(utm.__dict__)}",
            flush=True,
        )
    if len(leads) > 20:
        print(f"  … +{len(leads) - 20} more", flush=True)
    print(
        f"\nJoin summary: matched={matched}  google_unmatched={unmatched_g}  other={other}",
        flush=True,
    )
    print(
        "To make a lead show on the funnel: open LP with "
        "?utm_source=google&utm_medium=cpc&utm_campaign=<EXACT Ads campaign name> "
        "then submit the form.",
        flush=True,
    )
    return leads


def _route_one(msg: str, depts, agents, connected) -> None:
    belt = _is_our_paid_google_ads_ask(msg)
    d = IntentRouter().route(
        msg, [], departments=depts, agents=agents, connected=connected,
    )
    print(f"\n--- ROUTE: {msg!r}", flush=True)
    print(f"    belt_paid_ads={belt}  → action={d.action} role={d.role} "
          f"reason={d.reason!r}", flush=True)


def _chat_one(company: dict, msg: str) -> None:
    tools: set[str] = set()
    roles: set[str] = set()
    orig = EmployeeAgent._dispatch_call
    alex_orig = CeoAgent._execute_verified

    def spy(self, name, args, delegations):
        tools.add(name)
        roles.add(self.node.get("role") or "?")
        return orig(self, name, args, delegations)

    def aspy(self, name, args):
        tools.add(name)
        roles.add("alex")
        return alex_orig(self, name, args)

    EmployeeAgent._dispatch_call = spy
    CeoAgent._execute_verified = aspy
    reply = ""
    try:
        print(f"\n========== CHAT: {msg} ==========", flush=True)
        out = CeoAgent(CID).run(company, [], msg)
        reply = (out[0] if isinstance(out, tuple) else str(out or "")) or ""
    except Exception as e:
        reply = f"ERROR: {type(e).__name__}: {e}"
    finally:
        EmployeeAgent._dispatch_call = orig
        CeoAgent._execute_verified = alex_orig

    specs = sorted(r for r in roles if r != "alex") or ["(alex only)"]
    print(f"ROLE: {specs}", flush=True)
    print(f"TOOLS: {sorted(tools)}", flush=True)
    print("REPLY:", flush=True)
    print((reply or "(empty)")[:2000], flush=True)


def main() -> None:
    company = CompanyRepository().find_one(id=CID)
    connected = _connected()
    print(f"company={CID}\nconnected={connected}", flush=True)

    _print_lead_pipeline()

    # Minimal roster for router (CEO path loads real roster itself).
    from app.repositories.department_repository import DepartmentRepository
    depts = DepartmentRepository().get_by_company(CID) or [{"name": "Marketing"}]
    agents = [{
        "role": "google_ads_manager", "name": "Logan",
        "departments": {"name": "Marketing"},
    }]

    print("\n========== ROUTING (IntentRouter) ==========", flush=True)
    for m in CHAT_MSGS:
        _route_one(m, depts, agents, connected)

    print("\n========== LIVE CEO CHAT ==========", flush=True)
    for m in CHAT_MSGS:
        _chat_one(company, m)


if __name__ == "__main__":
    main()
