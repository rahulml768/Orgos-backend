"""Read-only sales audit. No model calls, heartbeat execution, messages, or database writes."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROLES = {"sales_director", "sales_development_rep", "outreach_specialist",
         "account_executive", "sales_analyst"}


def audit(db, company_id: str) -> dict:
    company = db.table("companies").select("id,name,guardrails").eq("id", company_id).execute().data
    if not company:
        raise ValueError("Workspace not found")
    report = {"company": company[0]["name"], "checked_at": datetime.now(timezone.utc).isoformat(),
              "scope": "Read-only database evidence; does not prove a running heartbeat or real delivery.",
              "checks": [], "tables": {}}
    checks = report["checks"]
    from app.services.departments.charters import SALES, charter_for
    departments = db.table("departments").select("id,name,status,is_temporary").eq(
        "company_id", company_id).execute().data or []
    sales = [d for d in departments if charter_for(d["name"]) is SALES
             and d.get("status") == "active" and not d.get("is_temporary")]
    checks.append({"check": "active Sales department", "ok": bool(sales)})
    checks.append({"check": "monitoring enabled",
                   "ok": (company[0].get("guardrails") or {}).get("monitoring_enabled", True)})
    report["sales_direct_delivery"] = (company[0].get("guardrails") or {}).get("sales_delivery") or {"enabled": False}
    for dept in sales:
        nodes = db.table("department_employees").select(
            "id,name,role,node_type,parent_id,capabilities").eq(
            "department_id", dept["id"]).eq("is_active", True).execute().data or []
        by_role = {n["role"]: n for n in nodes}
        director = by_role.get("sales_director") or {}
        checks.append({"check": "five active Sales roles", "ok": ROLES.issubset(by_role)})
        checks.append({"check": "Sales integration capabilities",
                       "ok": all("integrations" in (by_role.get(role, {}).get("capabilities") or [])
                                 for role in ROLES)})
        checks.append({"check": "Dana to specialist reporting hierarchy", "ok": bool(director)
                       and director.get("node_type") == "director"
                       and all(by_role.get(role, {}).get("parent_id") == director.get("id")
                               and by_role.get(role, {}).get("node_type") == "specialist"
                               for role in ROLES - {"sales_director"})})
        report["employees"] = [{"name": n["name"], "role": n["role"]} for n in nodes]

    columns = {
        "leads": "id,status,do_not_contact,email_verified",
        "conversations": "id,status", "messages": "id,direction,sent_at",
        "sales_events": "id,status,attempts", "meetings": "id,status",
        "deals": "id,stage", "department_signals": "id,kind,outcome,created_at",
        "sales_automation": "enabled,provider", "sales_enrollments": "id,status",
    }
    for table, fields in columns.items():
        try:
            rows = db.table(table).select(fields).eq("company_id", company_id).limit(1000).execute().data or []
            summary = {"available": True, "sampled_rows": len(rows), "sample_limit": 1000}
            if table == "sales_automation":
                summary["enabled"] = any(r.get("enabled") for r in rows)
            elif table == "department_signals":
                summary["outcomes"] = dict(Counter(r.get("outcome") or "unfinished" for r in rows))
                summary["last_decision_at"] = max((r["created_at"] for r in rows), default=None)
                summary["latest_outcome"] = (max(rows, key=lambda r: r["created_at"]).get("outcome")
                                              if rows else None)
            elif table == "messages":
                summary["sent_outbound"] = sum(r["direction"] == "outbound" and bool(r.get("sent_at")) for r in rows)
                summary["draft_outbound"] = sum(r["direction"] == "outbound" and not r.get("sent_at") for r in rows)
            else:
                summary["statuses"] = dict(Counter(r.get("status") or r.get("stage") or "unknown" for r in rows))
            report["tables"][table] = summary
            checks.append({"check": f"{table} schema", "ok": True})
        except Exception as exc:
            report["tables"][table] = {"available": False, "error_type": type(exc).__name__}
            checks.append({"check": f"{table} schema", "ok": False})
    integrations = db.table("integrations").select("provider,status").eq(
        "company_id", company_id).execute().data or []
    senders = {"gmail", "instantly", "lemlist", "reply_io", "apollo"}
    report["connected_sales_providers"] = sorted({r["provider"] for r in integrations
                                                if r.get("status") == "connected" and r["provider"] in senders})
    report["automatic_outreach_enabled"] = report["tables"].get("sales_automation", {}).get("enabled", False)
    report["blocked_checks"] = [c["check"] for c in checks if not c["ok"]]
    issues = []
    if report["tables"].get("leads", {}).get("sampled_rows") == 0:
        issues.append("No leads in the workspace pipeline.")
    if report["tables"].get("department_signals", {}).get("latest_outcome") == "failed":
        issues.append("The latest department run failed; execution recovery is needed.")
    if not report["automatic_outreach_enabled"]:
        issues.append("Automatic outreach has not been enabled and configured.")
    if not report["connected_sales_providers"]:
        issues.append("No sales sending provider is connected.")
    report["execution_issues"] = issues
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--output", default="storage/sales-loop-check.json")
    args = parser.parse_args()
    from app.db.client import supabase
    report = audit(supabase, args.company_id)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return bool(report["blocked_checks"] or report["execution_issues"])


if __name__ == "__main__":
    raise SystemExit(main())
