"""Inject receipt recovery failures against a labelled, held database fixture.

This uses the live claim and receipt persistence paths with an explicitly SIMULATED
employee result. It proves database recovery, not employee/model performance. Reports
are captured in a local JSON artifact; no message, email, or publication is delivered.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    args = parser.parse_args()
    from app.db.client import supabase as db
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.initiative_repository import InitiativeRepository
    from app.services.company import initiative_step_receipts as receipts
    from app.services.company.initiative_runner import InitiativeRunner

    company = CompanyRepository().get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    tag = uuid.uuid4().hex[:10]
    artifact = ROOT / "storage" / "mission-live-tests" / f"recovery-{tag}.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "company_id": company["id"], "run_id": tag,
        "started_at": datetime.now(timezone.utc).isoformat(), "passed": False,
        "scope": "Live DB failure injection using local code and an explicitly simulated employee result. "
                 "One labelled held fixture; local report capture; no scheduler or department loop run. "
                 "No real model execution or deployed scheduler proof.",
        "checks": {}, "phases": [], "local_reports": [], "team_calls": 0,
    }
    repo, runner = InitiativeRepository(), InitiativeRunner()
    plan, receipt = None, None

    def save():
        artifact.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    def check(name, condition):
        report["checks"][name] = bool(condition)
        save()
        if not condition:
            raise AssertionError(name)

    def current_receipt():
        found = receipts._row(receipt["id"], company["id"])
        if not found:
            raise AssertionError("Probe receipt not found")
        return found

    def no_team(*a, **k):
        report["team_calls"] += 1
        save()
        raise AssertionError("Receipt recovery must not regenerate employee work")

    def captured_tell(current_company, step, result, approvals, all_steps):
        check("report_stays_with_probe", current_company["id"] == company["id"]
              and step["id"] == report["step_id"])
        report["local_reports"].append({"receipt_id": step.get("report_id"),
                                        "step_id": step["id"], "result": result})
        save()
        return {"saved_to_probe": True}

    def unavailable_tell(*a, **k):
        report["injected_tell_failures"] = report.get("injected_tell_failures", 0) + 1
        save()
        raise RuntimeError("INJECTED PROBE FAILURE: local report capture unavailable")

    runner._run_team = no_team
    runner._tell = captured_tell
    save()
    try:
        # Held before a step exists, so the deployed plan scheduler cannot claim it.
        rows = db.table("initiatives").insert({
            "company_id": company["id"], "name": f"LIVE RECOVERY TEST {tag}",
            "status": "live_test_hold",
            "outcome": "Labelled database persistence probe with simulated output; no customer work.",
        }).execute().data or []
        if not rows:
            raise RuntimeError("Held probe initiative was not saved")
        plan = rows[0]
        report["initiative_id"] = plan["id"]
        check("initiative_held", plan["status"] == "live_test_hold")
        check("one_probe_step_saved", repo.add_steps(plan["id"], company["id"], [{
            "title": f"SIMULATED EMPLOYEE RESULT recovery probe {tag}", "owner": "Sales",
            "brief": "Internal held failure-injection fixture. Simulated employee output only. "
                     "Do not execute employee work or deliver external messages.",
        }]) == 1)
        steps = repo.steps_for([plan["id"]]).get(plan["id"], [])
        check("exactly_one_probe_step", len(steps) == 1)
        step = steps[0]
        report["step_id"] = step["id"]
        claim = repo.claim_step(step["id"], company["id"])
        check("live_claim_saved", bool(claim and claim.get("updated_at")))
        step.update(team="Sales", initiative_name=plan["name"],
                    claim_updated_at=claim["updated_at"], live_test=True)
        result = {
            "status": "done", "needs_founder": "",
            "summary": "SIMULATED EMPLOYEE RESULT: deterministic sample retained for recovery testing.",
            "team": {"sections": "SIMULATED EMPLOYEE RESULT\n"
                                  "This deterministic sample tests persistence and reporting recovery only.\n"
                                  "No employee/model task was executed and no customer content was generated.",
                     "makers": ["Live recovery probe (simulation)"], "files": []},
            "probe": {"run_id": tag, "simulated": True},
        }
        receipt = receipts.save(company, step, result, [], [step])
        report["receipt_id"] = receipt["id"]
        check("receipt_prepared_before_completion", receipt["outcome"] == "prepared"
              and repo.get_step(step["id"], company["id"])["status"] == "in_progress")
        check("held_probe_receipt_excluded_from_scheduler", (receipt.get("payload") or {}).get("live_test") is True
              and all(row["id"] != receipt["id"] for row in receipts.pending(company["id"])))

        original_set_status = InitiativeRepository.set_step_status
        failed_once = False

        def fail_first_completion(current_repo, step_id, company_id, status, *a, **k):
            nonlocal failed_once
            if step_id != step["id"] or company_id != company["id"]:
                raise AssertionError("Probe attempted to alter another workspace or step")
            if not failed_once:
                failed_once = True
                report["injected_status_write_failures"] = 1
                save()
                return None
            return original_set_status(current_repo, step_id, company_id, status, *a, **k)

        with patch.object(InitiativeRepository, "set_step_status", fail_first_completion):
            failed_outcome = runner._finish_receipt(company, receipt)
        after_failed_write = current_receipt()
        report["phases"].append({"phase": "failed_status_write", "outcome": failed_outcome,
                                  "receipt_state": after_failed_write["outcome"],
                                  "step_status": repo.get_step(step["id"], company["id"])["status"]})
        check("failed_write_retains_prepared_work", failed_outcome == "failed"
              and after_failed_write["outcome"] == "prepared"
              and after_failed_write["payload"]["result"] == result)
        check("unsaved_completion_never_reported", not report["local_reports"])

        # A real DB status write follows the simulated failure. Inject a local report
        # failure after completion so the committed receipt remains available to retry.
        runner._tell = unavailable_tell
        try:
            runner._finish_receipt(company, after_failed_write)
        except RuntimeError as exc:
            if str(exc) != "INJECTED PROBE FAILURE: local report capture unavailable":
                raise
        else:
            raise AssertionError("Injected report capture failure did not occur")
        committed = current_receipt()
        report["phases"].append({"phase": "report_capture_outage", "receipt_state": committed["outcome"],
                                  "step_status": repo.get_step(step["id"], company["id"])["status"]})
        check("report_outage_retains_committed_work", committed["outcome"] == "committed"
              and committed["payload"]["result"] == result
              and repo.get_step(step["id"], company["id"])["status"] == "done")
        check("no_team_replay_after_failures", report["team_calls"] == 0)

        runner._tell = captured_tell
        recovered = runner._finish_receipt(company, committed)
        reported = current_receipt()
        report["phases"].append({"phase": "saved_receipt_recovery", "outcome": recovered,
                                  "receipt_state": reported["outcome"]})
        check("saved_receipt_recovers_without_team", recovered == "done" and report["team_calls"] == 0
              and reported["outcome"] == "reported" and len(report["local_reports"]) == 1)
        check("returned_work_unchanged", report["local_reports"][0]["result"] == result)
        check("delivery_captured_only_locally", reported["payload"].get("delivery") == {"saved_to_probe": True})
        repeated = runner._finish_receipt(company, reported)
        check("reported_receipt_does_not_report_again", repeated == "done"
              and len(report["local_reports"]) == 1 and report["team_calls"] == 0)
        report["passed"] = True
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:800]}"
    finally:
        runner._tell = captured_tell
        # A failed probe must not leave a prepared/committed receipt for a production
        # worker to deliver later. Retain the record with a terminal lifecycle instead.
        if receipt:
            try:
                latest = current_receipt()
                if latest["outcome"] in ("prepared", "committed"):
                    latest = receipts.mark_superseded(latest, company["id"],
                                                      "Held live recovery fixture retired; local probe only.")
                report["retired_receipt_state"] = latest["outcome"]
            except Exception as exc:
                report["cleanup_receipt_error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
                report["passed"] = False
        if plan:
            report["fixture_retired"] = bool(repo.set_status(plan["id"], company["id"], "dropped"))
            if not report["fixture_retired"]:
                report["passed"] = False
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()
        print(json.dumps({"passed": report["passed"], "checks": report["checks"],
                          "fixture_retired": report.get("fixture_retired"),
                          "error": report.get("error"), "report": str(artifact)}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
