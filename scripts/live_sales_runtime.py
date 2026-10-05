"""Live installed sales employees against the configured model and workspace database."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

TASKS = {
    "sales_director": "Inspect Sales readiness and report which installed capabilities work and which are blocked. Read-only. Do not create approvals or contact anyone.",
    "sales_development_rep": "Research PostHog from its public website https://posthog.com using research_prospect. Report only verified evidence and unknowns. This is a labelled runtime test, not a buying lead. Do not build a lead list or contact anyone.",
    "outreach_specialist": "Write a draft cold email sequence for a founder who asked about Zavorik. Our offer is the AI organization OS described in the company profile, with Alex coordinating Marketing and Sales employees. Use actual company facts only, no numbers, pricing, testimonials or promised integrations. Draft only; do not queue approval or send.",
    "account_executive": "Prepare a discovery call plan for the workspace owner who asked to enable and test Sales. Goal: confirm target buyer businesses, sender, offer and what a successful sales test means. Budget and revenue targets are unknown. Use discovery_call_plan. Do not invent a prospect, open a deal or contact anyone.",
    "sales_analyst": "Use pipeline_health_review to inspect the stored workspace pipeline and report actual counts. If empty, say so. Do not invent revenue, leads or conversion rates, and do not contact anyone.",
}

REQUIRED_TOOLS = {"alex": "pipeline_status", "sales_director": "sales_readiness",
                  "sales_development_rep": "research_prospect",
                  "outreach_specialist": "write_cold_email_sequence",
                  "account_executive": "discovery_call_plan",
                  "sales_analyst": "pipeline_health_review"}


def verify_trace(role, trace):
    required = REQUIRED_TOOLS[role]
    succeeded, errors = False, []
    for row in trace:
        result = row.get("result") or ({}, {})
        data, action = result
        if data.get("error") or action.get("type") in ("error", "tool_unavailable"):
            errors.append({"tool": row["tool"], "error": data.get("error") or action.get("type")})
        if row["tool"] == required and data.get("success") and data.get("identified") is not False:
            succeeded = True
    return succeeded and not errors, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--role", choices=["alex", *TASKS], required=True)
    args = parser.parse_args()
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.agent_repository import AgentRepository
    from app.agents.registry import agent_for
    from app.agents.base import EmployeeAgent

    company = CompanyRepository().get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    path = ROOT / "storage" / "sales-live-tests" / f"production-{args.role}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"company_id": args.company_id, "role": args.role,
              "scope": "Real model, installed employees, live workspace reads and internal artifacts; no customer messages.",
              "trace": [], "passed": False}

    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    original = EmployeeAgent._execute

    def traced(self, name, arguments, delegations):
        row = {"agent": self.node.get("name"), "tool": name}
        report["trace"].append(row)
        save()
        print(json.dumps(row), flush=True)
        result = original(self, name, arguments, delegations)
        row["result"] = result
        save()
        return result

    EmployeeAgent._execute = traced
    start = time.monotonic()
    save()
    try:
        if args.role == "alex":
            from app.agents.ceo.agent import CeoAgent
            prompt = "Sales pipeline ka current status batao. Installed Sales team se actual saved pipeline numbers check karao. Read-only; do not send messages, change settings, create approvals or invent any lead or revenue."
            reply, actions = CeoAgent(args.company_id).run(company, [], prompt)
            report.update(output=reply, actions=actions)
            report["passed"] = bool(reply.strip()) and not any(
                a.get("type") == "error" for a in actions if isinstance(a, dict))
        else:
            node = next((n for n in AgentRepository().get_all_by_company(args.company_id)
                         if n.get("role") == args.role), None)
            if not node:
                raise ValueError("Requested employee is not installed")
            agent = agent_for(args.company_id, node)
            agent._restricted = True
            # Allow this test's writing tool, without approvals or integrations.
            agent._READ_ONLY_TOOLS = tuple({*agent._READ_ONLY_TOOLS,
                                           "write_cold_email_sequence"} if args.role == "outreach_specialist"
                                          else agent._READ_ONLY_TOOLS)
            report["result"] = agent.run(TASKS[args.role])
            report["passed"] = bool(report["result"].get("output")) and not report["result"].get("failed")
            report["passed"] = report["passed"] and bool(report["trace"])
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        EmployeeAgent._execute = original
        verified, report["tool_errors"] = verify_trace(args.role, report["trace"])
        report["passed"] = report["passed"] and verified
        report["seconds"] = round(time.monotonic() - start, 2)
        save()
    print(json.dumps({"role": args.role, "passed": report["passed"], "seconds": report["seconds"],
                      "report": str(path), "error": report.get("error")}), flush=True)
    return not report["passed"]


if __name__ == "__main__":
    raise SystemExit(main())
