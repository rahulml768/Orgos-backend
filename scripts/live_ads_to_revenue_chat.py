"""Live: multi-step 'ads → leads → revenue' chat — who Alex routes to."""
from __future__ import annotations

import logging
import sys

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
logging.disable(logging.WARNING)

from app.agents.base import EmployeeAgent
from app.agents.ceo.agent import CeoAgent
from app.agents.intent_router import IntentRouter
from app.repositories.company_repository import CompanyRepository
from app.repositories.department_repository import DepartmentRepository
from app.repositories.integration_repository import IntegrationRepository

CID = "1a3ec55b-5064-4c76-9464-ce8670059736"

MSG = (
    "Google Ads pe ek search campaign banao jo leads laaye, "
    "phir un leads se meetings aur revenue generate karo. "
    "Poora flow chalao: ads create → leads → sales follow-up → deal close. "
    "Landing page agentra.live, budget $200/month, target India."
)


def main() -> None:
    company = CompanyRepository().find_one(id=CID)
    connected = []
    for row in IntegrationRepository().get_by_company(CID) or []:
        name = (row.get("provider") or "").strip()
        if name and (row.get("status") or "connected") != "disconnected":
            connected.append(name)
    depts = DepartmentRepository().get_by_company(CID) or []
    print(f"connected={connected}", flush=True)
    print(f"MSG: {MSG}", flush=True)

    d = IntentRouter().route(
        MSG, [], departments=depts or [{"name": "Marketing"}, {"name": "Sales"}],
        agents=[
            {"role": "google_ads_manager", "name": "Logan",
             "departments": {"name": "Marketing"}},
            {"role": "outreach_specialist", "name": "Casey",
             "departments": {"name": "Sales"}},
            {"role": "account_executive", "name": "Morgan",
             "departments": {"name": "Sales"}},
            {"role": "sales_development_rep", "name": "Jordan",
             "departments": {"name": "Sales"}},
        ],
        connected=connected,
    )
    print(
        f"\nROUTER: action={d.action} role={d.role} dept={d.department} "
        f"depts={getattr(d, 'departments', None)} reason={d.reason!r}",
        flush=True,
    )

    tools: set[str] = set()
    roles: set[str] = set()
    delegations: list[str] = []
    orig = EmployeeAgent._dispatch_call
    alex_orig = CeoAgent._execute_verified

    def spy(self, name, args, dels):
        tools.add(name)
        role = self.node.get("role") or "?"
        roles.add(role)
        if name.startswith("delegate") or name in (
            "launch_ads_campaign", "ads_revenue_funnel", "book_meeting",
            "close_deal", "request_approval",
        ):
            delegations.append(
                f"{role}.{name}({ {k: str(v)[:80] for k, v in (args or {}).items()} })"
            )
        return orig(self, name, args, dels)

    def aspy(self, name, args):
        tools.add(name)
        roles.add("alex")
        if name in (
            "delegate_to_specialist", "delegate_to_department",
            "coordinate_departments", "propose_workflow",
        ):
            delegations.append(
                f"alex.{name}(role={args.get('role')!r} dept={args.get('department')!r} "
                f"depts={args.get('departments')!r} task={(args.get('task') or args.get('goal') or '')[:100]!r})"
            )
        return alex_orig(self, name, args)

    EmployeeAgent._dispatch_call = spy
    CeoAgent._execute_verified = aspy
    reply = ""
    try:
        print("\n===== LIVE CEO.run =====", flush=True)
        out = CeoAgent(CID).run(company, [], MSG)
        reply = (out[0] if isinstance(out, tuple) else str(out or "")) or ""
        actions = out[1] if isinstance(out, tuple) and len(out) > 1 else []
        print(f"ACTIONS types: {[a.get('type') for a in (actions or []) if isinstance(a, dict)]}", flush=True)
    except Exception as e:
        reply = f"ERROR: {type(e).__name__}: {e}"
    finally:
        EmployeeAgent._dispatch_call = orig
        CeoAgent._execute_verified = alex_orig

    print(f"\nROLES HIT: {sorted(roles)}", flush=True)
    print(f"TOOLS: {sorted(tools)}", flush=True)
    print("\nDELEGATION / KEY CALLS:", flush=True)
    for line in delegations:
        print(f"  • {line}", flush=True)
    print("\nREPLY:", flush=True)
    print((reply or "(empty)")[:2500], flush=True)


if __name__ == "__main__":
    main()
