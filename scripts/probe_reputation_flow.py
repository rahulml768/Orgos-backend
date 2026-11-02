"""Live probe: what happens when founder asks to fix company reputation on social.

Uses real IntentRouter LLM + MarketingDirector.decompose_task plan (no specialist
execution — only routing + the director's plan).
"""
from __future__ import annotations

import json
import types

from dotenv import load_dotenv

load_dotenv()

MSG = (
    "Meri company ki reputation kharab hai, usko social media platforms "
    "par acha karna hai. Fix karo."
)

DEPARTMENTS = [{"id": "d1", "name": "Marketing"}]
AGENTS = [
    {"id": "a1", "name": "Blake", "role": "content_writer", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Blake, the Content Writer."},
    {"id": "a2", "name": "Quinn", "role": "social_media_manager", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Quinn, the Social Media Manager."},
    {"id": "a3", "name": "Jordan", "role": "creative_designer", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Jordan, the Creative Designer."},
    {"id": "a4", "name": "Morgan", "role": "research_analyst", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Morgan, the Research Analyst."},
    {"id": "a5", "name": "Sterling", "role": "brand_strategist", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Sterling, the Brand Strategist."},
    {"id": "a6", "name": "Skylar", "role": "brand_voice_specialist", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Skylar, the Brand Voice Specialist."},
    {"id": "a7", "name": "Parker", "role": "campaign_manager", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Parker, the Campaign Manager."},
    {"id": "a8", "name": "Taylor", "role": "marketing_director", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Taylor, the Marketing Director."},
]


def main():
    from app.agents.intent_router import IntentRouter
    from app.agents.marketing.director import MarketingDirector

    print("=" * 60)
    print("1) INTENT ROUTER (live LLM)")
    print("=" * 60)
    print(f"Message: {MSG}\n")
    decision = IntentRouter().route(MSG, [], departments=DEPARTMENTS, agents=AGENTS)
    print(f"action     : {decision.action}")
    print(f"department : {decision.department}")
    print(f"role       : {decision.role}")
    print(f"task       : {decision.task}")
    print(f"reason     : {decision.reason}")
    print(f"source     : {decision.source}")
    print(f"nudge      : {(decision.nudge() or '')[:200]}")

    print("\n" + "=" * 60)
    print("2) MARKETING DIRECTOR decompose_task PLAN (live LLM)")
    print("=" * 60)

    # Cerebras sometimes returns empty (finish=length) on this prompt — retry via DeepSeek.
    import app.agents.marketing.director as dmod
    _orig_llm = dmod.llm

    def _llm_with_fallback(*args, **kwargs):
        kwargs = dict(kwargs)
        try:
            resp = _orig_llm(*args, **kwargs)
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return resp
        except Exception as e:
            print(f"(primary llm failed: {e})")
        print("(retrying decompose with deepseek…)")
        kwargs["provider_override"] = "deepseek"
        kwargs.pop("reasoning_effort", None)
        return _orig_llm(*args, **kwargs)

    dmod.llm = _llm_with_fallback

    director = MarketingDirector.__new__(MarketingDirector)
    director.company_id = "probe-co"
    director.node = {
        "id": "dir1", "role": "marketing_director", "name": "Taylor",
        "department_id": "d1",
    }
    director.depth = 0
    director._agents = types.SimpleNamespace(
        get_by_department=lambda dept_id: [a for a in AGENTS if a["role"] != "marketing_director"],
        get_company=lambda cid: {"name": "Agentra"},
    )
    director._memory = types.SimpleNamespace()
    director._recall_brand_profile = lambda: None
    # No accumulator → plan only, do not execute specialists
    director._active_delegations = None

    result, action = director._decompose_task({"task": MSG})
    dmod.llm = _orig_llm
    if result.get("error"):
        print("DECOMPOSE FAILED:", json.dumps(result, indent=2))
        return

    print(f"sub_tasks: {len(result.get('sub_tasks') or [])}")
    print(f"gaps     : {result.get('gaps')}")
    print(f"executed : {result.get('executed')}")
    print()
    for i, s in enumerate(result.get("sub_tasks") or [], 1):
        print(f"  {i}. [{s.get('role')}] depends_on={s.get('depends_on')!r}")
        print(f"     task: {(s.get('task') or '')[:200]}")
        if s.get("reason"):
            print(f"     why : {s.get('reason')}")

    roles = [s.get("role") for s in (result.get("sub_tasks") or [])]
    print("\nRole order:", " → ".join(roles) if roles else "(none)")

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    ok_route = decision.action in ("delegate", "propose_workflow") and (
        (decision.department or "").lower().startswith("marketing")
    )
    # Reputation recovery should not collapse to one writer alone.
    multi = len(set(roles)) >= 2
    has_social = any("social" in (r or "") for r in roles)
    has_research_or_brand = any(
        r in ("research_analyst", "brand_strategist", "campaign_manager", "content_writer")
        for r in roles
    )
    print(f"Routes to Marketing team?     {'YES' if ok_route else 'NO — ' + decision.action}")
    print(f"Multi-specialist plan?        {'YES' if multi else 'NO'}")
    print(f"Includes social manager?      {'YES' if has_social else 'NO'}")
    print(f"Includes research/brand/copy? {'YES' if has_research_or_brand else 'NO'}")


if __name__ == "__main__":
    main()
