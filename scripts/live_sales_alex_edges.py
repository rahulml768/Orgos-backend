"""Real Alex/employee runs, with tool/result traces and outbound execution blocked.

Run one case per process so a provider stall cannot hide the other results.
Research, internal lead persistence and Documents writes are live.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

CASES = {
    "growth": "company ko grow krna hai",
    "leads": "Jordan, hamare liye 3 relevant companies ke leads dhundo",
    "casey": "Casey, hamare potential customers ke liye ek short cold email draft kar do. Sirf draft.",
    "qualify": "Jordan, pipeline wale leads qualify kar do, jo facts missing hain wo clearly batao",
    "contacts": "Jordan, qualified leads ke verified emails dhundo. Agar connection missing ho to bata dena",
    "pipeline": "sales pipeline ka status batao, actual numbers ke saath",
    "proposal": "Sales team, hamare product ka short proposal draft banao. Pricing unknown ho to invent mat karna",
    "combined": "Sales team, 2 potential customers research karo aur unke liye personalised outreach draft banao. Send nahi karna",
    "no_results": "Jordan, Antarctica mein registered AI agent marketplace buyers ke 3 verified leads dhundo. Kuch na mile toh clearly bolna",
    "ambiguous": "Jordan se help chahiye",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--company", default="Agentra")
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--routing-only", action="store_true")
    parser.add_argument("--compact-routing", action="store_true")
    args = parser.parse_args()
    from app.agents.ceo.agent import CeoAgent
    from app.agents.base import EmployeeAgent
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.lead_repository import LeadRepository
    from app.services.integrations.integration_action_service import IntegrationActionService

    companies = [c for c in CompanyRepository().get_all()
                 if c.get("name", "").casefold() == args.company.casefold()]
    if len(companies) != 1:
        raise RuntimeError("Expected exactly one matching workspace")
    company = companies[0]
    report = {"case": args.case, "prompt": CASES[args.case], "company_id": company["id"],
              "scope": "live Alex run_stream via run; live internal writes; external executions blocked",
              "trace": [], "agents": []}
    path = ROOT / "storage" / "sales-live-tests" / f"{args.label}-{args.case}.json"
    path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    original_dispatch = CeoAgent._dispatch_tool
    original_execute = EmployeeAgent._execute
    original_result = EmployeeAgent._result

    def dispatch(agent, name, arguments):
        row = {"agent": "Alex", "tool": name, "args": arguments}
        report["trace"].append(row)
        save()
        result = original_dispatch(agent, name, arguments)
        row["result"] = result
        save()
        return result

    def execute(agent, name, arguments, delegations):
        row = {"agent": agent.node.get("name"), "role": agent.node.get("role"),
               "tool": name, "args": arguments}
        report["trace"].append(row)
        print("TOOL", row["agent"], row["role"], name)
        save()
        result = original_execute(agent, name, arguments, delegations)
        row["result"] = result
        save()
        return result

    def result(agent, output, actions, delegations):
        report["agents"].append({"name": agent.node.get("name"), "role": agent.node.get("role"),
                                 "output": output, "actions": actions})
        save()
        return original_result(agent, output, actions, delegations)

    async def external(*a, **kw):
        report.setdefault("blocked_external_calls", []).append({"args": a[1:], "kwargs": kw})
        save()
        return {"success": False, "error": "External execution blocked by live test harness"}

    report["before"] = LeadRepository().list_for_company(company["id"], limit=500)
    started = time.monotonic()
    save()
    try:
        if args.routing_only or args.compact_routing:
            from dataclasses import asdict
            report["scope"] = "live Alex routing only; employee execution not tested"
            if args.compact_routing:
                from app.agents.intent_router import IntentRouter, _roles_from_agents, _role_departments
                from app.repositories.department_repository import DepartmentRepository, DepartmentEmployeeRepository
                departments = DepartmentRepository().get_by_company(company["id"])
                agents = DepartmentEmployeeRepository().get_all_active_by_company(company["id"])
                decision = IntentRouter()._route_compact(
                    CASES[args.case], [], [d["name"] for d in departments],
                    _roles_from_agents(agents), _role_departments(agents))
                report["scope"] = "live compact recovery classifier and DB roster; no employee execution"
            else:
                decision = CeoAgent(company["id"])._route(CASES[args.case], [])
            report["route"] = asdict(decision) if decision else None
            print("ROUTE", json.dumps(report["route"], ensure_ascii=False))
            return
        with patch.object(CeoAgent, "_dispatch_tool", dispatch), \
             patch.object(EmployeeAgent, "_execute", execute), \
             patch.object(EmployeeAgent, "_result", result), \
             patch.object(IntegrationActionService, "execute", external):
            reply, actions = CeoAgent(company["id"]).run(company, [], CASES[args.case])
        report.update(reply=reply, actions=actions)
        print("REPLY", reply)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        report["elapsed_seconds"] = round(time.monotonic() - started, 1)
        report["after"] = LeadRepository().list_for_company(company["id"], limit=500)
        save()
        print("REPORT", path)


if __name__ == "__main__":
    main()
