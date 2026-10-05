"""Real director planning, employee execution and database crash-claim probes.

Creates labelled held test plans, never enables a production plan or starts a scheduler.
Results and returned work go to storage/mission-live-tests. External app actions and
approval creation are disabled for the probe; research and model calls are real.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--department", choices=["Marketing", "Sales"], required=True)
    args = parser.parse_args()
    from app.db.client import supabase as db
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.repositories.agent_repository import AgentRepository
    from app.repositories.initiative_repository import InitiativeRepository
    from app.repositories.lead_repository import LeadRepository
    from app.services.departments import mission, marketing, sales_week
    from app.services.departments.charters import charter_for
    from app.services.departments.loop import DepartmentLoop
    from app.services.departments.weekly import WeeklyReview, week_numbers, _zone
    from app.services.company.initiative_runner import InitiativeRunner
    from app.agents.base import EmployeeAgent
    from app.agents.ceo.agent import CeoAgent
    from app.services.integrations.integration_action_service import IntegrationActionService

    company = CompanyRepository().get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    dept = next(d for d in DepartmentRepository().get_by_company(company["id"])
                if d["name"] == args.department and d.get("status") == "active")
    charter = charter_for(dept["name"])
    loop = DepartmentLoop()
    director = loop._director(dept, charter)
    if not director:
        raise ValueError("Installed director missing")
    now = datetime.now(timezone.utc)
    tag = uuid.uuid4().hex[:10]
    path = ROOT / "storage" / "mission-live-tests" / f"{args.department.lower()}-{tag}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"company_id": company["id"], "department": dept["name"], "run_id": tag,
              "started_at": now.isoformat(), "passed": False, "trace": [],
              "scope": "Local code, real models and production DB; held test plan; no outbound actions. "
                       "Does not prove deployed scheduler pickup."}

    def save():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    original_execute = EmployeeAgent._execute
    original_allowed = EmployeeAgent._restricted_tool_allowed
    original_action = IntegrationActionService.execute
    original_ceo_run = CeoAgent.run
    forbidden = {"request_approval", "send_outreach_email", "publish_landing_page",
                 "publish_blog_post", "schedule_email_send", "schedule_social_post",
                 "submit_campaign_for_approval", "use_external_tool"}

    def allowed(self, name):
        return name not in forbidden and original_allowed(self, name)

    def traced(self, name, arguments, delegations):
        row = {"agent": self.node.get("name"), "role": self.node.get("role"), "tool": name}
        report["trace"].append(row)
        save()
        print(json.dumps(row), flush=True)
        if name in forbidden:
            raise RuntimeError("Live mission probe forbids external actions and approvals")
        result = original_execute(self, name, arguments, delegations)
        row["result"] = result
        save()
        return result

    async def no_external(*a, **kw):
        raise RuntimeError("External app actions disabled for this mission probe")

    def traced_ceo(self, *a, **kw):
        reply, actions = original_ceo_run(self, *a, **kw)
        report.setdefault("alex_runs", []).append({"reply": reply, "actions": actions})
        save()
        return reply, actions

    EmployeeAgent._execute = traced
    EmployeeAgent._restricted_tool_allowed = allowed
    IntegrationActionService.execute = no_external
    CeoAgent.run = traced_ceo
    repo = InitiativeRepository()
    plan = None
    save()
    try:
        team = mission.team_of(AgentRepository().get_by_department(dept["id"]), charter.director_role,
                               company["id"])
        days = mission.week_days(now.astimezone(_zone(company.get("timezone"))).date())
        print(f"{dept['name']}: asking installed director for a mission from live workspace facts")
        if dept["name"] == "Marketing":
            service = marketing.MarketingLoop(loop)
            state = service.state(company["id"], now)
            found = marketing.findings(state, 7, 3)
            raw = service._decide(company, dept, charter, director, state, found, [], 0, None,
                                  team=team, days=days, max_items=3)
            week = marketing.validated_week(raw, team, days, 3, can_publish=bool(state["connected"]))
            on_file = service.drafts_on_file(company["id"])
            report["state"] = state
        else:
            service = WeeklyReview(loop)
            leads = LeadRepository().list_for_company(company["id"], limit=2000)
            numbers = week_numbers(leads, service._approvals(company["id"], dept), now, 5)
            delivery_on = ((company.get("guardrails") or {}).get("sales_delivery") or {}).get("enabled") is True
            standing = sales_week.standing_work(delivery_on, 5, charter, team)
            team = sales_week.with_standing(team, charter, delivery_on)
            on_file = sales_week.pipeline_on_file(leads, now)
            raw = service._decide(company, dept, charter, director, numbers, [], 0, None,
                                  team=team, days=days, max_items=3, on_file=on_file, standing=standing)
            week = sales_week.validated(raw, team, days, 3, numbers, standing)
            report["numbers"] = numbers
        report.update(raw_decision=raw, week=week)
        save()
        if not week["work"]:
            report["result"] = "Director chose no executable mission; no employee execution proven."
            return 1
        # Held before any steps exist: the deployed scheduler cannot race this probe.
        plan = db.table("initiatives").insert({"company_id": company["id"],
            "name": f"Mission live test {dept['name']} {tag}", "status": "live_test_hold",
            "outcome": week["mission"]}).execute().data[0]
        report["initiative_id"] = plan["id"]
        item = week["work"][0]
        brief = (f"This part belongs to {item['who']} ({item['role']}); hand it to them.\n"
                 f"Mission: {week['mission']}\nWhat: {item['what']}\nDone when: {item['done_when']}\n"
                 "Labelled internal runtime test. Return the work in your reply. Do not create "
                 "approvals, publish, send, spend, or change connected apps.\n" + on_file)
        if repo.add_steps(plan["id"], company["id"], [{"title": item["what"],
                "owner": dept["name"], "due_date": days[0], "brief": brief}]) != 1:
            raise RuntimeError("Test step was not saved")
        step = repo.steps_for([plan["id"]])[plan["id"]][0]
        report["step_id"] = step["id"]
        first = repo.claim_step(step["id"], company["id"])
        if not first or repo.claim_step(step["id"], company["id"]):
            raise AssertionError("Concurrent claim was not excluded")
        stale = (now - timedelta(hours=2)).isoformat()
        db.table("initiative_steps").update({"updated_at": stale}).eq("id", step["id"]).eq(
            "company_id", company["id"]).execute()
        recovered = repo.claim_step(step["id"], company["id"],
                                     stale_before=(now - timedelta(hours=1)).isoformat())
        if not recovered:
            raise AssertionError("Crashed step was not recovered")
        if repo.set_step_status(step["id"], company["id"], "done", claimed_at=first["updated_at"]):
            raise AssertionError("Stale worker overwrote recovered claim")
        report["crash_claim_checks"] = {"duplicate_excluded": True, "recovered": True,
                                        "stale_completion_rejected": True}
        save()
        step.update(team=dept["name"], initiative_name=plan["name"],
                    claim_updated_at=recovered["updated_at"], live_test=True)
        runner = InitiativeRunner()
        def captured(company, step, result, approvals, all_steps):
            report["execution"] = result
            save()
            return {"saved_to_probe": True}
        runner._tell = captured
        print(f"{dept['name']}: executing director-selected work through Alex and the team")
        report["outcome"] = runner._work(company, step, [step])
        report["persisted_step"] = repo.steps_for([plan["id"]])[plan["id"]][0]
        report["specialist_executed"] = any(r["role"] == item["role"] for r in report["trace"])
        report["passed"] = (report["outcome"] == "done" and report["specialist_executed"]
                            and report["persisted_step"]["status"] == "done")
        return 0 if report["passed"] else 1
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        return 1
    finally:
        EmployeeAgent._execute = original_execute
        EmployeeAgent._restricted_tool_allowed = original_allowed
        IntegrationActionService.execute = original_action
        CeoAgent.run = original_ceo_run
        if plan:
            report["fixture_retired"] = bool(repo.set_status(plan["id"], company["id"], "dropped"))
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()
        print(json.dumps({"passed": report["passed"], "outcome": report.get("outcome"),
                          "error": report.get("error"), "report": str(path)}))


if __name__ == "__main__":
    raise SystemExit(main())
