"""Live: '1-week LinkedIn + IG reputation recovery calendar' — route + plan + Quinn calendar."""
from __future__ import annotations

import json
import types
from dotenv import load_dotenv

load_dotenv()

MSG = (
    "reputation recovery ke liye 1-week LinkedIn + IG calendar banao"
)

DEPARTMENTS = [{"id": "d1", "name": "Marketing"}]
AGENTS = [
    {"id": "a1", "name": "Blake", "role": "content_writer", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Blake, Content Writer."},
    {"id": "a2", "name": "Quinn", "role": "social_media_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Quinn, Social Media Manager."},
    {"id": "a3", "name": "Jordan", "role": "creative_designer", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Jordan, Creative Designer."},
    {"id": "a4", "name": "Morgan", "role": "research_analyst", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Morgan, Research Analyst."},
    {"id": "a5", "name": "Sterling", "role": "brand_strategist", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Sterling, Brand Strategist."},
    {"id": "a6", "name": "Parker", "role": "campaign_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Parker, Campaign Manager."},
    {"id": "a8", "name": "Taylor", "role": "marketing_director", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Taylor, Marketing Director."},
]


def _wire(agent, role, name):
    agent.company_id = "probe-co"
    agent.node = {"id": f"id-{role}", "role": role, "name": name, "department_id": "d1"}
    agent.depth = 0
    agent._task = MSG
    agent._agents = types.SimpleNamespace(
        get_company=lambda cid: {
            "name": "Agentra",
            "description": "AI workforce platform for founders",
            "website": "https://agentra.live",
        },
        get_children=lambda *a, **k: [],
        get_by_department=lambda *a, **k: [],
    )
    agent._memory = types.SimpleNamespace(
        search=lambda *a, **k: [],
        get_department_memory=lambda *a, **k: [],
        get_agent_memory=lambda *a, **k: [],
    )
    agent._search = types.SimpleNamespace()
    agent._news = types.SimpleNamespace()
    agent._children = []
    agent._orch_emit = None
    agent._orch_node_id = None
    agent._director_reply_fn = None
    agent._clarifications_used = 0
    agent._sandbox_started = False
    agent._sandbox_session = "probe"
    agent._profile_line_memo = None
    agent._last_sources = ""
    agent._generated_assets = []
    agent._restricted = False
    agent._publish_table = lambda *a, **k: None
    agent._auto_save = lambda *a, **k: None
    agent._sample = lambda xs, n=30: xs[:n] if isinstance(xs, list) else xs
    agent.provider_connected = lambda p: False
    agent._recall_brand_profile = lambda: {
        "company_category": "AI workforce platform",
        "company_positioning": "AI employees that ship real work",
    }
    agent._brand_profile_block = lambda: "BRAND: Agentra — AI employees that ship work."
    agent._brand_voice_snippet = lambda: "VOICE: direct, founder-to-founder."
    return agent


def main():
    from app.agents.intent_router import IntentRouter
    from app.agents.marketing.director import MarketingDirector
    from app.agents.marketing.social_media_manager import SocialMediaManager

    print("=" * 60)
    print("MSG:", MSG)
    print("=" * 60)

    print("\n1) INTENT ROUTER")
    d = IntentRouter().route(MSG, [], departments=DEPARTMENTS, agents=AGENTS)
    print(f"  action={d.action} dept={d.department} role={d.role}")
    print(f"  task={d.task}")
    print(f"  reason={d.reason}")

    print("\n2) DIRECTOR decompose_task PLAN")
    director = MarketingDirector.__new__(MarketingDirector)
    director.company_id = "probe-co"
    director.node = {"id": "dir1", "role": "marketing_director", "name": "Taylor",
                     "department_id": "d1"}
    director.depth = 0
    director._agents = types.SimpleNamespace(
        get_by_department=lambda dept_id: [a for a in AGENTS if "director" not in a["role"]],
        get_company=lambda cid: {"name": "Agentra"},
    )
    director._memory = types.SimpleNamespace()
    director._recall_brand_profile = lambda: None
    director._active_delegations = None
    result, _ = director._decompose_task({"task": MSG})
    if result.get("error"):
        print("  DECOMPOSE FAIL:", result)
    else:
        for i, s in enumerate(result.get("sub_tasks") or [], 1):
            print(f"  {i}. [{s.get('role')}] depends={s.get('depends_on')!r}")
            print(f"     {(s.get('task') or '')[:180]}")
        roles = [s.get("role") for s in (result.get("sub_tasks") or [])]
        print("  ORDER:", " -> ".join(roles))

    print("\n3) QUINN social_publishing_calendar (1 week, LinkedIn+IG, reputation)")
    quinn = _wire(SocialMediaManager.__new__(SocialMediaManager),
                  "social_media_manager", "Quinn")
    # Capture table rows instead of publishing
    captured = {"title": None, "headers": None, "rows": None}

    def capture_table(title, headers, rows):
        captured["title"] = title
        captured["headers"] = headers
        captured["rows"] = rows

    quinn._publish_table = capture_table
    quinn._push_to_product_calendar = lambda *a, **k: []
    # Also stub file instruction helpers that might need deliverables
    quinn._file_instruction = lambda label: f"Deliverable: {label}."
    quinn._opt_list = lambda label, items: (
        f", {label}: {', '.join(items)}" if items else ""
    )

    cres, cact = quinn._social_publishing_calendar({
        "weeks": "1",
        "platforms": ["LinkedIn", "Instagram"],
        "themes": ["reputation recovery", "proof over hype", "founder honesty",
                   "AI employees that ship"],
        "frequency": "daily",
    })
    if cres.get("error") or not cres.get("success"):
        print("  CALENDAR FAIL:", json.dumps(cres, indent=2)[:600])
    else:
        print(f"  tool success: {cres.get('success')}")
        print(f"  action: {cact.get('type')}")
        rows = captured["rows"] or []
        print(f"  calendar rows: {len(rows)}")
        print(f"  headers: {captured['headers']}")
        print()
        for i, row in enumerate(rows[:10], 1):
            # row is list matching headers
            cells = [str(c)[:70] if c is not None else "" for c in (row or [])]
            print(f"  Day-ish #{i}: {' | '.join(cells)}")
        if len(rows) > 10:
            print(f"  … +{len(rows)-10} more rows")

        # quality: enough slots for a week?
        print()
        print("  SUMMARY")
        print(f"  Routes to Marketing?     {d.action in ('delegate','propose_workflow') and 'marketing' in (d.department or '').lower()}")
        print(f"  Plan includes Quinn?     {any('social' in (r or '') for r in (roles if not result.get('error') else []))}")
        print(f"  Calendar has 5+ slots?   {len(rows) >= 5}")
        print(f"  Looks like 1-week plan?  {len(rows) >= 5 and len(rows) <= 20}")


if __name__ == "__main__":
    main()
