"""Read-only live compare_matrix identity probe; capture model/search evidence locally."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    args = parser.parse_args()
    from app.agents.marketing.research_analyst import ResearchAnalyst
    from app.agents.marketing.research_identity import references_own_company
    from app.repositories.agent_repository import AgentRepository
    from app.repositories.department_repository import DepartmentRepository

    tag = uuid.uuid4().hex[:10]
    artifact = ROOT / "storage" / "mission-live-tests" / f"identity-{tag}.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "company_id": args.company_id, "run_id": tag,
        "started_at": datetime.now(timezone.utc).isoformat(), "passed": False,
        "scope": "Installed Marketing analyst, real live models/search and production DB reads using local code. "
                 "Engine report/evidence captured locally; no publishing, memory writes or department runner.",
        "tool": "compare_matrix", "searches": [],
        "arguments": {"title": "Agentra vs Lindy", "options": ["Agentra", "Lindy"],
                      "criteria": ["product positioning"]},
    }

    def save():
        artifact.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    save()
    try:
        dept = next(dept for dept in DepartmentRepository().get_by_company(args.company_id)
                    if dept["name"] == "Marketing" and dept.get("status") == "active")
        node = next(node for node in AgentRepository().get_by_department(dept["id"])
                    if node.get("role") == "research_analyst")
        report["agent"] = {"name": node.get("name"), "role": node["role"], "department": dept["name"]}
        analyst = ResearchAnalyst(args.company_id, node)
        original_search = analyst._engine._search

        def tracked_search(query, options):
            report["searches"].append({"query": query, "options": options})
            save()
            return original_search(query, options)

        analyst._engine._search = tracked_search

        def captured_investigation(report_type, intent, context):
            report["context"] = context
            save()
            result = analyst._engine.investigate(report_type, intent, context)
            report["plan"] = asdict(result.plan)
            report["evidence"] = [asdict(hit) for hit in result.evidence]
            report["structured_report"] = result.report.model_dump(mode="json")
            report["raw_synthesis"] = result.raw_synthesis
            save()
            return {"success": True, "saved_to_probe": True}, {"type": "comparison_identity_probe"}

        # Exercise the actual tool's identity assembly, but capture the engine output
        # before publishing files or saving research to workspace memory.
        analyst._run_and_publish = captured_investigation
        result, action = analyst._tool_compare_matrix(report["arguments"])
        if not result.get("success"):
            raise RuntimeError(result.get("error") or "Comparison failed")
        own = report["context"].get("own_company") or {}
        rows = report["structured_report"]["rows"]
        ours = next(row for row in rows if row["option"] == "Agentra")
        own_findings = [finding for finding in report["structured_report"].get("findings") or []
                        if references_own_company(finding.get("headline", ""), own)]
        structured_text = json.dumps(report["structured_report"], ensure_ascii=False).casefold()
        report["checks"] = {
            "tenant_domain_used": own.get("domain") == "agentra.live",
            "stored_ai_product_in_own_row": bool(own.get("description") and own["description"] in ours["notes"]),
            "own_names_not_searched": all(not references_own_company(row["query"], own)
                                          for row in report["searches"]),
            "own_claims_source_only_workspace": bool(own_findings) and all(
                finding.get("sources") and all(source.get("source_type") == "workspace"
                                               and source.get("url") is None
                                               for source in finding["sources"])
                for finding in own_findings),
            "unrelated_directory_not_used": all("profile-d892" not in (hit.get("url") or "")
                                                 for hit in report["evidence"]),
            "requested_options_retained": [row["option"] for row in rows] == ["Agentra", "Lindy"],
            "wrong_namesake_absent_from_entire_report": all(term not in structured_text
                                                            for term in ("paris", "edelman", "ogilvy", "weber shandwick")),
        }
        report["external_evidence_count"] = sum(hit["source_type"] != "workspace" for hit in report["evidence"])
        report["passed"] = all(report["checks"].values())
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:800]}"
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()
        print(json.dumps({"passed": report["passed"], "checks": report.get("checks"),
                          "external_evidence_count": report.get("external_evidence_count"),
                          "error": report.get("error"), "report": str(artifact)}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
