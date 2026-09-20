"""Does the job file survive from one workflow step to the next? Run it and look.

Drives two REAL agent steps through the real engine, the way `_execute_until_pause`
does: step one runs, its result goes into the run state, step two runs from that same
state. What is being measured is whether step two's agent sees what the founder asked at
intake and what step one decided - neither of which is in its own rendered task.

No template is installed for this workspace, so the steps are built here rather than
loaded; everything below them (the engine, the agents, the models) is the real thing.

SAFETY. Only drafting and context tools are allowed - nothing that posts, sends,
publishes or schedules - and QA runs do not write to company memory.

    venv/Scripts/python.exe scripts/live_workflow_job_file.py
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"

#: Everything an agent needs to research, decide and draft. Deliberately not a blocklist
#: of outward-sounding names: `adapt_posts_for_platforms` and `save_learning` contain
#: "post" and "save" and neither leaves the building, and a harness that withholds them
#: is measuring a different agent than the one that runs in the product.
ALLOWED = {
    "add_to_job_file", "recall", "save_learning", "web_search", "search_web",
    "deep_research", "research_brief", "compare_matrix", "open_toolkit", "plan_work",
    "read_file", "get_brand_strategy", "write_social_posts", "write_landing_page",
    "write_ad_copy", "adapt_posts_for_platforms", "consult_teammate",
    "consult_department", "clarify",
}

_seen: list[dict] = []
_blocked: list[str] = []


def _install_spies() -> None:
    import app.agents.base as base

    original_prompt = base.EmployeeAgent._system_prompt

    def spy_prompt(self, context: str = "", memory: str = "") -> str:
        built = original_prompt(self, context, memory)
        _seen.append({"name": self.node.get("name") or "?",
                      "role": self.node.get("role") or "?", "prompt": built})
        return built

    base.EmployeeAgent._system_prompt = spy_prompt

    original_execute = base.EmployeeAgent._execute

    def guarded_execute(self, name: str, args: dict, delegations: list):
        if name not in ALLOWED:
            _blocked.append(f"{self.node.get('name')} → {name}")
            return ({"error": "This harness allows drafting and context tools only. "
                              "Produce the work itself and hand it back as text."},
                    {"type": "error", "tool": name, "harness_blocked": True})
        return original_execute(self, name, args, delegations)

    base.EmployeeAgent._execute = guarded_execute
    base.EmployeeAgent._save_memory = lambda *a, **k: None
    base.EmployeeAgent._remember_workflow = lambda *a, **k: None


def _job_sections(prompt: str) -> list[str]:
    out, inside = [], False
    for line in prompt.splitlines():
        s = line.strip()
        if s.startswith(("THE REQUEST, WORD FOR WORD", "WHO IS DOING WHAT",
                         "DECISIONS AND RULES", "DELIVERED SO FAR")):
            inside = True
            out.append(f"[{s.split(' (')[0]}]")
            continue
        if s.startswith("HOW TO USE THIS FILE"):
            inside = False
        if inside and s:
            out.append(f"  {s[:150]}")
    return out


def main() -> None:
    import logging
    logging.disable(logging.INFO)
    _install_spies()

    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.workflows.engine import WorkflowEngine
    from app.workflows.types import STEP_DONE

    company = CompanyRepository().get_by_id(COMPANY_ID)
    dept = next(d for d in DepartmentRepository().get_by_company(COMPANY_ID)
                if (d.get("name") or "").lower().startswith("marketing"))
    print(f"Company: {company.get('name')} | Department: {dept.get('name')}")

    engine = WorkflowEngine()
    # What the founder filled in to start the run. The conditions live HERE and in no
    # step's task text - which is the whole point of the check.
    inputs = {
        "topic": "how AI employees change a small team's week",
        "audience": "enterprise buyers",
        "limits": "never mention discounts, pricing or a sale",
    }
    state: dict = {"steps": {}, "context": {}}

    step_one = {
        "id": "angle", "kind": "agent", "role": "research_analyst",
        "task": "Pick ONE angle for a LinkedIn post about {{topic}} and say why in two lines.",
    }
    step_two = {
        "id": "draft", "kind": "agent", "role": "content_writer",
        "task": "Write the LinkedIn post.",
    }

    print("\n" + "=" * 100)
    print(f"STEP 1 ({step_one['role']}): {step_one['task']}")
    out1 = engine._run_agent_step(COMPANY_ID, dept["id"], step_one, inputs, state)
    print(f"  delivered {len(out1['output'])} chars: {out1['output'][:200]}")
    state["steps"]["angle"] = {"status": STEP_DONE, "role": step_one["role"],
                               "output": out1["output"][:3500],
                               "summary": out1["output"][:800]}
    print(f"  job file kept in run state: "
          f"{len((state['context'].get('job_file') or {}).get('entries') or [])} entries")

    _seen.clear()
    print("\n" + "=" * 100)
    print(f"STEP 2 ({step_two['role']}): {step_two['task']}")
    print("  (its task says nothing about the audience or the limits - those were given "
          "at intake, one step ago)")
    out2 = engine._run_agent_step(COMPANY_ID, dept["id"], step_two, inputs, state)

    print("\n  WHAT STEP 2'S AGENT ACTUALLY SAW:")
    for row in _seen[:1]:
        for line in _job_sections(row["prompt"]):
            print(f"    {line}")
        low = row["prompt"].lower()
        print(f"\n    intake limits present: {'never mention discounts' in low}")
        print(f"    audience present:       {'enterprise buyers' in low}")
        print(f"    step 1's work present:  {'angle' in low}")

    print(f"\n  Step 2 delivered {len(out2['output'])} chars: {out2['output'][:300]}")
    mentions = [w for w in ("discount", "% off", "sale") if w in out2["output"].lower()]
    print(f"  Forbidden mentions in the draft: {mentions or 'none'}")
    print(f"\n  Blocked (outward-facing) tool attempts: {_blocked or 'none'}")


if __name__ == "__main__":
    main()
